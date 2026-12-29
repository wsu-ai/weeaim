"""EEAIM v2.0 evidence ledger (SRS E01): fixed origin, review state,
withdrawal, synthetic persona evidence and tenant isolation.

No live AI calls: persona evidence is saved from the stage answers only.
"""

import uuid

import pytest
import pytest_asyncio
from sqlalchemy import delete, select, text
from sqlalchemy.exc import DBAPIError

from app.db import async_session
from app.models import (
    AuditLog,
    Consent,
    EvidenceLink,
    EvidenceRecord,
    Hypothesis,
    HypothesisVersion,
    Organization,
    Respondent,
    Risk,
    DfvAssessment,
    Experiment,
    ExperimentObservation,
    ExperimentVersion,
)
from app.tenancy import set_current_organization
from tests.test_idea_research import Tenants, client, headers
from tests.test_personas import LANDLORD, save_personas


class LedgerTenants(Tenants):
    """Tenants whose cleanup also removes the ledger tables' rows first."""

    async def cleanup(self) -> None:
        for org_slug, _ in self.created:
            async with async_session() as session:
                org = (await session.execute(select(Organization).where(Organization.slug == org_slug))).scalar_one()
                await set_current_organization(session, org.id)
                for model in (
                    ExperimentObservation, ExperimentVersion, Experiment, DfvAssessment,
                    EvidenceLink, HypothesisVersion, Hypothesis, EvidenceRecord, Consent, Respondent, Risk,
                ):
                    await session.execute(delete(model).where(model.organization_id == org.id))
                await session.commit()
        await super().cleanup()


@pytest_asyncio.fixture(loop_scope="session")
async def tenants():
    t = LedgerTenants()
    yield t
    await t.cleanup()


def evidence_url(venture_id, suffix: str = "") -> str:
    return f"/api/ventures/{venture_id}/evidence{suffix}"


INTERVIEW = {
    "origin": "direct_interview",
    "statement": "Owner of 6 rental units spends ~3 hours a week chasing repair contractors.",
    "observed_at": "2026-12-10",
    "geography": "Daejeon",
    "method": "30-minute semi-structured interview",
    "sample_size": 1,
}


async def consented_respondent(c, venture_id, h) -> tuple[str, str]:
    """An eligible respondent with an active consent: (respondent_id, consent_id)."""
    respondent = (
        await c.post(f"/api/ventures/{venture_id}/respondents", json={"eligibility": "eligible"}, headers=h)
    ).json()
    consent = (
        await c.post(
            f"/api/ventures/{venture_id}/respondents/{respondent['id']}/consents",
            json={"purpose": "Customer discovery interview", "scope": "Notes for venture research"},
            headers=h,
        )
    ).json()
    return respondent["id"], consent["id"]


async def add_evidence(c, venture_id, h, consented: bool = True, **overrides) -> dict:
    """Adds evidence (an interview by default). Since slice 2, an interview can
    only be reviewed with a consented respondent, so one is attached unless
    consented=False or the caller passes its own."""
    body = {**INTERVIEW, **overrides}
    if consented and body["origin"] == "direct_interview" and "respondent_id" not in body:
        body["respondent_id"], body["consent_id"] = await consented_respondent(c, venture_id, h)
    response = await c.post(evidence_url(venture_id), json=body, headers=h)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio(loop_scope="session")
async def test_create_and_list_keeps_provenance_and_starts_unreviewed(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        created = await add_evidence(c, venture_id, h)
        listed = (await c.get(evidence_url(venture_id), headers=h)).json()
    assert created["origin"] == "direct_interview" and created["origin_group"] == "real"
    assert created["review_state"] == "unreviewed" and created["qualifies"] is False
    assert created["observed_at"] == "2026-12-10" and created["sample_size"] == 1
    assert [e["id"] for e in listed] == [created["id"]]


@pytest.mark.asyncio(loop_scope="session")
async def test_clients_cannot_create_synthetic_or_ai_origin(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        for origin in ("synthetic_dialogue", "ai_assumption", "ai_derived", "made_up"):
            response = await c.post(evidence_url(venture_id), json={**INTERVIEW, "origin": origin}, headers=h)
            assert response.status_code == 422, origin


@pytest.mark.asyncio(loop_scope="session")
async def test_origin_change_is_rejected_and_audited(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        created = await add_evidence(c, venture_id, h, origin="secondary_source")
        response = await c.patch(
            evidence_url(venture_id, f"/{created['id']}"), json={"origin": "direct_interview"}, headers=h
        )
        after = (await c.get(evidence_url(venture_id), headers=h)).json()[0]
    assert response.status_code == 422 and response.json()["detail"] == "evidence_origin_immutable"
    assert after["origin"] == "secondary_source"
    async with async_session() as session:
        org = (await session.execute(select(Organization).where(Organization.slug == org_slug))).scalar_one()
        await set_current_organization(session, org.id)
        actions = (
            await session.execute(select(AuditLog.action).where(AuditLog.resource_id == uuid.UUID(created["id"])))
        ).scalars().all()
    assert "evidence.origin_change_rejected" in actions


@pytest.mark.asyncio(loop_scope="session")
async def test_database_trigger_blocks_origin_change_even_for_raw_sql(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        persona_id = (await save_personas(c, venture_id, h, [LANDLORD])).json()["answers"]["personas"][0]["id"]
        synthetic = (
            await c.post(
                f"/api/ventures/{venture_id}/personas/{persona_id}/evidence",
                json={"statement": "Persona said they would pay 99 a month."},
                headers=h,
            )
        ).json()
    async with async_session() as session:
        org = (await session.execute(select(Organization).where(Organization.slug == org_slug))).scalar_one()
        await set_current_organization(session, org.id)
        with pytest.raises(DBAPIError, match="immutable"):
            await session.execute(
                text("UPDATE evidence_records SET origin = 'direct_interview' WHERE id = :id"),
                {"id": synthetic["id"]},
            )
        await session.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_persona_evidence_is_always_synthetic_and_never_qualifies(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        persona_id = (await save_personas(c, venture_id, h, [LANDLORD])).json()["answers"]["personas"][0]["id"]
        response = await c.post(
            f"/api/ventures/{venture_id}/personas/{persona_id}/evidence",
            # An origin sent by the client is ignored.
            json={"statement": "Would pay for faster repairs.", "origin": "transaction"},
            headers=h,
        )
        saved = response.json()
        reviewed = (
            await c.post(evidence_url(venture_id, f"/{saved['id']}/review"), json={"state": "reviewed"}, headers=h)
        ).json()
        missing = await c.post(
            f"/api/ventures/{venture_id}/personas/no-such-persona/evidence", json={"statement": "x"}, headers=h
        )
    assert response.status_code == 201
    assert saved["origin"] == "synthetic_dialogue" and saved["origin_group"] == "synthetic"
    assert saved["persona_id"] == persona_id
    assert reviewed["review_state"] == "reviewed" and reviewed["qualifies"] is False
    assert missing.status_code == 404


@pytest.mark.asyncio(loop_scope="session")
async def test_review_editing_and_concurrency(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        created = await add_evidence(c, venture_id, h)
        reviewed = (
            await c.post(evidence_url(venture_id, f"/{created['id']}/review"), json={"state": "reviewed"}, headers=h)
        ).json()
        stale_edit = await c.patch(
            evidence_url(venture_id, f"/{created['id']}"),
            json={"statement": "Edited", "expected_row_version": created["row_version"]},
            headers=h,
        )
        edited = await c.patch(
            evidence_url(venture_id, f"/{created['id']}"),
            json={"statement": "Edited", "expected_row_version": reviewed["row_version"]},
            headers=h,
        )
    assert reviewed["qualifies"] is True
    assert stale_edit.status_code == 409
    # Changed content goes back for review.
    assert edited.status_code == 200
    assert edited.json()["review_state"] == "unreviewed" and edited.json()["qualifies"] is False


@pytest.mark.asyncio(loop_scope="session")
async def test_withdrawn_evidence_is_kept_but_locked(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        created = await add_evidence(c, venture_id, h)
        withdrawn = (
            await c.post(evidence_url(venture_id, f"/{created['id']}/withdraw"), json={"note": "consent"}, headers=h)
        ).json()
        review = await c.post(evidence_url(venture_id, f"/{created['id']}/review"), json={"state": "reviewed"}, headers=h)
        edit = await c.patch(evidence_url(venture_id, f"/{created['id']}"), json={"statement": "x"}, headers=h)
        listed = (await c.get(evidence_url(venture_id), headers=h)).json()
    assert withdrawn["review_state"] == "withdrawn"
    assert review.status_code == 409 and edit.status_code == 409
    assert listed[0]["id"] == created["id"]  # still on record


@pytest.mark.asyncio(loop_scope="session")
async def test_two_organizations_cannot_see_each_others_evidence(tenants):
    org_a, email_a, venture_a = await tenants.make()
    org_b, email_b, venture_b = await tenants.make()
    h_a, h_b = headers(org_a, email_a), headers(org_b, email_b)
    async with client() as c:
        record = await add_evidence(c, venture_a, h_a)
        # B uses A's venture id directly: not found, nothing leaks.
        assert (await c.get(evidence_url(venture_a), headers=h_b)).status_code == 404
        assert (await c.post(evidence_url(venture_a), json=INTERVIEW, headers=h_b)).status_code == 404
        # B's own venture, A's evidence id: not found.
        for path, body in (
            (f"/{record['id']}", {"statement": "x"}),
        ):
            assert (await c.patch(evidence_url(venture_b, path), json=body, headers=h_b)).status_code == 404
        assert (
            await c.post(evidence_url(venture_b, f"/{record['id']}/review"), json={"state": "reviewed"}, headers=h_b)
        ).status_code == 404
        assert (await c.get(evidence_url(venture_b), headers=h_b)).json() == []

    # Raw RLS: B's organization context sees none of A's rows.
    async with async_session() as session:
        org = (await session.execute(select(Organization).where(Organization.slug == org_b))).scalar_one()
        await set_current_organization(session, org.id)
        visible = (await session.execute(select(EvidenceRecord.id))).scalars().all()
    assert uuid.UUID(record["id"]) not in visible

    # Raw RLS: inserting a row for another organization is rejected.
    async with async_session() as session:
        ids = dict((await session.execute(
            select(Organization.slug, Organization.id).where(Organization.slug.in_((org_a, org_b)))
        )).all())
        await set_current_organization(session, ids[org_b])
        session.add(
            EvidenceRecord(
                organization_id=ids[org_a], venture_id=venture_a, origin="direct_interview", statement="forged"
            )
        )
        with pytest.raises(DBAPIError):
            await session.flush()
        await session.rollback()
