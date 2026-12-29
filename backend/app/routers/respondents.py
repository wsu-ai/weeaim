"""Pseudonymous respondents and their consent history (EEAIM v2.0 SRS E03).

No names or contact details are accepted (extra fields are rejected). A
consent is never edited: it is recorded, and may later be withdrawn once,
which withdraws the evidence that rests on it (app/evidence/respondents.py).
Runs in the caller's organization scope (RLS, via _load_venture).
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.evidence import respondents as rules
from app.models import Consent, Respondent, Venture
from app.routers.evidence import _audit, commit_scoped
from app.routers.ventures import _load_venture

router = APIRouter(prefix="/api/ventures", tags=["respondents"])

Eligibility = Literal["eligible", "ineligible", "unknown"]


class RespondentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    segment: str = Field(default="", max_length=200)
    recruitment_channel: str = Field(default="", max_length=200)
    eligibility: Eligibility = "unknown"
    eligibility_note: str = Field(default="", max_length=500)


class RespondentUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    segment: str | None = Field(default=None, max_length=200)
    recruitment_channel: str | None = Field(default=None, max_length=200)
    eligibility: Eligibility | None = None
    eligibility_note: str | None = Field(default=None, max_length=500)


class ConsentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str = Field(min_length=1, max_length=500)
    scope: str = Field(default="", max_length=500)
    instrument_version: str = Field(default="", max_length=100)


class WithdrawRequest(BaseModel):
    note: str | None = Field(default=None, max_length=500)


class ConsentRead(BaseModel):
    id: uuid.UUID
    respondent_id: uuid.UUID
    purpose: str
    scope: str
    instrument_version: str
    captured_at: datetime
    withdrawn_at: datetime | None
    withdrawal_note: str | None
    active: bool


class RespondentRead(BaseModel):
    id: uuid.UUID
    code: str
    segment: str
    recruitment_channel: str
    eligibility: str
    eligibility_note: str
    consents: list[ConsentRead]
    has_active_consent: bool
    created_at: datetime


def consent_read(consent: Consent) -> ConsentRead:
    return ConsentRead(
        id=consent.id,
        respondent_id=consent.respondent_id,
        purpose=consent.purpose,
        scope=consent.scope,
        instrument_version=consent.instrument_version,
        captured_at=consent.captured_at,
        withdrawn_at=consent.withdrawn_at,
        withdrawal_note=consent.withdrawal_note,
        active=consent.withdrawn_at is None,
    )


def respondent_read(respondent: Respondent, consents: list[Consent]) -> RespondentRead:
    reads = [consent_read(c) for c in consents]
    return RespondentRead(
        id=respondent.id,
        code=respondent.code,
        segment=respondent.segment,
        recruitment_channel=respondent.recruitment_channel,
        eligibility=respondent.eligibility,
        eligibility_note=respondent.eligibility_note,
        consents=reads,
        has_active_consent=any(c.active for c in reads),
        created_at=respondent.created_at,
    )


async def _consents_of(session: AsyncSession, respondent_ids: list[uuid.UUID]) -> dict:
    by_respondent: dict = {}
    if respondent_ids:
        rows = await session.execute(
            select(Consent).where(Consent.respondent_id.in_(respondent_ids)).order_by(Consent.captured_at, Consent.id)
        )
        for consent in rows.scalars():
            by_respondent.setdefault(consent.respondent_id, []).append(consent)
    return by_respondent


async def _load_respondent(session: AsyncSession, venture: Venture, respondent_id: uuid.UUID) -> Respondent:
    respondent = await session.get(Respondent, respondent_id)
    if respondent is None or respondent.venture_id != venture.id:
        raise HTTPException(status_code=404, detail="Respondent not found")
    return respondent


async def _read(session: AsyncSession, respondent: Respondent) -> RespondentRead:
    return respondent_read(respondent, (await _consents_of(session, [respondent.id])).get(respondent.id, []))


@router.get("/{venture_id}/respondents", response_model=list[RespondentRead])
async def list_respondents(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> list[RespondentRead]:
    venture = await _load_venture(session, auth, venture_id)
    respondents = list(
        (
            await session.execute(
                select(Respondent).where(Respondent.venture_id == venture.id).order_by(Respondent.number)
            )
        ).scalars()
    )
    consents = await _consents_of(session, [r.id for r in respondents])
    return [respondent_read(r, consents.get(r.id, [])) for r in respondents]


@router.post("/{venture_id}/respondents", response_model=RespondentRead, status_code=201)
async def create_respondent(
    venture_id: uuid.UUID,
    payload: RespondentCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> RespondentRead:
    venture = await _load_venture(session, auth, venture_id)
    number = (
        await session.execute(
            select(func.coalesce(func.max(Respondent.number), 0)).where(Respondent.venture_id == venture.id)
        )
    ).scalar_one() + 1
    respondent = Respondent(
        organization_id=auth.organization_id,
        venture_id=venture.id,
        number=number,
        code=f"R-{number:03d}",
        created_by=auth.user_id,
        **payload.model_dump(),
    )
    session.add(respondent)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="respondent_created_concurrently") from exc
    session.add(_audit(auth, "respondent.create", "respondent", respondent.id, code=respondent.code))
    await commit_scoped(session, auth)
    await session.refresh(respondent)
    return await _read(session, respondent)


@router.patch("/{venture_id}/respondents/{respondent_id}", response_model=RespondentRead)
async def update_respondent(
    venture_id: uuid.UUID,
    respondent_id: uuid.UUID,
    payload: RespondentUpdate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> RespondentRead:
    venture = await _load_venture(session, auth, venture_id)
    respondent = await _load_respondent(session, venture, respondent_id)
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    became_ineligible = changes.get("eligibility") == "ineligible" and respondent.eligibility != "ineligible"
    for field, value in changes.items():
        setattr(respondent, field, value)
    rejected = []
    if became_ineligible:
        rejected, _ = await rules.mark_ineligible(session, respondent)
    session.add(
        _audit(
            auth, "respondent.update", "respondent", respondent.id,
            fields=sorted(changes), rejected_evidence=[str(r.id) for r in rejected],
        )
    )
    await commit_scoped(session, auth)
    await session.refresh(respondent)
    return await _read(session, respondent)


@router.post("/{venture_id}/respondents/{respondent_id}/consents", response_model=ConsentRead, status_code=201)
async def record_consent(
    venture_id: uuid.UUID,
    respondent_id: uuid.UUID,
    payload: ConsentCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> ConsentRead:
    venture = await _load_venture(session, auth, venture_id)
    respondent = await _load_respondent(session, venture, respondent_id)
    consent = Consent(
        organization_id=auth.organization_id,
        venture_id=venture.id,
        respondent_id=respondent.id,
        recorded_by=auth.user_id,
        **payload.model_dump(),
    )
    session.add(consent)
    await session.flush()
    session.add(_audit(auth, "consent.record", "consent", consent.id, respondent=respondent.code))
    await commit_scoped(session, auth)
    await session.refresh(consent)
    return consent_read(consent)


@router.post("/{venture_id}/respondents/{respondent_id}/consents/{consent_id}/withdraw", response_model=ConsentRead)
async def withdraw_consent(
    venture_id: uuid.UUID,
    respondent_id: uuid.UUID,
    consent_id: uuid.UUID,
    payload: WithdrawRequest,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> ConsentRead:
    venture = await _load_venture(session, auth, venture_id)
    respondent = await _load_respondent(session, venture, respondent_id)
    consent = await session.get(Consent, consent_id)
    if consent is None or consent.respondent_id != respondent.id:
        raise HTTPException(status_code=404, detail="Consent not found")
    if consent.withdrawn_at is not None:
        raise HTTPException(status_code=409, detail="consent_already_withdrawn")
    withdrawn, staled = await rules.withdraw_consent(session, consent, payload.note)
    session.add(
        _audit(
            auth, "consent.withdraw", "consent", consent.id,
            respondent=respondent.code,
            withdrawn_evidence=[str(r.id) for r in withdrawn],
            staled_hypotheses=[h.stable_key for h in staled],
        )
    )
    await commit_scoped(session, auth)
    await session.refresh(consent)
    return consent_read(consent)
