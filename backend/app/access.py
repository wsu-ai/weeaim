"""Who may see or change a venture inside one organization (EEAIM v2.0 SRS
WF-01, E11-01). Server-side only; RLS keeps organizations apart, and this
keeps teams apart inside one.

    org owner / admin                      -> full
    venture owner, or a venture_members row -> full
    faculty of the venture's cohort         -> faculty_read (read-only)
    anyone else                             -> none (reported as 404)

faculty_read refuses every non-GET/HEAD request, except routes that opt in
(faculty feedback) -- see routers/ventures.py:_load_venture.
"""

import uuid

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import AuthContext, find_membership
from app.models import CohortMember, Venture, VentureMember

ADMIN_ROLES = ("owner", "admin")
READ_METHODS = ("GET", "HEAD", "OPTIONS")


async def is_org_admin(session: AsyncSession, auth: AuthContext) -> bool:
    membership = await find_membership(session, auth.user_id, auth.organization_id)
    return membership is not None and membership.role in ADMIN_ROLES


def _faculty_cohorts(user_id: uuid.UUID):
    return select(CohortMember.cohort_id).where(CohortMember.user_id == user_id, CohortMember.role == "faculty")


def _team_ventures(user_id: uuid.UUID):
    return select(VentureMember.venture_id).where(VentureMember.user_id == user_id)


async def venture_access(session: AsyncSession, auth: AuthContext, venture: Venture) -> str:
    if await is_org_admin(session, auth):
        return "full"
    if venture.owner_id == auth.user_id:
        return "full"
    if (await session.execute(_team_ventures(auth.user_id).where(VentureMember.venture_id == venture.id))).first():
        return "full"
    if venture.cohort_id is not None and (
        await session.execute(_faculty_cohorts(auth.user_id).where(CohortMember.cohort_id == venture.cohort_id))
    ).first():
        return "faculty_read"
    return "none"


async def visible_ventures_filter(session: AsyncSession, auth: AuthContext):
    """A WHERE clause for the ventures this user may list (None = all)."""
    if await is_org_admin(session, auth):
        return None
    return or_(
        Venture.owner_id == auth.user_id,
        Venture.id.in_(_team_ventures(auth.user_id)),
        Venture.cohort_id.in_(_faculty_cohorts(auth.user_id)),
    )
