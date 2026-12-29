"""Risk register (EEAIM v2.0 SRS E10-01) and evidence gates (E04-01).

Risks change only through these authenticated endpoints -- no AI path can
create or clear one. Gates are computed on request by app/evidence/gates.py.
Runs in the caller's organization scope (RLS, via _load_venture).
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.evidence import gates
from app.models import Risk
from app.routers.evidence import _audit, commit_scoped
from app.routers.ventures import _load_venture
from app.routers.wizard import _responses_by_slug

router = APIRouter(prefix="/api/ventures", tags=["risks"])

Lens = Literal["purpose", "people", "profit", "planet", "partnerships"]
Category = Literal["privacy", "safety", "discrimination", "financial", "partner", "other"]
Severity = Literal["low", "medium", "high", "critical"]
Status = Literal["open", "mitigated", "accepted", "closed"]


class RiskFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=4000)
    stakeholder: str = Field(default="", max_length=200)
    lens: Lens
    category: Category
    severity: Severity
    residual_severity: Severity
    mitigation: str = Field(default="", max_length=4000)
    owner: str = Field(default="", max_length=100)
    status: Status = "open"

    @model_validator(mode="after")
    def mitigation_for_closed(self) -> "RiskFields":
        if self.status in ("mitigated", "closed") and not self.mitigation.strip():
            raise ValueError("mitigation_required")
        return self


class RiskUpdate(RiskFields):
    expected_row_version: int


class RiskRead(BaseModel):
    id: uuid.UUID
    title: str
    description: str
    stakeholder: str
    lens: str
    category: str
    severity: str
    residual_severity: str
    mitigation: str
    owner: str
    status: str
    blocking: bool
    row_version: int
    created_at: datetime
    updated_at: datetime


def risk_read(risk: Risk) -> RiskRead:
    return RiskRead(
        id=risk.id,
        title=risk.title,
        description=risk.description,
        stakeholder=risk.stakeholder,
        lens=risk.lens,
        category=risk.category,
        severity=risk.severity,
        residual_severity=risk.residual_severity,
        mitigation=risk.mitigation,
        owner=risk.owner,
        status=risk.status,
        blocking=bool(gates.blocking_risks([risk])),
        row_version=risk.row_version,
        created_at=risk.created_at,
        updated_at=risk.updated_at,
    )


@router.get("/{venture_id}/risks", response_model=list[RiskRead])
async def list_risks(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> list[RiskRead]:
    venture = await _load_venture(session, auth, venture_id)
    risks = (
        await session.execute(select(Risk).where(Risk.venture_id == venture.id).order_by(Risk.created_at, Risk.id))
    ).scalars()
    return [risk_read(r) for r in risks]


@router.post("/{venture_id}/risks", response_model=RiskRead, status_code=201)
async def create_risk(
    venture_id: uuid.UUID,
    payload: RiskFields,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> RiskRead:
    venture = await _load_venture(session, auth, venture_id)
    risk = Risk(
        organization_id=auth.organization_id,
        venture_id=venture.id,
        created_by=auth.user_id,
        updated_by=auth.user_id,
        **payload.model_dump(),
    )
    session.add(risk)
    await session.flush()
    session.add(_audit(auth, "risk.create", "risk", risk.id, residual_severity=risk.residual_severity, status=risk.status))
    await commit_scoped(session, auth)
    await session.refresh(risk)
    return risk_read(risk)


@router.patch("/{venture_id}/risks/{risk_id}", response_model=RiskRead)
async def update_risk(
    venture_id: uuid.UUID,
    risk_id: uuid.UUID,
    payload: RiskUpdate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> RiskRead:
    venture = await _load_venture(session, auth, venture_id)
    risk = await session.get(Risk, risk_id)
    if risk is None or risk.venture_id != venture.id:
        raise HTTPException(status_code=404, detail="Risk not found")
    if payload.expected_row_version != risk.row_version:
        raise HTTPException(status_code=409, detail="risk_changed_elsewhere")
    before = {"residual_severity": risk.residual_severity, "status": risk.status}
    for field, value in payload.model_dump(exclude={"expected_row_version"}).items():
        setattr(risk, field, value)
    risk.updated_by = auth.user_id
    risk.row_version += 1
    session.add(
        _audit(
            auth, "risk.update", "risk", risk.id,
            before=before, after={"residual_severity": risk.residual_severity, "status": risk.status},
        )
    )
    await commit_scoped(session, auth)
    await session.refresh(risk)
    return risk_read(risk)


@router.get("/{venture_id}/gates")
async def get_gates(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    venture = await _load_venture(session, auth, venture_id)
    context = await gates.load_context(session, venture, await _responses_by_slug(session, venture.id))
    return gates.evaluate_gates(context)
