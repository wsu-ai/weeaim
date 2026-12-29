"""Cohorts (courses/terms) inside an organization (EEAIM v2.0 SRS E11-01).

Organization owners/admins (program administrators) create cohorts and assign
existing organization members as faculty or students. A venture's owner (or
an admin) attaches the venture to a cohort the owner studies in. Access to
ventures follows from this -- see app/access.py.
"""

import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import is_org_admin
from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.models import AuditLog, Cohort, CohortMember, OrganizationMember, User
from app.routers.ventures import _load_venture
from app.tenancy import set_current_organization

router = APIRouter(prefix="/api", tags=["cohorts"])


class CohortCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    term: str = Field(default="", max_length=100)


class MemberAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=3, max_length=320)
    role: Literal["faculty", "student"]


class VentureCohort(BaseModel):
    cohort_id: uuid.UUID | None


class MemberRead(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str | None
    role: str


class CohortRead(BaseModel):
    id: uuid.UUID
    name: str
    term: str
    my_role: str | None
    members: list[MemberRead]
    created_at: datetime


def _audit(auth: AuthContext, action: str, resource_id: uuid.UUID, **metadata) -> AuditLog:
    return AuditLog(
        organization_id=auth.organization_id, actor_user_id=auth.user_id, action=action,
        resource_type="cohort", resource_id=resource_id, log_metadata=metadata,
    )


async def _require_admin(session: AsyncSession, auth: AuthContext) -> None:
    await set_current_organization(session, auth.organization_id)
    if not await is_org_admin(session, auth):
        raise HTTPException(status_code=403, detail="admin_only")


async def _cohort_reads(session: AsyncSession, auth: AuthContext, cohorts: list[Cohort], admin: bool) -> list[CohortRead]:
    if not cohorts:
        return []
    rows = (
        await session.execute(
            select(CohortMember, User)
            .join(User, User.id == CohortMember.user_id)
            .where(CohortMember.cohort_id.in_([c.id for c in cohorts]))
            .order_by(CohortMember.role, User.email)
        )
    ).all()
    by_cohort: dict = {}
    for member, user in rows:
        by_cohort.setdefault(member.cohort_id, []).append((member, user))
    reads = []
    for cohort in cohorts:
        members = by_cohort.get(cohort.id, [])
        mine = next((m.role for m, u in members if u.id == auth.user_id), None)
        # Students see their cohort but not its roster; faculty and admins do.
        show_roster = admin or mine == "faculty"
        reads.append(
            CohortRead(
                id=cohort.id, name=cohort.name, term=cohort.term, my_role=mine, created_at=cohort.created_at,
                members=[
                    MemberRead(user_id=u.id, email=u.email, display_name=u.display_name, role=m.role)
                    for m, u in members
                ] if show_roster else [],
            )
        )
    return reads


async def _load_cohort(session: AsyncSession, auth: AuthContext, cohort_id: uuid.UUID) -> Cohort:
    cohort = await session.get(Cohort, cohort_id)
    if cohort is None or cohort.archived_at is not None:
        raise HTTPException(status_code=404, detail="Cohort not found")
    return cohort


@router.get("/cohorts", response_model=list[CohortRead])
async def list_cohorts(
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> list[CohortRead]:
    """Admins see every cohort; everyone else sees the cohorts they're in."""
    await set_current_organization(session, auth.organization_id)
    admin = await is_org_admin(session, auth)
    query = select(Cohort).where(Cohort.archived_at.is_(None)).order_by(Cohort.created_at)
    if not admin:
        query = query.where(Cohort.id.in_(select(CohortMember.cohort_id).where(CohortMember.user_id == auth.user_id)))
    return await _cohort_reads(session, auth, list((await session.execute(query)).scalars()), admin)


@router.post("/cohorts", response_model=CohortRead, status_code=201)
async def create_cohort(
    payload: CohortCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CohortRead:
    await _require_admin(session, auth)
    cohort = Cohort(organization_id=auth.organization_id, name=payload.name.strip(), term=payload.term.strip(),
                    created_by=auth.user_id)
    session.add(cohort)
    await session.flush()
    session.add(_audit(auth, "cohort.create", cohort.id, name=cohort.name))
    await session.commit()
    await set_current_organization(session, auth.organization_id)
    await session.refresh(cohort)
    return (await _cohort_reads(session, auth, [cohort], True))[0]


@router.post("/cohorts/{cohort_id}/members", response_model=CohortRead, status_code=201)
async def add_member(
    cohort_id: uuid.UUID,
    payload: MemberAdd,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> CohortRead:
    """Adds an existing member of this organization (never creates accounts)."""
    await _require_admin(session, auth)
    cohort = await _load_cohort(session, auth, cohort_id)
    user = (
        await session.execute(
            select(User)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(
                func.lower(User.email) == payload.email.strip().lower(),
                OrganizationMember.organization_id == auth.organization_id,
            )
        )
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="not_an_organization_member")
    session.add(CohortMember(organization_id=auth.organization_id, cohort_id=cohort.id, user_id=user.id,
                             role=payload.role, added_by=auth.user_id))
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail="already_in_cohort") from exc
    session.add(_audit(auth, "cohort.member_add", cohort.id, user_id=str(user.id), role=payload.role))
    await session.commit()
    await set_current_organization(session, auth.organization_id)
    return (await _cohort_reads(session, auth, [cohort], True))[0]


@router.delete("/cohorts/{cohort_id}/members/{user_id}", status_code=204)
async def remove_member(
    cohort_id: uuid.UUID,
    user_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> Response:
    await _require_admin(session, auth)
    cohort = await _load_cohort(session, auth, cohort_id)
    result = await session.execute(
        delete(CohortMember).where(CohortMember.cohort_id == cohort.id, CohortMember.user_id == user_id)
    )
    if result.rowcount == 0:
        raise HTTPException(status_code=404, detail="Member not found")
    session.add(_audit(auth, "cohort.member_remove", cohort.id, user_id=str(user_id)))
    await session.commit()
    return Response(status_code=204)


@router.put("/ventures/{venture_id}/cohort", status_code=204)
async def set_venture_cohort(
    venture_id: uuid.UUID,
    payload: VentureCohort,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> Response:
    """The owner attaches the venture to a cohort they study in; admins may
    choose any cohort. None detaches it."""
    venture = await _load_venture(session, auth, venture_id)
    admin = await is_org_admin(session, auth)
    if not admin and venture.owner_id != auth.user_id:
        raise HTTPException(status_code=403, detail="owner_or_admin_only")
    if payload.cohort_id is not None:
        cohort = await _load_cohort(session, auth, payload.cohort_id)
        if not admin:
            studies_there = (
                await session.execute(
                    select(CohortMember.id).where(
                        CohortMember.cohort_id == cohort.id, CohortMember.user_id == venture.owner_id,
                        CohortMember.role == "student",
                    )
                )
            ).first()
            if not studies_there:
                raise HTTPException(status_code=403, detail="not_a_student_of_cohort")
    venture.cohort_id = payload.cohort_id
    session.add(
        AuditLog(organization_id=auth.organization_id, actor_user_id=auth.user_id, action="venture.cohort",
                 resource_type="venture", resource_id=venture.id,
                 log_metadata={"cohort_id": str(payload.cohort_id) if payload.cohort_id else None})
    )
    await session.commit()
    return Response(status_code=204)
