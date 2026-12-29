"""Hypothesis registry API (EEAIM v2.0 SRS E02).

Hypotheses are versioned, falsifiable claims. State changes are checked by
app/evidence/ledger.py -- e.g. "supported" needs reviewed, real supporting
evidence; synthetic or AI evidence never suffices. Runs in the caller's
organization scope (RLS, via _load_venture).
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.evidence import ledger
from app.models import EvidenceLink, EvidenceRecord, Hypothesis, HypothesisVersion, Venture
from app.routers.evidence import EvidenceRead, _audit, commit_scoped, evidence_read
from app.routers.ventures import _load_venture

router = APIRouter(prefix="/api/ventures", tags=["hypotheses"])

HypothesisState = Literal["draft", "ready_to_test", "testing", "supported", "contradicted", "inconclusive", "stale"]


class VersionFields(BaseModel):
    claim: str = Field(min_length=1, max_length=2000)
    segment: str = Field(default="", max_length=300)
    metric: str = Field(default="", max_length=300)
    threshold: str = Field(default="", max_length=300)
    falsification_condition: str = Field(default="", max_length=500)
    rationale: str = Field(default="", max_length=4000)
    materiality: Literal["low", "medium", "high"] = "medium"
    impact: int = Field(default=3, ge=1, le=5)
    uncertainty: int = Field(default=3, ge=1, le=5)


class HypothesisCreate(VersionFields):
    stage_slug: str | None = Field(default=None, max_length=40)


class VersionCreate(VersionFields):
    revision_reason: str = Field(min_length=1, max_length=500)


class TransitionRequest(BaseModel):
    to: HypothesisState


class VersionRead(BaseModel):
    id: uuid.UUID
    version_no: int
    claim: str
    segment: str
    metric: str
    threshold: str
    falsification_condition: str
    rationale: str
    materiality: str
    impact: int
    uncertainty: int
    risk_score: int
    revision_reason: str | None
    created_at: datetime


class LinkedEvidence(BaseModel):
    link_id: uuid.UUID
    version_no: int
    polarity: str
    rationale: str
    evidence: EvidenceRead


class HypothesisRead(BaseModel):
    id: uuid.UUID
    key: str
    stage_slug: str | None
    state: str
    current: VersionRead
    registration_gaps: list[str]
    allowed_transitions: list[str]
    qualifying_supports: int
    qualifying_contradicts: int
    # Every link on the current version -- contradicting ones included.
    evidence: list[LinkedEvidence]
    created_at: datetime
    updated_at: datetime


class HypothesisDetail(HypothesisRead):
    versions: list[VersionRead]
    # Links to earlier versions, kept for the record.
    history: list[LinkedEvidence]


class TransitionRefused(BaseModel):
    detail: str
    problems: list[str]


class Backlog(BaseModel):
    basis: str
    items: list[HypothesisRead]


def _version_read(version: HypothesisVersion) -> VersionRead:
    return VersionRead(
        id=version.id,
        version_no=version.version_no,
        claim=version.claim,
        segment=version.segment,
        metric=version.metric,
        threshold=version.threshold,
        falsification_condition=version.falsification_condition,
        rationale=version.rationale,
        materiality=version.materiality,
        impact=version.impact,
        uncertainty=version.uncertainty,
        risk_score=ledger.risk_score(version),
        revision_reason=version.revision_reason,
        created_at=version.created_at,
    )


def _linked(link: EvidenceLink, record: EvidenceRecord, version_no: int) -> LinkedEvidence:
    return LinkedEvidence(
        link_id=link.id,
        version_no=version_no,
        polarity=link.polarity,
        rationale=link.rationale,
        evidence=evidence_read(record),
    )


def _read(
    hypothesis: Hypothesis, version: HypothesisVersion, links: list[tuple[EvidenceLink, EvidenceRecord]]
) -> HypothesisRead:
    allowed = [
        target
        for target in sorted(ledger.TRANSITIONS.get(hypothesis.state, set()))
        if not ledger.transition_problems(hypothesis.state, target, version, links)
    ]
    return HypothesisRead(
        id=hypothesis.id,
        key=hypothesis.stable_key,
        stage_slug=hypothesis.stage_slug,
        state=hypothesis.state,
        current=_version_read(version),
        registration_gaps=ledger.registration_gaps(version),
        allowed_transitions=allowed,
        qualifying_supports=sum(1 for l, e in links if l.polarity == "supports" and ledger.qualifies(e)),
        qualifying_contradicts=sum(1 for l, e in links if l.polarity == "contradicts" and ledger.qualifies(e)),
        evidence=[_linked(l, e, version.version_no) for l, e in links],
        created_at=hypothesis.created_at,
        updated_at=hypothesis.updated_at,
    )


async def _current_pairs(session: AsyncSession, venture: Venture) -> list[tuple[Hypothesis, HypothesisVersion]]:
    rows = await session.execute(
        select(Hypothesis, HypothesisVersion)
        .join(HypothesisVersion, HypothesisVersion.hypothesis_id == Hypothesis.id)
        .where(Hypothesis.venture_id == venture.id, HypothesisVersion.version_no == Hypothesis.current_version_no)
        .order_by(Hypothesis.number)
    )
    return [(h, v) for h, v in rows.all()]


async def _reads(session: AsyncSession, pairs: list[tuple[Hypothesis, HypothesisVersion]]) -> list[HypothesisRead]:
    links = await ledger.links_for_versions(session, [v.id for _, v in pairs])
    by_version: dict = {}
    for link, record in links:
        by_version.setdefault(link.hypothesis_version_id, []).append((link, record))
    return [_read(h, v, by_version.get(v.id, [])) for h, v in pairs]


async def list_current(session: AsyncSession, venture: Venture) -> list[HypothesisRead]:
    return await _reads(session, await _current_pairs(session, venture))


async def ranked_backlog(session: AsyncSession, venture: Venture) -> list[HypothesisRead]:
    return await _reads(session, ledger.rank_backlog(await _current_pairs(session, venture)))


async def _load_hypothesis(session: AsyncSession, venture: Venture, hypothesis_id: uuid.UUID) -> Hypothesis:
    hypothesis = await session.get(Hypothesis, hypothesis_id)
    if hypothesis is None or hypothesis.venture_id != venture.id:
        raise HTTPException(status_code=404, detail="Hypothesis not found")
    return hypothesis


async def _detail(session: AsyncSession, hypothesis: Hypothesis) -> HypothesisDetail:
    versions = list(
        (
            await session.execute(
                select(HypothesisVersion)
                .where(HypothesisVersion.hypothesis_id == hypothesis.id)
                .order_by(HypothesisVersion.version_no)
            )
        ).scalars()
    )
    number_by_id = {v.id: v.version_no for v in versions}
    links = await ledger.links_for_versions(session, list(number_by_id))
    current = next(v for v in versions if v.version_no == hypothesis.current_version_no)
    current_links = [(l, e) for l, e in links if l.hypothesis_version_id == current.id]
    base = _read(hypothesis, current, current_links)
    return HypothesisDetail(
        **base.model_dump(),
        versions=[_version_read(v) for v in versions],
        history=[
            _linked(l, e, number_by_id[l.hypothesis_version_id])
            for l, e in links
            if l.hypothesis_version_id != current.id
        ],
    )


@router.get("/{venture_id}/hypotheses", response_model=list[HypothesisRead])
async def list_hypotheses(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> list[HypothesisRead]:
    venture = await _load_venture(session, auth, venture_id)
    return await list_current(session, venture)


@router.get("/{venture_id}/hypotheses/backlog", response_model=Backlog)
async def hypothesis_backlog(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> Backlog:
    venture = await _load_venture(session, auth, venture_id)
    return Backlog(basis=ledger.BACKLOG_BASIS, items=await ranked_backlog(session, venture))


@router.get("/{venture_id}/hypotheses/{hypothesis_id}", response_model=HypothesisDetail)
async def get_hypothesis(
    venture_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> HypothesisDetail:
    venture = await _load_venture(session, auth, venture_id)
    return await _detail(session, await _load_hypothesis(session, venture, hypothesis_id))


@router.post("/{venture_id}/hypotheses", response_model=HypothesisDetail, status_code=201)
async def create_hypothesis(
    venture_id: uuid.UUID,
    payload: HypothesisCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> HypothesisDetail:
    venture = await _load_venture(session, auth, venture_id)
    number = (
        await session.execute(
            select(func.coalesce(func.max(Hypothesis.number), 0)).where(Hypothesis.venture_id == venture.id)
        )
    ).scalar_one() + 1
    hypothesis = Hypothesis(
        organization_id=auth.organization_id,
        venture_id=venture.id,
        number=number,
        stable_key=f"H-{number:03d}",
        stage_slug=payload.stage_slug,
        state="draft",
        current_version_no=1,
        created_by=auth.user_id,
    )
    session.add(hypothesis)
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="hypothesis_created_concurrently") from exc
    session.add(
        HypothesisVersion(
            organization_id=auth.organization_id,
            venture_id=venture.id,
            hypothesis_id=hypothesis.id,
            version_no=1,
            created_by=auth.user_id,
            **payload.model_dump(exclude={"stage_slug"}),
        )
    )
    session.add(_audit(auth, "hypothesis.create", "hypothesis", hypothesis.id, key=hypothesis.stable_key))
    await commit_scoped(session, auth)
    await session.refresh(hypothesis)
    return await _detail(session, hypothesis)


@router.post("/{venture_id}/hypotheses/{hypothesis_id}/versions", response_model=HypothesisDetail, status_code=201)
async def revise_hypothesis(
    venture_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    payload: VersionCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> HypothesisDetail:
    """A revision is a new version; earlier versions and their evidence links
    are kept. The revised claim starts again from draft."""
    venture = await _load_venture(session, auth, venture_id)
    hypothesis = await _load_hypothesis(session, venture, hypothesis_id)
    new_no = hypothesis.current_version_no + 1
    session.add(
        HypothesisVersion(
            organization_id=auth.organization_id,
            venture_id=venture.id,
            hypothesis_id=hypothesis.id,
            version_no=new_no,
            created_by=auth.user_id,
            **payload.model_dump(),
        )
    )
    previous_state = hypothesis.state
    hypothesis.current_version_no = new_no
    hypothesis.state = "draft"
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="hypothesis_revised_concurrently") from exc
    session.add(
        _audit(
            auth, "hypothesis.revise", "hypothesis", hypothesis.id,
            key=hypothesis.stable_key, version=new_no, previous_state=previous_state,
        )
    )
    await commit_scoped(session, auth)
    await session.refresh(hypothesis)
    return await _detail(session, hypothesis)


@router.post(
    "/{venture_id}/hypotheses/{hypothesis_id}/transition",
    response_model=HypothesisDetail,
    responses={409: {"model": TransitionRefused}},
)
async def transition_hypothesis(
    venture_id: uuid.UUID,
    hypothesis_id: uuid.UUID,
    payload: TransitionRequest,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> HypothesisDetail:
    venture = await _load_venture(session, auth, venture_id)
    hypothesis = await _load_hypothesis(session, venture, hypothesis_id)
    version = await ledger.current_version(session, hypothesis)
    links = await ledger.links_for_versions(session, [version.id])
    problems = ledger.transition_problems(hypothesis.state, payload.to, version, links)
    if problems:
        raise HTTPException(status_code=409, detail={"detail": "transition_refused", "problems": problems})
    previous = hypothesis.state
    hypothesis.state = payload.to
    session.add(
        _audit(
            auth, "hypothesis.transition", "hypothesis", hypothesis.id,
            key=hypothesis.stable_key, version=version.version_no, frm=previous, to=payload.to,
        )
    )
    await commit_scoped(session, auth)
    await session.refresh(hypothesis)
    return await _detail(session, hypothesis)
