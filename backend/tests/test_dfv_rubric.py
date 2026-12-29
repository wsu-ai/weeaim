"""Versioned, evidence-linked DFV rubric (EEAIM v2.0 SRS E07, S09-01/02/03,
AT-05). Scores are rubric scores, not probabilities; coverage is separate;
AI-only ratings stay unsupported; re-ratings keep history.
"""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import async_session
from app.evidence import dfv_rubric
from app.models import Organization
from app.tenancy import set_current_organization
from tests.test_evidence_ledger import add_evidence, evidence_url, tenants  # noqa: F401
from tests.test_gates import seed_responses
from tests.test_idea_research import client, headers

RUBRIC_URL = "/api/ventures/{}/dfv-rubric"
DEFINITION = {
    "dimensions": {
        "desirability": ["problem_severity", "demand_evidence", "willingness_to_pay", "differentiation_appeal"],
        "feasibility": ["technical_complexity", "resources_and_team", "regulatory_barriers", "time_to_market"],
        "viability": ["market_size", "revenue_model", "unit_economics", "defensibility"],
    },
    "weights": {},
    "points": {"strong": 100, "moderate": 60, "weak": 20},
}


def row(criterion: str, rating: str, evidence_ids=()):
    return SimpleNamespace(rating=rating, evidence_ids=list(evidence_ids), assessor_kind="ai", rationale="",
                           reason=None, created_at=SimpleNamespace(isoformat=lambda: "2026-12-29T00:00:00"))


def test_equal_weights_give_the_case_score_and_unknowns_are_disclosed():
    # D 30, F 20, V 40 under equal weights -> 30 (SRS S09-01 / AT-05), via
    # per-dimension points: D = (20+20+60+20)/4 = 30, F = 20, V = (20+60)/2 = 40
    # with two viability criteria left unknown.
    current = {
        "problem_severity": row("problem_severity", "weak"), "demand_evidence": row("demand_evidence", "weak"),
        "willingness_to_pay": row("willingness_to_pay", "moderate"), "differentiation_appeal": row("x", "weak"),
        **{c: row(c, "weak") for c in DEFINITION["dimensions"]["feasibility"]},
        "market_size": row("market_size", "weak"), "revenue_model": row("revenue_model", "moderate"),
    }
    result = dfv_rubric.score(DEFINITION, current, {})
    assert result["dimensions"] == {"desirability": 30, "feasibility": 20, "viability": 40}
    assert result["overall"] == 30
    assert result["kind"] == "rubric_score"
    assert result["unknown"] == 2  # unit_economics, defensibility
    assert result["coverage"] == {"supported": 0, "total": 12, "ratio": 0.0}


def test_strong_ratings_without_real_evidence_stay_unsupported():
    real = SimpleNamespace(id=uuid.uuid4(), review_state="reviewed", origin="direct_interview")
    withdrawn = SimpleNamespace(id=uuid.uuid4(), review_state="withdrawn", origin="direct_interview")
    current = {
        "problem_severity": row("problem_severity", "strong"),  # AI-only
        "demand_evidence": row("demand_evidence", "strong", [real.id]),
        "willingness_to_pay": row("willingness_to_pay", "strong", [withdrawn.id]),
    }
    result = dfv_rubric.score(DEFINITION, current, {real.id: real, withdrawn.id: withdrawn})
    status = {c["criterion"]: c["status"] for c in result["criteria"]}
    assert status["problem_severity"] == "unsupported"
    assert status["demand_evidence"] == "supported"
    assert status["willingness_to_pay"] == "stale"
    assert result["coverage"]["supported"] == 1


@pytest.mark.asyncio(loop_scope="session")
async def test_ai_import_then_human_rerating_keeps_history(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    dimensions = {
        d: [{"criterion": c, "rating": "strong", "reason": "AI thinks so"} for c in names]
        for d, names in DEFINITION["dimensions"].items()
    }
    await seed_responses(org_slug, venture_id, {"dfv_assessment": ({}, {"kind": "dfv_assessment", "dimensions": dimensions}, "completed")})
    url = RUBRIC_URL.format(venture_id)
    async with client() as c:
        empty = (await c.get(url, headers=h)).json()
        imported = (await c.post(f"{url}/import-ai", headers=h)).json()
        record = await add_evidence(c, venture_id, h)
        await c.post(evidence_url(venture_id, f"/{record['id']}/review"), json={"state": "reviewed"}, headers=h)
        no_reason = await c.post(f"{url}/assessments", json={"criterion": "demand_evidence", "rating": "moderate"}, headers=h)
        bad_criterion = await c.post(f"{url}/assessments",
                                     json={"criterion": "vibes", "rating": "strong", "reason": "x"}, headers=h)
        rerated = (
            await c.post(f"{url}/assessments", json={
                "criterion": "demand_evidence", "rating": "moderate", "reason": "Only 3 of 8 interviewees asked for it",
                "evidence_ids": [record["id"]],
            }, headers=h)
        ).json()
        foreign = await c.post(f"{url}/assessments", json={
            "criterion": "market_size", "rating": "weak", "reason": "x", "evidence_ids": [str(uuid.uuid4())],
        }, headers=h)
    assert empty["assessed"] is False and empty["overall"] is None
    assert imported["overall"] == 100 and imported["coverage"]["supported"] == 0
    assert imported["unsupported"] == 12  # strong AI ratings with no evidence
    assert no_reason.status_code == 422 and bad_criterion.status_code == 422
    demand = next(c for c in rerated["criteria"] if c["criterion"] == "demand_evidence")
    assert (demand["rating"], demand["assessor_kind"], demand["status"]) == ("moderate", "human", "supported")
    assert rerated["coverage"]["supported"] == 1
    history = [h_ for h_ in rerated["history"] if h_["criterion"] == "demand_evidence"]
    assert [(x["assessor_kind"], x["rating"]) for x in history] == [("human", "moderate"), ("ai", "strong")]
    assert foreign.status_code == 404


@pytest.mark.asyncio(loop_scope="session")
async def test_assessments_are_append_only_and_isolated(tenants):
    org_a, email_a, venture_a = await tenants.make()
    org_b, email_b, venture_b = await tenants.make()
    h_a, h_b = headers(org_a, email_a), headers(org_b, email_b)
    async with client() as c:
        await c.post(f"{RUBRIC_URL.format(venture_a)}/assessments",
                     json={"criterion": "market_size", "rating": "weak", "reason": "Small city"}, headers=h_a)
        assert (await c.get(RUBRIC_URL.format(venture_a), headers=h_b)).status_code == 404
        assert (await c.get(RUBRIC_URL.format(venture_b), headers=h_b)).json()["assessed"] is False
    async with async_session() as session:
        org_id = (await session.execute(select(Organization.id).where(Organization.slug == org_a))).scalar_one()
        await set_current_organization(session, org_id)
        with pytest.raises(DBAPIError, match="immutable"):
            await session.execute(text("UPDATE dfv_assessments SET rating = 'strong'"))
        await session.rollback()
