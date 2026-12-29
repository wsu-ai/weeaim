"""Stage 15 (Decision & roadmap, SRS S15-01/02, E09-01): the dossier, the
rules for "proceed with a pilot", the required human rationale and the
frozen snapshot. Deterministic -- no AI involved.
"""

import pytest
from sqlalchemy import select

from app.db import async_session
from app.models import Organization, WizardResponse, WizardStage
from app.tenancy import set_current_organization
from tests.test_evidence_ledger import add_evidence, evidence_url, tenants  # noqa: F401
from tests.test_idea_research import client, headers

SLUG = "decision_roadmap"
RATIONALE = (
    "Eight landlord interviews confirmed repair coordination costs them two or more hours a week, "
    "and the concierge pilot met its pre-registered bar."
)


def stage_url(venture_id) -> str:
    return f"/api/ventures/{venture_id}/stages/{SLUG}"


async def put(c, venture_id, h, answers: dict, complete: bool = False):
    return await c.put(stage_url(venture_id), json={"answers": answers, "complete": complete}, headers=h)


async def seed_validation_plan(org_slug: str, venture_id, outcome: str) -> None:
    """A Stage 12 plan with one critical experiment and its computed outcome,
    written directly (the outcome is normally computed from recorded results)."""
    async with async_session() as session:
        org_id = (await session.execute(select(Organization.id).where(Organization.slug == org_slug))).scalar_one()
        stage_id = (await session.execute(select(WizardStage.id).where(WizardStage.slug == "validation_plan"))).scalar_one()
        await set_current_organization(session, org_id)
        session.add(
            WizardResponse(
                venture_id=venture_id,
                wizard_stage_id=stage_id,
                status="completed",
                answers={"experiment_outcomes": {"e1": outcome}, "decision_signal": "proceed"},
                ai_analysis={"experiments": [{"id": "e1", "title": "Concierge pilot", "critical": True}]},
            )
        )
        await session.commit()


async def reviewed_interview(c, venture_id, h) -> dict:
    record = await add_evidence(c, venture_id, h)
    await c.post(evidence_url(venture_id, f"/{record['id']}/review"), json={"state": "reviewed"}, headers=h)
    return record


@pytest.mark.asyncio(loop_scope="session")
async def test_stage_15_is_listed_as_implemented(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        stages = (await c.get(f"/api/ventures/{venture_id}/stages", headers=h)).json()
    stage = next(s for s in stages if s["slug"] == SLUG)
    assert stage["number"] == 15 and stage["implemented"] is True and stage["locked"] is False
    assert [f["name"] for f in stage["question_schema"]["fields"]] == ["rationale", "residual_risks"]


@pytest.mark.asyncio(loop_scope="session")
async def test_proceed_is_blocked_without_passed_critical_tests_or_real_evidence(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        dossier = (await c.get(f"/api/ventures/{venture_id}/decision-dossier", headers=h)).json()
        refused = await put(c, venture_id, h, {"choice": "proceed_pilot", "rationale": RATIONALE}, complete=True)
        hold = await put(c, venture_id, h, {"choice": "hold", "rationale": RATIONALE}, complete=True)
    proceed = dossier["choices"]["proceed_pilot"]
    assert proceed["available"] is False
    assert set(proceed["reasons"]) == {"no_critical_experiments", "no_qualifying_real_evidence"}
    assert all(dossier["choices"][c]["available"] for c in ("validate_further", "pivot", "hold", "stop"))
    assert refused.status_code == 422
    assert refused.json()["detail"]["detail"] == "decision_choice_unavailable"
    assert hold.status_code == 200 and hold.json()["status"] == "completed"


@pytest.mark.asyncio(loop_scope="session")
async def test_failed_critical_test_still_blocks_proceed(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    await seed_validation_plan(org_slug, venture_id, "inconclusive")
    async with client() as c:
        await reviewed_interview(c, venture_id, h)
        dossier = (await c.get(f"/api/ventures/{venture_id}/decision-dossier", headers=h)).json()
    assert dossier["choices"]["proceed_pilot"]["reasons"] == ["critical_experiments_not_passed"]
    assert dossier["experiments"]["critical"] == [{"id": "e1", "title": "Concierge pilot", "outcome": "inconclusive"}]


@pytest.mark.asyncio(loop_scope="session")
async def test_proceed_with_passed_tests_and_real_evidence_freezes_the_dossier(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    await seed_validation_plan(org_slug, venture_id, "passed")
    async with client() as c:
        record = await reviewed_interview(c, venture_id, h)
        answers = {
            "choice": "proceed_pilot",
            "rationale": RATIONALE,
            "residual_risks": "Contractor availability in winter.",
            "evidence_ids": [record["id"], "not-a-real-id"],
            "roadmap_items": [{"task": "Run a 4-week paid pilot with 5 landlords", "owner": "Jane", "cost": 500}],
            # Server-owned: whatever the client sends is replaced.
            "dossier_hash": "forged",
        }
        draft = await put(c, venture_id, h, answers)
        submitted = await put(c, venture_id, h, answers, complete=True)
        revisions = (await c.get(f"{stage_url(venture_id)}/revisions", headers=h)).json()
    assert draft.status_code == 200 and draft.json()["answers"]["dossier_hash"] is None
    body = submitted.json()["answers"]
    assert submitted.status_code == 200 and submitted.json()["status"] == "completed"
    assert len(body["dossier_hash"]) == 64 and body["dossier_hash"] != "forged"
    assert body["dossier_snapshot"]["choices"]["proceed_pilot"]["available"] is True
    assert body["dossier_snapshot"]["evidence"]["qualifying"] == 1
    assert body["evidence_ids"] == [record["id"]]  # unknown ids dropped
    assert body["roadmap_items"][0]["id"]  # assigned by the server
    assert len(revisions) >= 1  # the earlier draft is kept


@pytest.mark.asyncio(loop_scope="session")
async def test_submitting_needs_a_choice_and_a_real_rationale(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        no_choice = await put(c, venture_id, h, {"rationale": RATIONALE}, complete=True)
        short = await put(c, venture_id, h, {"choice": "stop", "rationale": "Not worth it."}, complete=True)
        bad_choice = await put(c, venture_id, h, {"choice": "launch_now"})
    assert no_choice.status_code == 422 and no_choice.json()["detail"]["problems"] == ["choice_required"]
    assert short.status_code == 422 and short.json()["detail"]["problems"] == ["rationale_too_short"]
    assert bad_choice.status_code == 422


@pytest.mark.asyncio(loop_scope="session")
async def test_dossier_is_tenant_isolated(tenants):
    org_a, email_a, venture_a = await tenants.make()
    org_b, email_b, _ = await tenants.make()
    async with client() as c:
        response = await c.get(f"/api/ventures/{venture_a}/decision-dossier", headers=headers(org_b, email_b))
    assert response.status_code == 404
