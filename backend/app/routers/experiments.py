"""Experiment registry API (EEAIM v2.0 SRS E08). Rules in
app/evidence/experiments.py. Runs in the caller's organization scope (RLS,
via _load_venture); every change is audited.
"""

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.evidence import experiments as rules
from app.evidence import ledger
from app.models import EvidenceRecord, Experiment, ExperimentObservation, ExperimentVersion, Hypothesis, Venture
from app.routers.evidence import _audit, commit_scoped
from app.routers.ventures import _load_venture
from app.routers.wizard import _responses_by_slug

router = APIRouter(prefix="/api/ventures", tags=["experiments"])

MethodType = Literal[
    "interviews", "baseline_log", "competitor_check", "concierge_pilot", "technical_test",
    "pricing_test", "landing_page", "legal_review", "other",
]


class ProtocolFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assumption_tested: str = Field(default="", max_length=4000)
    method_type: MethodType = "other"
    method: str = Field(default="", max_length=4000)
    participants: str = Field(default="", max_length=500)
    sample_size: int | None = Field(default=None, gt=0, le=100000)
    metric: str = Field(default="", max_length=300)
    unit: str = Field(default="", max_length=50)
    comparator: Literal["at_least", "at_most"] = "at_least"
    pass_threshold: float | None = None
    fail_threshold: float | None = None
    critical: bool = False
    duration_weeks: int | None = Field(default=None, ge=1, le=104)
    budget: str = Field(default="", max_length=200)
    stop_rule: str = Field(default="", max_length=500)


class ExperimentCreate(ProtocolFields):
    title: str = Field(min_length=1, max_length=300)
    hypothesis_id: uuid.UUID | None = None


class ExperimentAmend(ProtocolFields):
    amendment_reason: str = Field(min_length=1, max_length=500)


class ImportPlanRequest(BaseModel):
    # IDs of Stage 12 AI experiments, or None for all of them.
    experiment_ids: list[str] | None = Field(default=None, max_length=50)


class TransitionRequest(BaseModel):
    to: Literal["registered", "running", "completed", "cancelled"]


class ObservationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_id: uuid.UUID
    value: float
    sample_n: int = Field(ge=0, le=1_000_000)
    notes: str = Field(default="", max_length=2000)


def _version_read(v: ExperimentVersion) -> dict:
    return {
        "id": str(v.id),
        "version_no": v.version_no,
        **{f: getattr(v, f) for f in (
            "assumption_tested", "method_type", "method", "participants", "sample_size", "metric", "unit",
            "comparator", "critical", "duration_weeks", "budget", "stop_rule", "amendment_reason",
        )},
        "pass_threshold": float(v.pass_threshold) if v.pass_threshold is not None else None,
        "fail_threshold": float(v.fail_threshold) if v.fail_threshold is not None else None,
        "created_at": v.created_at.isoformat(),
    }


async def _read(session: AsyncSession, experiment: Experiment) -> dict:
    versions = list(
        (
            await session.execute(
                select(ExperimentVersion)
                .where(ExperimentVersion.experiment_id == experiment.id)
                .order_by(ExperimentVersion.version_no)
            )
        ).scalars()
    )
    current = next(v for v in versions if v.version_no == experiment.current_version_no)
    observations = [
        (o, e)
        for o, e in (
            await session.execute(
                select(ExperimentObservation, EvidenceRecord)
                .join(EvidenceRecord, EvidenceRecord.id == ExperimentObservation.evidence_id)
                .where(ExperimentObservation.experiment_version_id.in_([v.id for v in versions]))
                .order_by(ExperimentObservation.created_at, ExperimentObservation.id)
            )
        ).all()
    ]
    result = rules.outcome(current, observations)
    number_by_version = {v.id: v.version_no for v in versions}
    allowed = [
        t for t in sorted(rules.TRANSITIONS.get(experiment.state, set()))
        if not rules.transition_problems(experiment, t, current, result)
    ]
    return {
        "id": str(experiment.id),
        "key": experiment.key,
        "title": experiment.title,
        "hypothesis_id": str(experiment.hypothesis_id) if experiment.hypothesis_id else None,
        "state": experiment.state,
        "source": experiment.source,
        "source_ref": experiment.source_ref,
        "registered_at": experiment.registered_at.isoformat() if experiment.registered_at else None,
        "current": _version_read(current),
        "versions": [_version_read(v) for v in versions],
        "registration_gaps": rules.registration_gaps(current),
        "allowed_transitions": allowed,
        "outcome": result["outcome"],
        "outcome_reason": result["reason"],
        "rule_version": rules.OUTCOME_RULE_VERSION,
        "observations": [
            {"id": str(o.id), "version_no": number_by_version[o.experiment_version_id], "value": float(o.value),
             "sample_n": o.sample_n, "notes": o.notes, "evidence_id": str(e.id), "evidence_origin": e.origin,
             "counts": ledger.qualifies(e) and o.experiment_version_id == current.id,
             "created_at": o.created_at.isoformat()}
            for o, e in observations
        ],
    }


async def _load(session: AsyncSession, venture: Venture, experiment_id: uuid.UUID) -> Experiment:
    experiment = await session.get(Experiment, experiment_id)
    if experiment is None or experiment.venture_id != venture.id:
        raise HTTPException(status_code=404, detail="Experiment not found")
    return experiment


async def _create(
    session: AsyncSession, auth: AuthContext, venture: Venture, title: str, protocol: dict,
    hypothesis_id: uuid.UUID | None, source: str, source_ref: str | None,
) -> Experiment:
    if hypothesis_id is not None:
        hypothesis = await session.get(Hypothesis, hypothesis_id)
        if hypothesis is None or hypothesis.venture_id != venture.id:
            raise HTTPException(status_code=404, detail="Hypothesis not found")
    number = (
        await session.execute(
            select(func.coalesce(func.max(Experiment.number), 0)).where(Experiment.venture_id == venture.id)
        )
    ).scalar_one() + 1
    experiment = Experiment(
        organization_id=auth.organization_id, venture_id=venture.id, number=number, key=f"E-{number:03d}",
        hypothesis_id=hypothesis_id, title=title[:300], state="draft", current_version_no=1,
        source=source, source_ref=source_ref, created_by=auth.user_id,
    )
    session.add(experiment)
    await session.flush()
    session.add(
        ExperimentVersion(
            organization_id=auth.organization_id, venture_id=venture.id, experiment_id=experiment.id,
            version_no=1, created_by=auth.user_id,
            **{k: (rules.decimal_or_none(v) if k in ("pass_threshold", "fail_threshold") else v)
               for k, v in protocol.items()},
        )
    )
    session.add(_audit(auth, "experiment.create", "experiment", experiment.id, key=experiment.key, source=source))
    return experiment


@router.get("/{venture_id}/experiments")
async def list_experiments(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    venture = await _load_venture(session, auth, venture_id)
    experiments = list(
        (
            await session.execute(
                select(Experiment).where(Experiment.venture_id == venture.id).order_by(Experiment.number)
            )
        ).scalars()
    )
    registry = await rules.load_registry(session, venture)
    return {
        "rule_version": rules.OUTCOME_RULE_VERSION,
        "summary": rules.summarize_registry(registry),
        "experiments": [await _read(session, e) for e in experiments],
    }


@router.post("/{venture_id}/experiments", status_code=201)
async def create_experiment(
    venture_id: uuid.UUID,
    payload: ExperimentCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    venture = await _load_venture(session, auth, venture_id)
    try:
        experiment = await _create(
            session, auth, venture, payload.title,
            payload.model_dump(exclude={"title", "hypothesis_id"}), payload.hypothesis_id, "founder", None,
        )
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="experiment_created_concurrently") from exc
    await commit_scoped(session, auth)
    return await _read(session, experiment)


@router.post("/{venture_id}/experiments/import-plan", status_code=201)
async def import_plan(
    venture_id: uuid.UUID,
    payload: ImportPlanRequest,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Copies Stage 12 AI experiments into the registry as drafts: protocol
    only. Results typed into Stage 12 are never imported as outcomes."""
    venture = await _load_venture(session, auth, venture_id)
    response = (await _responses_by_slug(session, venture.id)).get("validation_plan")
    plan = response.ai_analysis if response is not None and isinstance(response.ai_analysis, dict) else {}
    planned = [e for e in plan.get("experiments") or [] if isinstance(e, dict) and e.get("id")]
    if payload.experiment_ids is not None:
        wanted = set(payload.experiment_ids)
        planned = [e for e in planned if e["id"] in wanted]
    already = set(
        (
            await session.execute(
                select(Experiment.source_ref).where(Experiment.venture_id == venture.id, Experiment.source == "ai_plan")
            )
        ).scalars()
    )
    created = []
    for item in planned:
        if item["id"] in already:
            continue
        protocol = {f: item.get(f) for f in rules.PLAN_FIELDS}
        protocol["method_type"] = protocol["method_type"] or "other"
        protocol["comparator"] = protocol["comparator"] or "at_least"
        protocol["critical"] = bool(protocol["critical"])
        protocol["sample_size"] = protocol["sample_size"] if (protocol["sample_size"] or 0) > 0 else None
        for text_field in ("assumption_tested", "method", "participants", "metric", "unit"):
            protocol[text_field] = str(protocol[text_field] or "")
        protocol["budget"] = str(item.get("cost_estimate") or "")[:200]
        created.append(
            await _create(session, auth, venture, str(item.get("title") or item["id"]), protocol, None,
                          "ai_plan", str(item["id"])[:64])
        )
    await commit_scoped(session, auth)
    return {"created": [await _read(session, e) for e in created]}


@router.post("/{venture_id}/experiments/{experiment_id}/versions", status_code=201)
async def amend_experiment(
    venture_id: uuid.UUID,
    experiment_id: uuid.UUID,
    payload: ExperimentAmend,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """A changed protocol is a new version; the original stays (E08-01)."""
    venture = await _load_venture(session, auth, venture_id)
    experiment = await _load(session, venture, experiment_id)
    if experiment.state not in rules.OPEN_STATES:
        raise HTTPException(status_code=409, detail="experiment_closed")
    new_no = experiment.current_version_no + 1
    fields = payload.model_dump()
    session.add(
        ExperimentVersion(
            organization_id=auth.organization_id, venture_id=venture.id, experiment_id=experiment.id,
            version_no=new_no, created_by=auth.user_id,
            **{k: (rules.decimal_or_none(v) if k in ("pass_threshold", "fail_threshold") else v) for k, v in fields.items()},
        )
    )
    experiment.current_version_no = new_no
    session.add(_audit(auth, "experiment.amend", "experiment", experiment.id, key=experiment.key, version=new_no,
                       state=experiment.state, reason=payload.amendment_reason))
    await commit_scoped(session, auth)
    await session.refresh(experiment)
    return await _read(session, experiment)


@router.post("/{venture_id}/experiments/{experiment_id}/transition")
async def transition_experiment(
    venture_id: uuid.UUID,
    experiment_id: uuid.UUID,
    payload: TransitionRequest,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    venture = await _load_venture(session, auth, venture_id)
    experiment = await _load(session, venture, experiment_id)
    current = (await _read(session, experiment))
    version = await session.get(ExperimentVersion, uuid.UUID(current["current"]["id"]))
    result = {"outcome": current["outcome"]}
    problems = rules.transition_problems(experiment, payload.to, version, result)
    if problems:
        raise HTTPException(status_code=409, detail={"detail": "transition_refused", "problems": problems})
    previous = experiment.state
    experiment.state = payload.to
    if payload.to == "registered":
        experiment.registered_at = datetime.now(UTC)
    session.add(_audit(auth, "experiment.transition", "experiment", experiment.id, key=experiment.key,
                       frm=previous, to=payload.to, outcome=current["outcome"]))
    await commit_scoped(session, auth)
    await session.refresh(experiment)
    return await _read(session, experiment)


@router.post("/{venture_id}/experiments/{experiment_id}/observations", status_code=201)
async def record_observation(
    venture_id: uuid.UUID,
    experiment_id: uuid.UUID,
    payload: ObservationCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Observations attach to the current version and cite an evidence
    record. Only reviewed, real-origin evidence makes one count."""
    venture = await _load_venture(session, auth, venture_id)
    experiment = await _load(session, venture, experiment_id)
    if experiment.state not in ("registered", "running"):
        raise HTTPException(status_code=409, detail="experiment_not_registered")
    record = await session.get(EvidenceRecord, payload.evidence_id)
    if record is None or record.venture_id != venture.id:
        raise HTTPException(status_code=404, detail="Evidence not found")
    version = (
        await session.execute(
            select(ExperimentVersion).where(
                ExperimentVersion.experiment_id == experiment.id,
                ExperimentVersion.version_no == experiment.current_version_no,
            )
        )
    ).scalar_one()
    observation = ExperimentObservation(
        organization_id=auth.organization_id, venture_id=venture.id, experiment_version_id=version.id,
        evidence_id=record.id, value=rules.decimal_or_none(payload.value), sample_n=payload.sample_n,
        notes=payload.notes, recorded_by=auth.user_id,
    )
    session.add(observation)
    await session.flush()
    session.add(_audit(auth, "experiment.observe", "experiment", experiment.id, key=experiment.key,
                       evidence_origin=record.origin, counts=ledger.qualifies(record)))
    await commit_scoped(session, auth)
    await session.refresh(experiment)
    return await _read(session, experiment)
