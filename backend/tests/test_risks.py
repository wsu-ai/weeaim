"""Risk register (EEAIM v2.0 SRS E10-01): validation, the blocking rule,
optimistic concurrency and audit. Isolation is covered in test_gates.py.
"""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.db import async_session
from app.models import AuditLog, Organization
from app.tenancy import set_current_organization
from tests.test_evidence_ledger import tenants  # noqa: F401
from tests.test_gates import CRITICAL_RISK
from tests.test_idea_research import client, headers


def risks_url(venture_id, suffix: str = "") -> str:
    return f"/api/ventures/{venture_id}/risks{suffix}"


@pytest.mark.asyncio(loop_scope="session")
async def test_create_list_and_blocking_flag(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        critical = (await c.post(risks_url(venture_id), json=CRITICAL_RISK, headers=h)).json()
        minor = (
            await c.post(risks_url(venture_id), json={**CRITICAL_RISK, "title": "Typos", "severity": "low",
                                                       "residual_severity": "low"}, headers=h)
        ).json()
        listed = (await c.get(risks_url(venture_id), headers=h)).json()
        bad_lens = await c.post(risks_url(venture_id), json={**CRITICAL_RISK, "lens": "vibes"}, headers=h)
    assert critical["blocking"] is True and critical["status"] == "open"
    assert minor["blocking"] is False
    assert [r["id"] for r in listed] == [critical["id"], minor["id"]]
    assert bad_lens.status_code == 422


@pytest.mark.asyncio(loop_scope="session")
async def test_mitigated_or_closed_needs_mitigation_text(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        response = await c.post(risks_url(venture_id), json={**CRITICAL_RISK, "status": "mitigated"}, headers=h)
    assert response.status_code == 422
    # The database refuses it too, whatever the API does.
    async with async_session() as session:
        org_id = (await session.execute(select(Organization.id).where(Organization.slug == org_slug))).scalar_one()
        await set_current_organization(session, org_id)
        with pytest.raises(DBAPIError, match="ck_risk_mitigation_required"):
            await session.execute(
                text(
                    "INSERT INTO risks (organization_id, venture_id, title, lens, category, severity, "
                    "residual_severity, status) VALUES (:o, :v, 't', 'people', 'safety', 'high', 'high', 'closed')"
                ),
                {"o": org_id, "v": venture_id},
            )
        await session.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_accepted_critical_risk_still_blocks_and_stale_edits_conflict(tenants):
    org_slug, email, venture_id = await tenants.make()
    h = headers(org_slug, email)
    async with client() as c:
        risk = (await c.post(risks_url(venture_id), json=CRITICAL_RISK, headers=h)).json()
        accepted = await c.patch(risks_url(venture_id, f"/{risk['id']}"),
                                 json={**CRITICAL_RISK, "status": "accepted", "expected_row_version": risk["row_version"]},
                                 headers=h)
        stale = await c.patch(risks_url(venture_id, f"/{risk['id']}"),
                              json={**CRITICAL_RISK, "expected_row_version": risk["row_version"]}, headers=h)
    assert accepted.status_code == 200 and accepted.json()["blocking"] is True
    assert stale.status_code == 409 and stale.json()["detail"] == "risk_changed_elsewhere"

    async with async_session() as session:
        org_id = (await session.execute(select(Organization.id).where(Organization.slug == org_slug))).scalar_one()
        await set_current_organization(session, org_id)
        actions = (
            await session.execute(select(AuditLog.action).where(AuditLog.resource_id == uuid.UUID(risk["id"])))
        ).scalars().all()
    assert sorted(actions) == ["risk.create", "risk.update"]
