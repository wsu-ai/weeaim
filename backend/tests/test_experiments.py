"""Preregistered experiments (EEAIM v2.0 SRS E08, S12-01/02, AT-03).

Outcomes come only from registered experiments whose observations rest on
reviewed, real evidence -- never from synthetic evidence or from results
typed into the Stage 12 plan. No AI calls.
"""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import async_session
from app.models import Organization
from app.tenancy import set_current_organization
from tests.test_evidence_ledger import add_evidence, evidence_url, tenants  # noqa: F401
from tests.test_gates import PROTOCOL, gate_states, registered_experiment, seed_responses
from tests.test_idea_research import client, headers
from tests.test_personas import LANDLORD, save_personas


def exp_url(venture_id, suffix: str = "") -> str:
    return f"/api/ventures/{venture_id}/experiments{suffix}"


async def transition(c, venture_id, h, experiment_id, to: str):
    return await c.post(exp_url(venture_id, f"/{experiment_id}/transition"), json={"to": to}, headers=h)


@pytest.mark.asyncio(loop_scope="session")
async def test_registration_needs_a_complete_protocol(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        vague = (await c.post(exp_url(venture_id), json={"title": "Talk to people"}, headers=h)).json()
        refused = await transition(c, venture_id, h, vague["id"], "registered")
        full = (await c.post(exp_url(venture_id), json=PROTOCOL, headers=h)).json()
        registered = await transition(c, venture_id, h, full["id"], "registered")
    assert (vague["key"], full["key"]) == ("E-001", "E-002")
    assert vague["state"] == "draft" and vague["outcome"] == "not_run"
    assert refused.status_code == 409
    assert refused.json()["detail"]["problems"] == [
        "missing:metric", "missing:pass_threshold", "missing:sample_size", "missing:stop_rule",
    ]
    assert registered.status_code == 200
    body = registered.json()
    assert body["state"] == "registered" and body["registered_at"]


@pytest.mark.asyncio(loop_scope="session")
async def test_amending_a_registered_protocol_keeps_the_original(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        experiment = await registered_experiment(c, venture_id, h)
        no_reason = await c.post(exp_url(venture_id, f"/{experiment['id']}/versions"),
                                 json={**{k: v for k, v in PROTOCOL.items() if k != "title"}, "pass_threshold": 2},
                                 headers=h)
        amended = await c.post(
            exp_url(venture_id, f"/{experiment['id']}/versions"),
            json={**{k: v for k, v in PROTOCOL.items() if k != "title"}, "pass_threshold": 2,
                  "amendment_reason": "Only 4 landlords could join"},
            headers=h,
        )
    assert no_reason.status_code == 422
    body = amended.json()
    assert [v["version_no"] for v in body["versions"]] == [1, 2]
    assert body["versions"][0]["pass_threshold"] == 3 and body["current"]["pass_threshold"] == 2
    assert body["current"]["amendment_reason"] == "Only 4 landlords could join"
    assert body["state"] == "running"  # amending doesn't reset the run


@pytest.mark.asyncio(loop_scope="session")
async def test_outcomes_follow_the_evaluator_and_the_sample_rule(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        passed = await registered_experiment(c, venture_id, h, value=4, complete=False)
        failed = await registered_experiment(c, venture_id, h, value=1, complete=False)
        between = await registered_experiment(c, venture_id, h, value=2, complete=False)
        small = await registered_experiment(c, venture_id, h, value=5, sample_n=3, complete=False)
    assert passed["outcome"] == "passed"
    assert failed["outcome"] == "failed"
    assert between["outcome"] == "inconclusive"
    assert (small["outcome"], small["outcome_reason"]) == ("inconclusive", "insufficient_sample")
    assert passed["rule_version"] == "2027.1"


@pytest.mark.asyncio(loop_scope="session")
async def test_synthetic_or_unreviewed_observations_never_count(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        experiment = await registered_experiment(c, venture_id, h)
        persona_id = (await save_personas(c, venture_id, h, [LANDLORD])).json()["answers"]["personas"][0]["id"]
        synthetic = (await c.post(f"/api/ventures/{venture_id}/personas/{persona_id}/evidence",
                                  json={"statement": "Persona would stay."}, headers=h)).json()
        await c.post(evidence_url(venture_id, f"/{synthetic['id']}/review"), json={"state": "reviewed"}, headers=h)
        unreviewed = await add_evidence(c, venture_id, h)
        for evidence_id in (synthetic["id"], unreviewed["id"]):
            await c.post(exp_url(venture_id, f"/{experiment['id']}/observations"),
                         json={"evidence_id": evidence_id, "value": 5, "sample_n": 5}, headers=h)
        body = (await c.get(exp_url(venture_id), headers=h)).json()["experiments"][0]
        complete = await transition(c, venture_id, h, experiment["id"], "completed")
    assert body["outcome"] == "not_run" and body["outcome_reason"] == "no_qualifying_observation"
    assert [o["counts"] for o in body["observations"]] == [False, False]
    assert complete.status_code == 409
    assert complete.json()["detail"]["problems"] == ["no_qualifying_observation"]


@pytest.mark.asyncio(loop_scope="session")
async def test_eight_unrun_tests_count_as_eight_not_run(tenants):
    """S12-02 / AT-03: counts reconcile -- 8 registered unrun tests are 8 not run, 0 passed."""
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        for _ in range(8):
            await registered_experiment(c, venture_id, h)
        summary = (await c.get(exp_url(venture_id), headers=h)).json()["summary"]
        dossier = (await c.get(f"/api/ventures/{venture_id}/decision-dossier", headers=h)).json()
    assert summary["total"] == 8
    assert summary["counts"] == {"passed": 0, "failed": 0, "inconclusive": 0, "not_run": 8}
    assert dossier["experiments"]["counts"]["not_run"] == 8


@pytest.mark.asyncio(loop_scope="session")
async def test_importing_the_stage_12_plan_copies_protocol_never_results(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    plan = {
        "experiments": [
            {"id": "a1", "title": "Pricing test", "assumption_tested": "Landlords pay 99", "method_type": "pricing_test",
             "method": "Offer", "participants": "10 landlords", "sample_size": 10, "metric": "Sign-ups", "unit": "people",
             "comparator": "at_least", "pass_threshold": 4, "fail_threshold": 1, "critical": True, "phase": 1,
             "duration_weeks": 2, "cost_estimate": "$0"},
            {"id": "a2", "title": "Log", "metric": "Hours", "comparator": "at_most", "pass_threshold": 2, "critical": False},
        ]
    }
    # The founder typed a "passed" result into Stage 12: it must not carry over.
    await seed_responses(org_slug, venture_id, {
        "validation_plan": ({"experiment_results": {"a1": {"value": 9}}, "experiment_outcomes": {"a1": "passed"}},
                            plan, "completed"),
    })
    async with client() as c:
        first = (await c.post(exp_url(venture_id, "/import-plan"), json={}, headers=h)).json()
        again = (await c.post(exp_url(venture_id, "/import-plan"), json={}, headers=h)).json()
        gates = await gate_states(c, venture_id, h)
    created = first["created"]
    assert [(e["source"], e["source_ref"], e["state"], e["outcome"]) for e in created] == [
        ("ai_plan", "a1", "draft", "not_run"), ("ai_plan", "a2", "draft", "not_run"),
    ]
    assert created[0]["current"]["pass_threshold"] == 4 and created[0]["current"]["critical"] is True
    assert created[0]["current"]["budget"] == "$0"
    assert again["created"] == []  # no duplicates
    assert "no_registered_experiments" in gates["G4"]["failed"]  # drafts and typed-in results don't count


@pytest.mark.asyncio(loop_scope="session")
async def test_versions_and_observations_are_immutable_and_isolated(tenants):
    org_a, email_a, venture_a = await tenants.make()
    org_b, email_b, venture_b = await tenants.make()
    h_a, h_b = headers(org_a, email_a), headers(org_b, email_b)
    async with client() as c:
        experiment = await registered_experiment(c, venture_a, h_a, value=4, complete=False)
        assert (await c.get(exp_url(venture_a), headers=h_b)).status_code == 404
        assert (await transition(c, venture_b, h_b, experiment["id"], "cancelled")).status_code == 404
        record_b = await add_evidence(c, venture_b, h_b)
        cross = await c.post(exp_url(venture_a, f"/{experiment['id']}/observations"),
                             json={"evidence_id": record_b["id"], "value": 1, "sample_n": 5}, headers=h_a)
        assert cross.status_code == 404  # A can't cite B's evidence
        assert (await c.get(exp_url(venture_b), headers=h_b)).json()["experiments"] == []
    async with async_session() as session:
        org_id = (await session.execute(select(Organization.id).where(Organization.slug == org_a))).scalar_one()
        for statement in ("UPDATE experiment_versions SET pass_threshold = 0", "UPDATE experiment_observations SET value = 99"):
            await set_current_organization(session, org_id)
            with pytest.raises(DBAPIError, match="immutable"):
                await session.execute(text(statement))
            await session.rollback()
