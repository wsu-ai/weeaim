"""Evidence ledger API (EEAIM v2.0 SRS E01).

Every request runs in the caller's organization scope (RLS, via
_load_venture); organization_id is always taken from the session, never
from the client. Origin is fixed at creation -- see app/evidence/ledger.py.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.evidence import ledger
from app.evidence import respondents as respondent_rules
from app.models import AuditLog, Consent, EvidenceLink, EvidenceRecord, Hypothesis, Respondent, Venture
from app.routers.personas import _venture_and_persona
from app.routers.ventures import _load_venture
from app.tenancy import set_current_organization

router = APIRouter(prefix="/api/ventures", tags=["evidence"])

ClientOrigin = Literal[
    "direct_interview",
    "survey",
    "observed_behavior",
    "transaction",
    "operational_measurement",
    "secondary_source",
    "student_estimate",
]


class EvidenceFields(BaseModel):
    statement: str = Field(min_length=1, max_length=4000)
    source_title: str | None = Field(default=None, max_length=300)
    source_url: str | None = Field(default=None, max_length=2000)
    publisher: str | None = Field(default=None, max_length=200)
    excerpt: str | None = Field(default=None, max_length=4000)
    published_at: date | None = None
    accessed_at: date | None = None
    observed_at: date | None = None
    geography: str | None = Field(default=None, max_length=200)
    method: str | None = Field(default=None, max_length=300)
    sample_size: int | None = Field(default=None, ge=0)
    # The pseudonymous respondent and consent an interview rests on (E03).
    respondent_id: uuid.UUID | None = None
    consent_id: uuid.UUID | None = None


class EvidenceCreate(EvidenceFields):
    origin: ClientOrigin


class EvidenceUpdate(BaseModel):
    statement: str | None = Field(default=None, min_length=1, max_length=4000)
    source_title: str | None = Field(default=None, max_length=300)
    source_url: str | None = Field(default=None, max_length=2000)
    publisher: str | None = Field(default=None, max_length=200)
    excerpt: str | None = Field(default=None, max_length=4000)
    published_at: date | None = None
    accessed_at: date | None = None
    observed_at: date | None = None
    geography: str | None = Field(default=None, max_length=200)
    method: str | None = Field(default=None, max_length=300)
    sample_size: int | None = Field(default=None, ge=0)
    respondent_id: uuid.UUID | None = None
    consent_id: uuid.UUID | None = None
    # Optimistic concurrency: the row_version the client last saw.
    expected_row_version: int | None = None
    # Present only so an attempt to change origin is caught and audited.
    origin: str | None = None


class ReviewRequest(BaseModel):
    state: Literal["reviewed", "rejected"]
    note: str | None = Field(default=None, max_length=1000)


class WithdrawRequest(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


class PersonaEvidenceCreate(BaseModel):
    statement: str = Field(min_length=1, max_length=4000)
    excerpt: str | None = Field(default=None, max_length=4000)


class LinkCreate(BaseModel):
    hypothesis_id: uuid.UUID
    polarity: Literal["supports", "contradicts", "contextualizes"]
    rationale: str = Field(default="", max_length=1000)


class EvidenceRead(BaseModel):
    id: uuid.UUID
    origin: str
    origin_group: str
    review_state: str
    qualifies: bool
    statement: str
    source_title: str | None
    source_url: str | None
    publisher: str | None
    excerpt: str | None
    published_at: date | None
    accessed_at: date | None
    observed_at: date | None
    geography: str | None
    method: str | None
    sample_size: int | None
    persona_id: str | None
    respondent_id: uuid.UUID | None
    consent_id: uuid.UUID | None
    derived_from_id: uuid.UUID | None
    review_note: str | None
    reviewed_at: datetime | None
    row_version: int
    created_at: datetime
    updated_at: datetime


class LinkRead(BaseModel):
    id: uuid.UUID
    evidence_id: uuid.UUID
    hypothesis_version_id: uuid.UUID
    polarity: str
    rationale: str
    created_at: datetime


def evidence_read(record: EvidenceRecord) -> EvidenceRead:
    return EvidenceRead(
        id=record.id,
        origin=record.origin,
        origin_group=ledger.ORIGIN_GROUP[record.origin],
        review_state=record.review_state,
        qualifies=ledger.qualifies(record),
        statement=record.statement,
        source_title=record.source_title,
        source_url=record.source_url,
        publisher=record.publisher,
        excerpt=record.excerpt,
        published_at=record.published_at,
        accessed_at=record.accessed_at,
        observed_at=record.observed_at,
        geography=record.geography,
        method=record.method,
        sample_size=record.sample_size,
        persona_id=record.persona_id,
        respondent_id=record.respondent_id,
        consent_id=record.consent_id,
        derived_from_id=record.derived_from_id,
        review_note=record.review_note,
        reviewed_at=record.reviewed_at,
        row_version=record.row_version,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


async def commit_scoped(session: AsyncSession, auth: AuthContext) -> None:
    """Commits, then re-scopes the next transaction to the caller's
    organization (the RLS setting is transaction-local), so the response
    can be read back."""
    await session.commit()
    await set_current_organization(session, auth.organization_id)


def _audit(auth: AuthContext, action: str, resource_type: str, resource_id: uuid.UUID, **metadata) -> AuditLog:
    return AuditLog(
        organization_id=auth.organization_id,
        actor_user_id=auth.user_id,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        log_metadata=metadata,
    )


async def _load_evidence(session: AsyncSession, venture: Venture, evidence_id: uuid.UUID) -> EvidenceRecord:
    record = await session.get(EvidenceRecord, evidence_id)
    if record is None or record.venture_id != venture.id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    return record


async def _check_respondent(
    session: AsyncSession, venture: Venture, respondent_id: uuid.UUID | None, consent_id: uuid.UUID | None
) -> None:
    """A linked respondent must be this venture's; a linked consent must be
    that respondent's and still active."""
    if consent_id is not None and respondent_id is None:
        raise HTTPException(status_code=422, detail="consent_needs_respondent")
    if respondent_id is not None:
        respondent = await session.get(Respondent, respondent_id)
        if respondent is None or respondent.venture_id != venture.id:
            raise HTTPException(status_code=404, detail="Respondent not found")
    if consent_id is not None:
        consent = await session.get(Consent, consent_id)
        if consent is None or consent.respondent_id != respondent_id:
            raise HTTPException(status_code=404, detail="Consent not found")
        if consent.withdrawn_at is not None:
            raise HTTPException(status_code=409, detail="consent_withdrawn")


async def _save_new(session: AsyncSession, auth: AuthContext, record: EvidenceRecord) -> EvidenceRead:
    session.add(record)
    await session.flush()
    session.add(_audit(auth, "evidence.create", "evidence_record", record.id, origin=record.origin))
    await commit_scoped(session, auth)
    await session.refresh(record)
    return evidence_read(record)


@router.get("/{venture_id}/evidence", response_model=list[EvidenceRead])
async def list_evidence(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> list[EvidenceRead]:
    venture = await _load_venture(session, auth, venture_id)
    records = (
        await session.execute(
            select(EvidenceRecord)
            .where(EvidenceRecord.venture_id == venture.id)
            .order_by(EvidenceRecord.created_at.desc(), EvidenceRecord.id)
        )
    ).scalars()
    return [evidence_read(r) for r in records]


@router.post("/{venture_id}/evidence", response_model=EvidenceRead, status_code=201)
async def create_evidence(
    venture_id: uuid.UUID,
    payload: EvidenceCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> EvidenceRead:
    venture = await _load_venture(session, auth, venture_id)
    await _check_respondent(session, venture, payload.respondent_id, payload.consent_id)
    record = EvidenceRecord(
        organization_id=auth.organization_id,
        venture_id=venture.id,
        created_by=auth.user_id,
        **payload.model_dump(),
    )
    return await _save_new(session, auth, record)


@router.post("/{venture_id}/personas/{persona_id}/evidence", response_model=EvidenceRead, status_code=201)
async def save_persona_evidence(
    venture_id: uuid.UUID,
    persona_id: str,
    payload: PersonaEvidenceCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> EvidenceRead:
    """Keeps an insight from a persona chat as practice evidence. Its origin is
    always synthetic_dialogue: nothing the client sends can change that."""
    venture, persona, _ = await _venture_and_persona(session, auth, venture_id, persona_id)
    record = EvidenceRecord(
        organization_id=auth.organization_id,
        venture_id=venture.id,
        origin="synthetic_dialogue",
        persona_id=persona_id,
        statement=payload.statement,
        excerpt=payload.excerpt,
        method=f"Simulated conversation with AI persona \"{persona.get('name', '')}\""[:300],
        created_by=auth.user_id,
    )
    return await _save_new(session, auth, record)


@router.patch("/{venture_id}/evidence/{evidence_id}", response_model=EvidenceRead)
async def update_evidence(
    venture_id: uuid.UUID,
    evidence_id: uuid.UUID,
    payload: EvidenceUpdate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> EvidenceRead:
    venture = await _load_venture(session, auth, venture_id)
    record = await _load_evidence(session, venture, evidence_id)
    if payload.origin is not None:
        # Origin can never change (SRS E01-01); the attempt itself is audited.
        session.add(
            _audit(
                auth, "evidence.origin_change_rejected", "evidence_record", record.id,
                origin=record.origin, attempted=payload.origin[:40],
            )
        )
        await commit_scoped(session, auth)
        raise HTTPException(status_code=422, detail="evidence_origin_immutable")
    if record.review_state == "withdrawn":
        raise HTTPException(status_code=409, detail="evidence_withdrawn")
    if payload.expected_row_version is not None and payload.expected_row_version != record.row_version:
        raise HTTPException(status_code=409, detail="evidence_changed_elsewhere")

    changes = payload.model_dump(exclude_unset=True, exclude={"expected_row_version", "origin"})
    if not changes:
        return evidence_read(record)
    if "respondent_id" in changes or "consent_id" in changes:
        await _check_respondent(
            session, venture,
            changes.get("respondent_id", record.respondent_id), changes.get("consent_id", record.consent_id),
        )
    for field, value in changes.items():
        setattr(record, field, value)
    record.row_version += 1
    # Changed content needs a fresh review before it can count again.
    became_unqualified = record.review_state == "reviewed"
    if record.review_state in ("reviewed", "rejected"):
        record.review_state, record.reviewed_by, record.reviewed_at = "unreviewed", None, None
    if became_unqualified:
        await ledger.mark_unsupported_stale(session, record)
    session.add(_audit(auth, "evidence.update", "evidence_record", record.id, fields=sorted(changes)))
    await commit_scoped(session, auth)
    await session.refresh(record)
    return evidence_read(record)


@router.post("/{venture_id}/evidence/{evidence_id}/review", response_model=EvidenceRead)
async def review_evidence(
    venture_id: uuid.UUID,
    evidence_id: uuid.UUID,
    payload: ReviewRequest,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> EvidenceRead:
    venture = await _load_venture(session, auth, venture_id)
    record = await _load_evidence(session, venture, evidence_id)
    if record.review_state == "withdrawn":
        raise HTTPException(status_code=409, detail="evidence_withdrawn")
    if payload.state == "reviewed":
        # An interview counts only with an eligible, consented respondent (E03).
        problems = await respondent_rules.review_problems(session, record)
        if problems:
            raise HTTPException(status_code=409, detail={"detail": "review_refused", "problems": problems})
    record.review_state = payload.state
    record.review_note = payload.note
    record.reviewed_by = auth.user_id
    record.reviewed_at = datetime.now(UTC)
    record.row_version += 1
    if payload.state == "rejected":
        await ledger.mark_unsupported_stale(session, record)
    session.add(_audit(auth, f"evidence.{payload.state}", "evidence_record", record.id, origin=record.origin))
    await commit_scoped(session, auth)
    await session.refresh(record)
    return evidence_read(record)


@router.post("/{venture_id}/evidence/{evidence_id}/withdraw", response_model=EvidenceRead)
async def withdraw_evidence(
    venture_id: uuid.UUID,
    evidence_id: uuid.UUID,
    payload: WithdrawRequest,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> EvidenceRead:
    """Withdrawn evidence stays on record (never silently deleted) but no
    longer counts; verdicts that rested on it become stale."""
    venture = await _load_venture(session, auth, venture_id)
    record = await _load_evidence(session, venture, evidence_id)
    if record.review_state != "withdrawn":
        record.review_state = "withdrawn"
        record.review_note = payload.note
        record.row_version += 1
        staled = await ledger.mark_unsupported_stale(session, record)
        session.add(
            _audit(
                auth, "evidence.withdraw", "evidence_record", record.id,
                staled_hypotheses=[h.stable_key for h in staled],
            )
        )
        await commit_scoped(session, auth)
        await session.refresh(record)
    return evidence_read(record)


@router.post("/{venture_id}/evidence/{evidence_id}/links", response_model=LinkRead, status_code=201)
async def link_evidence(
    venture_id: uuid.UUID,
    evidence_id: uuid.UUID,
    payload: LinkCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> LinkRead:
    """Links evidence to the hypothesis's *current* version. Links are
    append-only: a contradicting link can't be removed or hidden."""
    venture = await _load_venture(session, auth, venture_id)
    record = await _load_evidence(session, venture, evidence_id)
    if record.review_state == "withdrawn":
        raise HTTPException(status_code=409, detail="evidence_withdrawn")
    hypothesis = await session.get(Hypothesis, payload.hypothesis_id)
    if hypothesis is None or hypothesis.venture_id != venture.id:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    version = await ledger.current_version(session, hypothesis)
    link = EvidenceLink(
        organization_id=auth.organization_id,
        venture_id=venture.id,
        evidence_id=record.id,
        hypothesis_version_id=version.id,
        polarity=payload.polarity,
        rationale=payload.rationale,
        created_by=auth.user_id,
    )
    session.add(link)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="evidence_already_linked") from exc
    session.add(
        _audit(
            auth, "evidence.link", "evidence_link", link.id,
            hypothesis=hypothesis.stable_key, version=version.version_no, polarity=payload.polarity,
        )
    )
    await commit_scoped(session, auth)
    await session.refresh(link)
    return LinkRead(
        id=link.id,
        evidence_id=link.evidence_id,
        hypothesis_version_id=link.hypothesis_version_id,
        polarity=link.polarity,
        rationale=link.rationale,
        created_at=link.created_at,
    )
