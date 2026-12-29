"""Versioned DFV rubric API (EEAIM v2.0 SRS E07). Scoring in
app/evidence/dfv_rubric.py. Assessments are append-only: re-rating adds a
row, so the AI's original and every human revision stay on record.
"""

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.evidence import dfv_rubric
from app.models import DfvAssessment, EvidenceRecord
from app.routers.evidence import _audit, commit_scoped
from app.routers.ventures import _load_venture
from app.routers.wizard import _responses_by_slug

router = APIRouter(prefix="/api/ventures", tags=["dfv"])


class AssessmentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion: str = Field(min_length=1, max_length=40)
    rating: Literal["strong", "moderate", "weak", "unknown"]
    rationale: str = Field(default="", max_length=4000)
    evidence_ids: list[uuid.UUID] = Field(default_factory=list, max_length=20)
    reason: str = Field(min_length=1, max_length=1000)


@router.get("/{venture_id}/dfv-rubric")
async def get_rubric(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    venture = await _load_venture(session, auth, venture_id)
    return await dfv_rubric.evaluate_venture(session, venture)


@router.post("/{venture_id}/dfv-rubric/assessments", status_code=201)
async def rate_criterion(
    venture_id: uuid.UUID,
    payload: AssessmentCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """A human (re-)rating with a reason and the evidence it rests on."""
    venture = await _load_venture(session, auth, venture_id)
    rubric = await dfv_rubric.current_rubric(session)
    dimension = dict((c, d) for d, c in dfv_rubric.criteria_of(rubric.definition)).get(payload.criterion)
    if dimension is None:
        raise HTTPException(status_code=422, detail="unknown_criterion")
    if payload.evidence_ids:
        known = set(
            (
                await session.execute(
                    select(EvidenceRecord.id).where(
                        EvidenceRecord.venture_id == venture.id, EvidenceRecord.id.in_(payload.evidence_ids)
                    )
                )
            ).scalars()
        )
        if known != set(payload.evidence_ids):
            raise HTTPException(status_code=404, detail="Evidence not found")
    session.add(
        DfvAssessment(
            organization_id=auth.organization_id, venture_id=venture.id, rubric_version_id=rubric.id,
            dimension=dimension, criterion=payload.criterion, rating=payload.rating, rationale=payload.rationale,
            evidence_ids=list(dict.fromkeys(payload.evidence_ids)), assessor_kind="human",
            assessor_user_id=auth.user_id, reason=payload.reason,
        )
    )
    session.add(_audit(auth, "dfv.rate", "venture", venture.id, criterion=payload.criterion, rating=payload.rating))
    await commit_scoped(session, auth)
    return await dfv_rubric.evaluate_venture(session, venture)


@router.post("/{venture_id}/dfv-rubric/import-ai", status_code=201)
async def import_ai_ratings(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Copies the Stage 9 AI ratings in as AI assessments with no evidence:
    they show as unsupported until a founder backs them with real evidence."""
    venture = await _load_venture(session, auth, venture_id)
    rubric = await dfv_rubric.current_rubric(session)
    response = (await _responses_by_slug(session, venture.id)).get("dfv_assessment")
    analysis = response.ai_analysis if response is not None and isinstance(response.ai_analysis, dict) else {}
    dimensions = analysis.get("dimensions") or {}
    if not dimensions:
        raise HTTPException(status_code=409, detail="no_ai_assessment")
    imported = 0
    for dimension, criterion in dfv_rubric.criteria_of(rubric.definition):
        item = next((c for c in dimensions.get(dimension) or [] if c.get("criterion") == criterion), None)
        if item is None or item.get("rating") not in ("strong", "moderate", "weak"):
            continue
        session.add(
            DfvAssessment(
                organization_id=auth.organization_id, venture_id=venture.id, rubric_version_id=rubric.id,
                dimension=dimension, criterion=criterion, rating=item["rating"],
                rationale=str(item.get("reason") or "")[:4000], evidence_ids=[], assessor_kind="ai",
            )
        )
        imported += 1
    session.add(_audit(auth, "dfv.import_ai", "venture", venture.id, imported=imported))
    await commit_scoped(session, auth)
    return await dfv_rubric.evaluate_venture(session, venture)
