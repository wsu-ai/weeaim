"""Evidence gates G1-G6 (EEAIM v2.0 SRS section 3, E04-01) and the risk
register's effect on them (E10-01, AT-06). Deterministic: no AI calls.

The key acceptance case (E04-01, AT-01): a venture with every stage marked
complete but only synthetic evidence passes no gate.
"""

import pytest
from sqlalchemy import select

from app.db import async_session
from app.models import Organization, WizardResponse, WizardStage
from app.tenancy import set_current_organization
from tests.test_evidence_ledger import add_evidence, evidence_url, tenants  # noqa: F401
from tests.test_idea_research import client, headers
from tests.test_personas import LANDLORD, save_personas

TESTABLE = {
    "metric": "Share of interviewees",
    "threshold": ">= 6 of 10",
    "falsification_condition": "< 4 of 10",
}
CRITICAL_RISK = {
    "title": "Contractors enter tenants' homes unvetted",
    "lens": "people",
    "category": "safety",
    "severity": "critical",
    "residual_severity": "critical",
}


def gates_url(venture_id) -> str:
    return f"/api/ventures/{venture_id}/gates"


async def gate_states(c, venture_id, h) -> dict[str, dict]:
    body = (await c.get(gates_url(venture_id), headers=h)).json()
    return {g["id"]: g for g in body["gates"]}


async def seed_responses(org_slug: str, venture_id, items: dict[str, tuple[dict, dict | None, str]]) -> None:
    """Writes stage responses directly: {slug: (answers, ai_analysis, status)}."""
    async with async_session() as session:
        org_id = (await session.execute(select(Organization.id).where(Organization.slug == org_slug))).scalar_one()
        stage_ids = dict((await session.execute(select(WizardStage.slug, WizardStage.id))).all())
        await set_current_organization(session, org_id)
        for slug, (answers, analysis, status) in items.items():
            session.add(
                WizardResponse(
                    venture_id=venture_id, wizard_stage_id=stage_ids[slug], status=status,
                    answers=answers, ai_analysis=analysis,
                )
            )
        await session.commit()


async def supported_hypothesis(c, venture_id, h, stage: str, origin: str = "direct_interview") -> dict:
    """A hypothesis for a stage, supported by one reviewed record of the origin."""
    hypothesis = (
        await c.post(
            f"/api/ventures/{venture_id}/hypotheses",
            json={"claim": f"Claim for {stage}", "stage_slug": stage, **TESTABLE},
            headers=h,
        )
    ).json()
    for state in ("ready_to_test", "testing"):
        await c.post(f"/api/ventures/{venture_id}/hypotheses/{hypothesis['id']}/transition", json={"to": state}, headers=h)
    record = await add_evidence(c, venture_id, h, origin=origin)
    review = await c.post(evidence_url(venture_id, f"/{record['id']}/review"), json={"state": "reviewed"}, headers=h)
    assert review.status_code == 200, review.text
    await c.post(
        evidence_url(venture_id, f"/{record['id']}/links"),
        json={"hypothesis_id": hypothesis["id"], "polarity": "supports"},
        headers=h,
    )
    moved = await c.post(
        f"/api/ventures/{venture_id}/hypotheses/{hypothesis['id']}/transition", json={"to": "supported"}, headers=h
    )
    assert moved.status_code == 200, moved.text
    return hypothesis


PROTOCOL = {
    "title": "Concierge pilot",
    "metric": "Landlords who keep using the service after 4 weeks",
    "unit": "landlords",
    "comparator": "at_least",
    "pass_threshold": 3,
    "fail_threshold": 1,
    "sample_size": 5,
    "stop_rule": "Stop early if a safety incident occurs",
    "critical": True,
}


async def registered_experiment(
    c, venture_id, h, value: float | None = None, sample_n: int = 5, complete: bool = True, **overrides
) -> dict:
    """A registered experiment; with a value, a qualifying observation backed
    by a reviewed, consented interview, and (if complete) completed."""
    base = f"/api/ventures/{venture_id}/experiments"
    experiment = (await c.post(base, json={**PROTOCOL, **overrides}, headers=h)).json()
    for state in ("registered", "running"):
        moved = await c.post(f"{base}/{experiment['id']}/transition", json={"to": state}, headers=h)
        assert moved.status_code == 200, moved.text
        experiment = moved.json()
    if value is not None:
        record = await add_evidence(c, venture_id, h, statement="Pilot result log")
        await c.post(evidence_url(venture_id, f"/{record['id']}/review"), json={"state": "reviewed"}, headers=h)
        observed = await c.post(
            f"{base}/{experiment['id']}/observations",
            json={"evidence_id": record["id"], "value": value, "sample_n": sample_n}, headers=h,
        )
        assert observed.status_code == 201, observed.text
        experiment = observed.json()
        if complete:
            done = await c.post(f"{base}/{experiment['id']}/transition", json={"to": "completed"}, headers=h)
            assert done.status_code == 200, done.text
            experiment = done.json()
    return experiment


PASSING_STAGES = {
    "mvp": ({"build_plan": "Concierge desk run by the founders", "test_plan": "4-week pilot with 5 landlords"}, None, "completed"),
    "financial_analysis": (
        {"projection": {"metrics": {"currency": "USD", "seed_required": 0, "seed_covered_by_planned_raise": True},
                        "warnings": []}},
        None,
        "completed",
    ),
    "marketing_plan": ({}, {"kind": "marketing_plan", "budget": {"over_projection": False}}, "completed"),
}


async def make_passing_venture(
    c, org_slug: str, venture_id, h, stages: dict | None = None, experiment_value: float = 4
) -> None:
    """Data that passes G1-G5: real, reviewed, consented evidence behind the
    problem, customer and value claims, a registered critical experiment
    with a real passing observation, MVP, finance and a reconciled budget."""
    for stage in ("problem_definition", "customer_definition", "value_proposition"):
        await supported_hypothesis(c, venture_id, h, stage)
    await registered_experiment(c, venture_id, h, value=experiment_value)
    await seed_responses(org_slug, venture_id, stages or PASSING_STAGES)


@pytest.mark.asyncio(loop_scope="session")
async def test_policy_version_and_empty_venture_passes_nothing(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        body = (await c.get(gates_url(venture_id), headers=h)).json()
    assert body["policy_version"] == "2027.1"
    assert body["faculty_review"] == "not_configured"
    assert [g["id"] for g in body["gates"]] == ["G1", "G2", "G3", "G4", "G5", "G6"]
    assert all(g["state"] == "not_ready" for g in body["gates"])


@pytest.mark.asyncio(loop_scope="session")
async def test_completed_synthetic_only_venture_passes_no_gate(tenants):
    """E04-01 / AT-01: completing every stage with persona (synthetic)
    evidence can't establish problem, demand or anything else."""
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        persona_id = (await save_personas(c, venture_id, h, [LANDLORD])).json()["answers"]["personas"][0]["id"]
        for stage in ("problem_definition", "customer_definition", "value_proposition"):
            hypothesis = (
                await c.post(f"/api/ventures/{venture_id}/hypotheses",
                             json={"claim": "x", "stage_slug": stage, **TESTABLE}, headers=h)
            ).json()
            synthetic = (
                await c.post(f"/api/ventures/{venture_id}/personas/{persona_id}/evidence",
                             json={"statement": "Persona would pay."}, headers=h)
            ).json()
            await c.post(evidence_url(venture_id, f"/{synthetic['id']}/review"), json={"state": "reviewed"}, headers=h)
            await c.post(evidence_url(venture_id, f"/{synthetic['id']}/links"),
                         json={"hypothesis_id": hypothesis["id"], "polarity": "supports"}, headers=h)
        await seed_responses(org_slug, venture_id, {
            "problem_definition": ({}, None, "completed"),
            "customer_definition": ({}, None, "completed"),
            "value_proposition": ({}, None, "completed"),
        })
        states = await gate_states(c, venture_id, h)
    assert states["G1"]["failed"] == ["no_registered_problem_hypothesis", "no_registered_customer_hypothesis",
                                       "no_supported_problem_or_customer_claim"]
    assert states["G2"]["state"] == "not_ready" and states["G2"]["failed"] == ["no_real_demand_evidence"]
    assert all(g["state"] != "passed" for g in states.values())


@pytest.mark.asyncio(loop_scope="session")
async def test_minimum_real_data_passes_g1_to_g5(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        await make_passing_venture(c, org_slug, venture_id, h)
        states = await gate_states(c, venture_id, h)
    for gate in ("G1", "G2", "G3", "G4", "G5"):
        assert states[gate]["state"] == "passed", (gate, states[gate])
    assert states["G1"]["evidence_ids"] and states["G2"]["evidence_ids"]
    assert states["G6"]["failed"] == ["no_submitted_decision"]


@pytest.mark.asyncio(loop_scope="session")
async def test_secondary_source_never_shows_demand(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        hypothesis = (
            await c.post(f"/api/ventures/{venture_id}/hypotheses",
                         json={"claim": "Landlords pay 99", "stage_slug": "value_proposition", **TESTABLE}, headers=h)
        ).json()
        report = await add_evidence(c, venture_id, h, origin="secondary_source", statement="Industry report says so.")
        await c.post(evidence_url(venture_id, f"/{report['id']}/review"), json={"state": "reviewed"}, headers=h)
        await c.post(evidence_url(venture_id, f"/{report['id']}/links"),
                     json={"hypothesis_id": hypothesis["id"], "polarity": "supports"}, headers=h)
        states = await gate_states(c, venture_id, h)
    assert states["G2"]["state"] == "not_ready"


@pytest.mark.asyncio(loop_scope="session")
async def test_critical_risk_blocks_g3_until_mitigated(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        await make_passing_venture(c, org_slug, venture_id, h)
        risk = (await c.post(f"/api/ventures/{venture_id}/risks", json=CRITICAL_RISK, headers=h)).json()
        blocked = await gate_states(c, venture_id, h)
        accepted = (
            await c.patch(f"/api/ventures/{venture_id}/risks/{risk['id']}",
                          json={**CRITICAL_RISK, "status": "accepted", "expected_row_version": risk["row_version"]},
                          headers=h)
        ).json()
        still_blocked = await gate_states(c, venture_id, h)
        await c.patch(
            f"/api/ventures/{venture_id}/risks/{risk['id']}",
            json={**CRITICAL_RISK, "residual_severity": "medium", "status": "mitigated",
                  "mitigation": "Vetted, insured contractors only; tenant present", "expected_row_version": accepted["row_version"]},
            headers=h,
        )
        cleared = await gate_states(c, venture_id, h)
    assert blocked["G3"]["state"] == "blocked" and blocked["G3"]["risk_ids"] == [risk["id"]]
    assert still_blocked["G3"]["state"] == "blocked"  # accepting a critical risk isn't mitigating it
    assert cleared["G3"]["state"] == "passed"


@pytest.mark.asyncio(loop_scope="session")
async def test_failed_experiment_marketing_overspend_and_contradictions(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    stages = {
        **PASSING_STAGES,
        "marketing_plan": ({}, {"budget": {"over_projection": True}}, "completed"),
        "financial_analysis": (
            {"projection": {"metrics": {"seed_required": 50000, "seed_covered_by_planned_raise": False}}},
            None, "completed",
        ),
    }
    async with client() as c:
        await make_passing_venture(c, org_slug, venture_id, h, stages, experiment_value=0)  # fails the pilot
        # A reviewed, real contradiction on a supported hypothesis.
        hypotheses = (await c.get(f"/api/ventures/{venture_id}/hypotheses", headers=h)).json()
        against = await add_evidence(c, venture_id, h, statement="Uses one trusted contractor; no problem.")
        await c.post(evidence_url(venture_id, f"/{against['id']}/review"), json={"state": "reviewed"}, headers=h)
        await c.post(evidence_url(venture_id, f"/{against['id']}/links"),
                     json={"hypothesis_id": hypotheses[0]["id"], "polarity": "contradicts"}, headers=h)
        states = await gate_states(c, venture_id, h)
    assert "critical_experiment_failed" in states["G4"]["failed"]
    assert "unresolved_contradictions" in states["G4"]["failed"]
    assert states["G4"]["hypotheses"] == [hypotheses[0]["key"]]
    assert set(states["G5"]["failed"]) == {"seed_not_covered", "marketing_budget_over_projection"}


@pytest.mark.asyncio(loop_scope="session")
async def test_gates_and_risks_are_tenant_isolated(tenants):
    org_a, email_a, venture_a = await tenants.make()
    org_b, email_b, venture_b = await tenants.make()
    h_a, h_b = headers(org_a, email_a), headers(org_b, email_b)
    async with client() as c:
        risk = (await c.post(f"/api/ventures/{venture_a}/risks", json=CRITICAL_RISK, headers=h_a)).json()
        assert (await c.get(gates_url(venture_a), headers=h_b)).status_code == 404
        assert (await c.get(f"/api/ventures/{venture_a}/risks", headers=h_b)).status_code == 404
        assert (
            await c.patch(f"/api/ventures/{venture_b}/risks/{risk['id']}",
                          json={**CRITICAL_RISK, "expected_row_version": 1}, headers=h_b)
        ).status_code == 404
        assert (await c.get(f"/api/ventures/{venture_b}/risks", headers=h_b)).json() == []
        # B's gates don't see A's critical risk.
        states = await gate_states(c, venture_b, h_b)
    assert states["G3"]["state"] == "not_ready" and "critical_risk_unresolved" not in states["G3"]["failed"]
