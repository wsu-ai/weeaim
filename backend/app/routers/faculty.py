"""Faculty review queue and written feedback (EEAIM v2.0 SRS E11-01).

Faculty see the ventures of the cohorts they teach, read-only (app/access.py),
plus a queue that puts submitted Stage 15 decisions first. Feedback is the
one thing faculty may write on a venture; it is append-only and visible to
the venture's team. Approving decisions and gate exceptions are not part of
this slice.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import is_org_admin, venture_access
from app.auth import AuthContext, get_auth_context
from app.db import get_session
from app.models import AuditLog, Cohort, CohortMember, FacultyFeedback, User, Venture, WizardResponse, WizardStage
from app.routers.ventures import _load_venture
from app.tenancy import set_current_organization

router = APIRouter(prefix="/api", tags=["faculty"])


class FeedbackCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=4000)
    stage_slug: str | None = Field(default=None, max_length=40)


class FeedbackRead(BaseModel):
    id: uuid.UUID
    stage_slug: str | None
    body: str
    author: str | None
    created_at: datetime


async def _feedback_reads(session: AsyncSession, venture_id: uuid.UUID) -> list[FeedbackRead]:
    rows = (
        await session.execute(
            select(FacultyFeedback, User.display_name, User.email)
            .outerjoin(User, User.id == FacultyFeedback.author_id)
            .where(FacultyFeedback.venture_id == venture_id)
            .order_by(FacultyFeedback.created_at.desc(), FacultyFeedback.id)
        )
    ).all()
    return [
        FeedbackRead(id=f.id, stage_slug=f.stage_slug, body=f.body, author=name or email, created_at=f.created_at)
        for f, name, email in rows
    ]


async def _can_give_feedback(session: AsyncSession, auth: AuthContext, venture: Venture) -> bool:
    return await is_org_admin(session, auth) or await venture_access(session, auth, venture) == "faculty_read"


@router.get("/ventures/{venture_id}/my-access")
async def my_access(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """What the signed-in user may do here, for the UI (the server enforces it anyway)."""
    venture = await _load_venture(session, auth, venture_id)
    access = await venture_access(session, auth, venture)
    return {
        "access": access,
        "read_only": access == "faculty_read",
        "can_give_feedback": await _can_give_feedback(session, auth, venture),
        "cohort_id": str(venture.cohort_id) if venture.cohort_id else None,
    }


@router.get("/ventures/{venture_id}/feedback", response_model=list[FeedbackRead])
async def list_feedback(
    venture_id: uuid.UUID,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> list[FeedbackRead]:
    venture = await _load_venture(session, auth, venture_id)
    return await _feedback_reads(session, venture.id)


@router.post("/ventures/{venture_id}/feedback", response_model=list[FeedbackRead], status_code=201)
async def give_feedback(
    venture_id: uuid.UUID,
    payload: FeedbackCreate,
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> list[FeedbackRead]:
    """Faculty of the venture's cohort (or an admin) leave written feedback."""
    venture = await _load_venture(session, auth, venture_id, allow_faculty_write=True)
    if not await _can_give_feedback(session, auth, venture):
        raise HTTPException(status_code=403, detail="faculty_only")
    feedback = FacultyFeedback(
        organization_id=auth.organization_id, venture_id=venture.id, stage_slug=payload.stage_slug,
        author_id=auth.user_id, body=payload.body.strip(),
    )
    session.add(feedback)
    await session.flush()
    session.add(
        AuditLog(organization_id=auth.organization_id, actor_user_id=auth.user_id, action="faculty.feedback",
                 resource_type="venture", resource_id=venture.id, log_metadata={"stage": payload.stage_slug})
    )
    await session.commit()
    await set_current_organization(session, auth.organization_id)
    return await _feedback_reads(session, venture.id)


@router.get("/faculty/queue")
async def review_queue(
    auth: AuthContext = Depends(get_auth_context),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Ventures in the cohorts this user teaches: submitted Stage 15
    decisions first, then most recently active."""
    await set_current_organization(session, auth.organization_id)
    cohorts = list(
        (
            await session.execute(
                select(Cohort)
                .join(CohortMember, CohortMember.cohort_id == Cohort.id)
                .where(CohortMember.user_id == auth.user_id, CohortMember.role == "faculty", Cohort.archived_at.is_(None))
                .order_by(Cohort.name)
            )
        ).scalars()
    )
    if not cohorts:
        return {"cohorts": [], "items": []}
    cohort_names = {c.id: c.name for c in cohorts}
    ventures = list(
        (
            await session.execute(
                select(Venture).where(Venture.cohort_id.in_(cohort_names), Venture.archived_at.is_(None))
            )
        ).scalars()
    )
    ids = [v.id for v in ventures]
    total_stages = (await session.execute(select(func.count()).select_from(WizardStage))).scalar_one()
    responses = (
        await session.execute(
            select(WizardResponse, WizardStage.slug)
            .join(WizardStage, WizardStage.id == WizardResponse.wizard_stage_id)
            .where(WizardResponse.venture_id.in_(ids))
        )
    ).all() if ids else []
    owners = dict((await session.execute(select(User.id, User.email).where(User.id.in_([v.owner_id for v in ventures])))).all()) if ids else {}
    last_feedback = dict(
        (
            await session.execute(
                select(FacultyFeedback.venture_id, func.max(FacultyFeedback.created_at))
                .where(FacultyFeedback.venture_id.in_(ids))
                .group_by(FacultyFeedback.venture_id)
            )
        ).all()
    ) if ids else {}
    by_venture: dict = {}
    for response, slug in responses:
        by_venture.setdefault(response.venture_id, []).append((response, slug))
    items = []
    for venture in ventures:
        rows = by_venture.get(venture.id, [])
        decision = next((r for r, slug in rows if slug == "decision_roadmap"), None)
        submitted = bool(decision and isinstance(decision.answers, dict) and decision.answers.get("dossier_hash"))
        last_activity = max([venture.updated_at, *(r.updated_at for r, _ in rows)])
        items.append({
            "venture_id": str(venture.id),
            "title": venture.title,
            "cohort": cohort_names[venture.cohort_id],
            "owner": owners.get(venture.owner_id),
            "completed_stages": sum(1 for r, _ in rows if r.status == "completed"),
            "total_stages": total_stages,
            "decision_submitted": submitted,
            "decision_choice": decision.answers.get("choice") if submitted else None,
            "last_activity": last_activity.isoformat(),
            "last_feedback": last_feedback[venture.id].isoformat() if venture.id in last_feedback else None,
        })
    # Submitted decisions first; most recent activity first within each group.
    submitted_items = sorted([i for i in items if i["decision_submitted"]], key=lambda i: i["last_activity"], reverse=True)
    other_items = sorted([i for i in items if not i["decision_submitted"]], key=lambda i: i["last_activity"], reverse=True)
    return {"cohorts": [{"id": str(c.id), "name": c.name, "term": c.term} for c in cohorts],
            "items": submitted_items + other_items}
