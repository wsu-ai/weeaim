"""Shared setup for the EEAIM v2.0 cohort / faculty tests: an organization
with an admin, two students and a faculty member, and a cleanup that also
removes cohort tables (they reference users, ventures and the organization).
"""

import pytest_asyncio
from sqlalchemy import delete, update

from app.db import async_session
from app.models import Cohort, CohortMember, FacultyFeedback, Venture
from app.tenancy import set_current_organization
from tests.test_venture_delete import IDEA, Org, World, client  # noqa: F401


class CohortWorld(World):
    async def cleanup(self) -> None:
        for org in self.orgs:
            async with async_session() as session:
                await set_current_organization(session, org.id)
                await session.execute(delete(FacultyFeedback).where(FacultyFeedback.organization_id == org.id))
                await session.execute(delete(CohortMember).where(CohortMember.organization_id == org.id))
                await session.execute(update(Venture).where(Venture.organization_id == org.id).values(cohort_id=None))
                await session.execute(delete(Cohort).where(Cohort.organization_id == org.id))
                await session.commit()
        await super().cleanup()


@pytest_asyncio.fixture(loop_scope="session")
async def world():
    w = CohortWorld()
    yield w
    await w.cleanup()


class Class:
    """One organization with a cohort: admin, faculty, two students, and a
    venture per student attached to the cohort."""

    def __init__(self, org: Org, admin: str, faculty: str, alice: str, bob: str, cohort: dict, ventures: dict):
        self.org, self.admin, self.faculty, self.alice, self.bob = org, admin, faculty, alice, bob
        self.cohort, self.ventures = cohort, ventures

    def h(self, email: str) -> dict:
        return self.org.headers(email)


async def make_class(world: CohortWorld, c, attach: bool = True) -> Class:
    org = await world.org()
    admin = await world.user(org, "admin")
    faculty = await world.user(org, "member")
    alice = await world.user(org, "member")
    bob = await world.user(org, "member")
    cohort = (await c.post("/api/cohorts", json={"name": "Venture Lab", "term": "2027 Spring"}, headers=org.headers(admin))).json()
    for email, role in ((faculty, "faculty"), (alice, "student"), (bob, "student")):
        added = await c.post(f"/api/cohorts/{cohort['id']}/members", json={"email": email, "role": role},
                             headers=org.headers(admin))
        assert added.status_code == 201, added.text
    ventures = {}
    for email in (alice, bob):
        venture_id = (await c.post("/api/ventures", json={"idea": IDEA}, headers=org.headers(email))).json()["id"]
        if attach:
            put = await c.put(f"/api/ventures/{venture_id}/cohort", json={"cohort_id": cohort["id"]}, headers=org.headers(email))
            assert put.status_code == 204, put.text
        ventures[email] = venture_id
    return Class(org, admin, faculty, alice, bob, cohort, ventures)
