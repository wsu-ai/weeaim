"""EEAIM v2.0 hypothesis registry (SRS E02) and its evidence rules.

The key acceptance cases: a vague claim can't be registered; synthetic or
unreviewed evidence never makes a hypothesis "supported"; revisions keep
earlier versions and their links; versions can't be edited in place; and
two organizations can't see each other's hypotheses.
"""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import async_session
from app.models import EvidenceLink, Hypothesis, HypothesisVersion, Organization
from app.tenancy import set_current_organization
from tests.test_evidence_ledger import INTERVIEW, add_evidence, evidence_url, tenants  # noqa: F401
from tests.test_idea_research import client, headers
from tests.test_personas import LANDLORD, save_personas

VAGUE = {"claim": "Customers need convenience."}
TESTABLE = {
    "claim": "Small landlords lose 2+ hours a week coordinating repairs.",
    "segment": "Landlords with 2-10 units in Daejeon",
    "metric": "Self-reported weekly hours spent on repair coordination",
    "threshold": "At least 6 of 10 interviewees report >= 2 hours",
    "falsification_condition": "Fewer than 4 of 10 report >= 2 hours",
    "impact": 5,
    "uncertainty": 4,
}


def hyp_url(venture_id, suffix: str = "") -> str:
    return f"/api/ventures/{venture_id}/hypotheses{suffix}"


async def create(c, venture_id, h, body: dict) -> dict:
    response = await c.post(hyp_url(venture_id), json=body, headers=h)
    assert response.status_code == 201, response.text
    return response.json()


async def transition(c, venture_id, h, hypothesis_id, to: str):
    return await c.post(hyp_url(venture_id, f"/{hypothesis_id}/transition"), json={"to": to}, headers=h)


async def link(c, venture_id, h, evidence_id, hypothesis_id, polarity: str):
    return await c.post(
        evidence_url(venture_id, f"/{evidence_id}/links"),
        json={"hypothesis_id": hypothesis_id, "polarity": polarity, "rationale": "interview notes"},
        headers=h,
    )


async def to_testing(c, venture_id, h, hypothesis_id) -> None:
    for state in ("ready_to_test", "testing"):
        assert (await transition(c, venture_id, h, hypothesis_id, state)).status_code == 200


@pytest.mark.asyncio(loop_scope="session")
async def test_keys_and_vague_claims_cannot_be_registered(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        vague = await create(c, venture_id, h, VAGUE)
        testable = await create(c, venture_id, h, TESTABLE)
        refused = await transition(c, venture_id, h, vague["id"], "ready_to_test")
        skipped = await transition(c, venture_id, h, testable["id"], "supported")
        registered = await transition(c, venture_id, h, testable["id"], "ready_to_test")
    assert (vague["key"], testable["key"]) == ("H-001", "H-002")
    assert vague["registration_gaps"] == ["metric", "threshold", "falsification_condition"]
    assert refused.status_code == 409
    assert refused.json()["detail"]["problems"] == [
        "missing:metric", "missing:threshold", "missing:falsification_condition",
    ]
    assert skipped.status_code == 409  # draft can't jump to supported
    assert registered.status_code == 200 and registered.json()["state"] == "ready_to_test"


@pytest.mark.asyncio(loop_scope="session")
async def test_synthetic_or_unreviewed_evidence_never_supports(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        hypothesis = await create(c, venture_id, h, TESTABLE)
        await to_testing(c, venture_id, h, hypothesis["id"])

        persona_id = (await save_personas(c, venture_id, h, [LANDLORD])).json()["answers"]["personas"][0]["id"]
        synthetic = (
            await c.post(
                f"/api/ventures/{venture_id}/personas/{persona_id}/evidence",
                json={"statement": "Persona: I spend hours on repairs every week."},
                headers=h,
            )
        ).json()
        await c.post(evidence_url(venture_id, f"/{synthetic['id']}/review"), json={"state": "reviewed"}, headers=h)
        assert (await link(c, venture_id, h, synthetic["id"], hypothesis["id"], "supports")).status_code == 201
        synthetic_only = await transition(c, venture_id, h, hypothesis["id"], "supported")

        interview = await add_evidence(c, venture_id, h)
        assert (await link(c, venture_id, h, interview["id"], hypothesis["id"], "supports")).status_code == 201
        unreviewed = await transition(c, venture_id, h, hypothesis["id"], "supported")

        await c.post(evidence_url(venture_id, f"/{interview['id']}/review"), json={"state": "reviewed"}, headers=h)
        supported = await transition(c, venture_id, h, hypothesis["id"], "supported")
        duplicate = await link(c, venture_id, h, interview["id"], hypothesis["id"], "contradicts")

    assert synthetic_only.status_code == 409
    assert synthetic_only.json()["detail"]["problems"] == ["no_qualifying_supporting_evidence"]
    assert unreviewed.status_code == 409
    assert supported.status_code == 200
    body = supported.json()
    assert body["state"] == "supported" and body["qualifying_supports"] == 1
    assert len(body["evidence"]) == 2  # the synthetic link stays listed
    assert duplicate.status_code == 409


@pytest.mark.asyncio(loop_scope="session")
async def test_contradicting_evidence_stays_visible_and_withdrawal_stales(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        hypothesis = await create(c, venture_id, h, TESTABLE)
        await to_testing(c, venture_id, h, hypothesis["id"])
        support = await add_evidence(c, venture_id, h)
        against = await add_evidence(c, venture_id, h, statement="Landlord uses one trusted contractor; no time lost.")
        for record in (support, against):
            await c.post(evidence_url(venture_id, f"/{record['id']}/review"), json={"state": "reviewed"}, headers=h)
        await link(c, venture_id, h, support["id"], hypothesis["id"], "supports")
        await link(c, venture_id, h, against["id"], hypothesis["id"], "contradicts")
        supported = (await transition(c, venture_id, h, hypothesis["id"], "supported")).json()

        await c.post(evidence_url(venture_id, f"/{support['id']}/withdraw"), json={}, headers=h)
        after = (await c.get(hyp_url(venture_id, f"/{hypothesis['id']}"), headers=h)).json()
    assert supported["qualifying_contradicts"] == 1
    assert {e["polarity"] for e in supported["evidence"]} == {"supports", "contradicts"}
    assert after["state"] == "stale"
    assert {e["polarity"] for e in after["evidence"]} == {"supports", "contradicts"}  # nothing hidden


@pytest.mark.asyncio(loop_scope="session")
async def test_revision_keeps_old_version_and_links_and_returns_to_draft(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        hypothesis = await create(c, venture_id, h, TESTABLE)
        record = await add_evidence(c, venture_id, h)
        await link(c, venture_id, h, record["id"], hypothesis["id"], "supports")
        missing_reason = await c.post(hyp_url(venture_id, f"/{hypothesis['id']}/versions"), json=TESTABLE, headers=h)
        revised = await c.post(
            hyp_url(venture_id, f"/{hypothesis['id']}/versions"),
            json={**TESTABLE, "claim": "Small landlords lose 3+ hours a week.", "revision_reason": "Interviews"},
            headers=h,
        )
    assert missing_reason.status_code == 422
    body = revised.json()
    assert revised.status_code == 201 and body["state"] == "draft"
    assert [v["version_no"] for v in body["versions"]] == [1, 2]
    assert body["versions"][0]["claim"] == TESTABLE["claim"]  # original wording kept
    assert body["current"]["version_no"] == 2 and body["evidence"] == []
    assert [l["version_no"] for l in body["history"]] == [1]  # link kept on version 1


@pytest.mark.asyncio(loop_scope="session")
async def test_versions_and_links_cannot_be_updated_in_the_database(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        hypothesis = await create(c, venture_id, h, TESTABLE)
        record = await add_evidence(c, venture_id, h)
        await link(c, venture_id, h, record["id"], hypothesis["id"], "contradicts")
    async with async_session() as session:
        org_id = (await session.execute(select(Organization.id).where(Organization.slug == org_slug))).scalar_one()
        for statement in (
            "UPDATE hypothesis_versions SET claim = 'rewritten' WHERE hypothesis_id = :id",
            "UPDATE evidence_links SET polarity = 'supports' WHERE venture_id = :venture",
        ):
            await set_current_organization(session, org_id)
            with pytest.raises(DBAPIError, match="immutable"):
                await session.execute(text(statement), {"id": hypothesis["id"], "venture": str(venture_id)})
            await session.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_backlog_ranks_untested_high_risk_first_and_shows_basis(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        copy_change = await create(c, venture_id, h, {**TESTABLE, "claim": "Headline B converts better.", "impact": 1, "uncertainty": 2})
        pricing = await create(c, venture_id, h, {**TESTABLE, "claim": "Landlords pay 99/month.", "impact": 5, "uncertainty": 5})
        middle = await create(c, venture_id, h, {**TESTABLE, "claim": "Tenants report via app.", "impact": 3, "uncertainty": 3})
        backlog = (await c.get(hyp_url(venture_id, "/backlog"), headers=h)).json()
    assert backlog["basis"].startswith("impact x uncertainty")
    assert [i["key"] for i in backlog["items"]] == [pricing["key"], middle["key"], copy_change["key"]]
    assert backlog["items"][0]["current"]["risk_score"] == 25


@pytest.mark.asyncio(loop_scope="session")
async def test_two_organizations_cannot_see_each_others_hypotheses(tenants):
    org_a, email_a, venture_a = await tenants.make()
    org_b, email_b, venture_b = await tenants.make()
    h_a, h_b = headers(org_a, email_a), headers(org_b, email_b)
    async with client() as c:
        hypothesis = await create(c, venture_a, h_a, TESTABLE)
        record_b = await add_evidence(c, venture_b, h_b)
        assert (await c.get(hyp_url(venture_a), headers=h_b)).status_code == 404
        assert (await c.get(hyp_url(venture_b, f"/{hypothesis['id']}"), headers=h_b)).status_code == 404
        assert (await transition(c, venture_b, h_b, hypothesis["id"], "ready_to_test")).status_code == 404
        # B can't link its own evidence to A's hypothesis.
        assert (await link(c, venture_b, h_b, record_b["id"], hypothesis["id"], "supports")).status_code == 404
        assert (await c.get(hyp_url(venture_b), headers=h_b)).json() == []

    async with async_session() as session:
        org = (await session.execute(select(Organization).where(Organization.slug == org_b))).scalar_one()
        await set_current_organization(session, org.id)
        assert uuid.UUID(hypothesis["id"]) not in (await session.execute(select(Hypothesis.id))).scalars().all()
        assert (await session.execute(select(HypothesisVersion.id))).scalars().all() == []
        assert (await session.execute(select(EvidenceLink.id))).scalars().all() == []
