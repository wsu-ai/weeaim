"""Pseudonymous respondents and consent (EEAIM v2.0 SRS E03, S03-02, S07-02,
AT-09). No names or contact details are accepted; consent history is
immutable except for one withdrawal, which cascades to the evidence.
"""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import async_session
from app.models import Consent, Organization, Respondent
from app.tenancy import set_current_organization
from tests.test_evidence_ledger import INTERVIEW, add_evidence, evidence_url, tenants  # noqa: F401
from tests.test_gates import supported_hypothesis
from tests.test_idea_research import client, headers


def respondents_url(venture_id, suffix: str = "") -> str:
    return f"/api/ventures/{venture_id}/respondents{suffix}"


async def respondent_with_consent(c, venture_id, h, eligibility: str = "eligible") -> tuple[dict, dict]:
    respondent = (await c.post(respondents_url(venture_id), json={"eligibility": eligibility}, headers=h)).json()
    consent = (
        await c.post(respondents_url(venture_id, f"/{respondent['id']}/consents"),
                     json={"purpose": "Discovery interview", "instrument_version": "v1"}, headers=h)
    ).json()
    return respondent, consent


async def org_id(slug: str) -> uuid.UUID:
    async with async_session() as session:
        return (await session.execute(select(Organization.id).where(Organization.slug == slug))).scalar_one()


@pytest.mark.asyncio(loop_scope="session")
async def test_codes_are_assigned_and_personal_data_is_refused(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        first = (await c.post(respondents_url(venture_id), json={"segment": "Small landlords"}, headers=h)).json()
        second = (await c.post(respondents_url(venture_id), json={}, headers=h)).json()
        pii = await c.post(respondents_url(venture_id), json={"name": "Kim", "email": "kim@example.com"}, headers=h)
    assert (first["code"], second["code"]) == ("R-001", "R-002")
    assert first["eligibility"] == "unknown" and first["has_active_consent"] is False
    assert pii.status_code == 422


@pytest.mark.asyncio(loop_scope="session")
async def test_interview_needs_eligible_consented_respondent_to_be_reviewed(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        bare = await add_evidence(c, venture_id, h, consented=False)
        no_respondent = await c.post(evidence_url(venture_id, f"/{bare['id']}/review"), json={"state": "reviewed"}, headers=h)

        unknown, consent = await respondent_with_consent(c, venture_id, h, eligibility="unknown")
        linked = await add_evidence(c, venture_id, h, respondent_id=unknown["id"], consent_id=consent["id"])
        not_eligible = await c.post(evidence_url(venture_id, f"/{linked['id']}/review"), json={"state": "reviewed"}, headers=h)

        no_consent_respondent = (await c.post(respondents_url(venture_id), json={"eligibility": "eligible"}, headers=h)).json()
        no_consent = await add_evidence(c, venture_id, h, respondent_id=no_consent_respondent["id"])
        missing_consent = await c.post(evidence_url(venture_id, f"/{no_consent['id']}/review"), json={"state": "reviewed"}, headers=h)

        await c.patch(respondents_url(venture_id, f"/{unknown['id']}"), json={"eligibility": "eligible"}, headers=h)
        ok = await c.post(evidence_url(venture_id, f"/{linked['id']}/review"), json={"state": "reviewed"}, headers=h)
        # A survey doesn't need a single respondent.
        survey = await add_evidence(c, venture_id, h, origin="survey", statement="7 of 10 chase repairs weekly")
        survey_ok = await c.post(evidence_url(venture_id, f"/{survey['id']}/review"), json={"state": "reviewed"}, headers=h)
    assert no_respondent.status_code == 409
    assert no_respondent.json()["detail"]["problems"] == ["interview_needs_respondent"]
    assert not_eligible.json()["detail"]["problems"] == ["respondent_not_eligible"]
    assert missing_consent.json()["detail"]["problems"] == ["interview_needs_active_consent"]
    assert ok.status_code == 200 and ok.json()["qualifies"] is True
    assert survey_ok.status_code == 200


@pytest.mark.asyncio(loop_scope="session")
async def test_withdrawing_consent_withdraws_evidence_and_stales_verdicts(tenants):
    """AT-09: consent withdrawal -> evidence withdrawn -> dependent verdict stale."""
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        hypothesis = await supported_hypothesis(c, venture_id, h, "problem_definition")
        detail = (await c.get(f"/api/ventures/{venture_id}/hypotheses/{hypothesis['id']}", headers=h)).json()
        record = detail["evidence"][0]["evidence"]
        respondent_id, consent_id = record["respondent_id"], record["consent_id"]
        withdraw = await c.post(
            respondents_url(venture_id, f"/{respondent_id}/consents/{consent_id}/withdraw"),
            json={"note": "Asked to be removed"}, headers=h,
        )
        again = await c.post(respondents_url(venture_id, f"/{respondent_id}/consents/{consent_id}/withdraw"), json={}, headers=h)
        after = (await c.get(f"/api/ventures/{venture_id}/hypotheses/{hypothesis['id']}", headers=h)).json()
        evidence = {e["id"]: e for e in (await c.get(evidence_url(venture_id), headers=h)).json()}
    assert withdraw.status_code == 200 and withdraw.json()["active"] is False
    assert again.status_code == 409
    assert evidence[record["id"]]["review_state"] == "withdrawn"
    assert evidence[record["id"]]["review_note"] == "Consent withdrawn"
    assert after["state"] == "stale"


@pytest.mark.asyncio(loop_scope="session")
async def test_withdrawn_consent_cannot_back_new_evidence(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        respondent, consent = await respondent_with_consent(c, venture_id, h)
        await c.post(respondents_url(venture_id, f"/{respondent['id']}/consents/{consent['id']}/withdraw"), json={}, headers=h)
        response = await c.post(
            evidence_url(venture_id), json={**INTERVIEW, "respondent_id": respondent["id"], "consent_id": consent["id"]},
            headers=h,
        )
    assert response.status_code == 409 and response.json()["detail"] == "consent_withdrawn"


@pytest.mark.asyncio(loop_scope="session")
async def test_ineligible_respondent_evidence_is_rejected_but_kept(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        hypothesis = await supported_hypothesis(c, venture_id, h, "customer_definition")
        record = (await c.get(f"/api/ventures/{venture_id}/hypotheses/{hypothesis['id']}", headers=h)).json()["evidence"][0]["evidence"]
        await c.patch(respondents_url(venture_id, f"/{record['respondent_id']}"),
                      json={"eligibility": "ineligible", "eligibility_note": "Owns no rental units"}, headers=h)
        evidence = {e["id"]: e for e in (await c.get(evidence_url(venture_id), headers=h)).json()}
        after = (await c.get(f"/api/ventures/{venture_id}/hypotheses/{hypothesis['id']}", headers=h)).json()
    assert evidence[record["id"]]["review_state"] == "rejected"
    assert evidence[record["id"]]["review_note"] == "Respondent ineligible"
    assert after["state"] == "stale"


@pytest.mark.asyncio(loop_scope="session")
async def test_consent_history_is_immutable_in_the_database(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        respondent, consent = await respondent_with_consent(c, venture_id, h)
    org = await org_id(org_slug)
    async with async_session() as session:
        await set_current_organization(session, org)
        with pytest.raises(DBAPIError, match="immutable"):
            await session.execute(text("UPDATE consents SET purpose = 'rewritten' WHERE id = :id"), {"id": consent["id"]})
        await session.rollback()
        await set_current_organization(session, org)
        await session.execute(text("UPDATE consents SET withdrawn_at = now() WHERE id = :id"), {"id": consent["id"]})
        await session.commit()
        await set_current_organization(session, org)
        with pytest.raises(DBAPIError, match="already withdrawn"):
            await session.execute(text("UPDATE consents SET withdrawn_at = NULL WHERE id = :id"), {"id": consent["id"]})
        await session.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_respondents_and_consents_are_tenant_isolated(tenants):
    org_a, email_a, venture_a = await tenants.make()
    org_b, email_b, venture_b = await tenants.make()
    h_a, h_b = headers(org_a, email_a), headers(org_b, email_b)
    async with client() as c:
        respondent, consent = await respondent_with_consent(c, venture_a, h_a)
        assert (await c.get(respondents_url(venture_a), headers=h_b)).status_code == 404
        assert (await c.patch(respondents_url(venture_b, f"/{respondent['id']}"), json={"eligibility": "eligible"}, headers=h_b)).status_code == 404
        assert (await c.post(respondents_url(venture_b, f"/{respondent['id']}/consents/{consent['id']}/withdraw"), json={}, headers=h_b)).status_code == 404
        # B can't attach A's respondent to its own evidence.
        cross = await c.post(evidence_url(venture_b), json={**INTERVIEW, "respondent_id": respondent["id"]}, headers=h_b)
        assert cross.status_code == 404
        assert (await c.get(respondents_url(venture_b), headers=h_b)).json() == []
    async with async_session() as session:
        await set_current_organization(session, await org_id(org_b))
        assert (await session.execute(select(Respondent.id))).scalars().all() == []
        assert (await session.execute(select(Consent.id))).scalars().all() == []
