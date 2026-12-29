"""Cohort management and the faculty review queue / feedback (EEAIM v2.0
SRS E11-01). Only admins manage cohorts; members must already belong to the
organization; feedback is faculty-written, team-readable and append-only.
"""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db import async_session
from app.tenancy import set_current_organization
from tests.cohort_helpers import IDEA, client, make_class, world  # noqa: F401


@pytest.mark.asyncio(loop_scope="session")
async def test_only_admins_manage_cohorts_and_members_must_be_in_the_org(world):
    async with client() as c:
        k = await make_class(world, c)
        student_create = await c.post("/api/cohorts", json={"name": "Mine"}, headers=k.h(k.alice))
        stranger = await c.post(f"/api/cohorts/{k.cohort['id']}/members",
                                json={"email": "nobody@nowhere.test", "role": "student"}, headers=k.h(k.admin))
        duplicate = await c.post(f"/api/cohorts/{k.cohort['id']}/members",
                                 json={"email": k.alice.upper(), "role": "student"}, headers=k.h(k.admin))
        student_view = (await c.get("/api/cohorts", headers=k.h(k.alice))).json()
        faculty_view = (await c.get("/api/cohorts", headers=k.h(k.faculty))).json()
        student_remove = await c.delete(f"/api/cohorts/{k.cohort['id']}/members/00000000-0000-0000-0000-000000000000",
                                        headers=k.h(k.alice))
    assert student_create.status_code == 403
    assert stranger.status_code == 404 and stranger.json()["detail"] == "not_an_organization_member"
    assert duplicate.status_code == 409  # email matching ignores case
    assert [(c_["name"], c_["my_role"], c_["members"]) for c_ in student_view] == [("Venture Lab", "student", [])]
    assert {m["role"] for m in faculty_view[0]["members"]} == {"faculty", "student"}
    assert student_remove.status_code == 403


@pytest.mark.asyncio(loop_scope="session")
async def test_attaching_a_venture_needs_owner_studying_in_the_cohort(world):
    async with client() as c:
        k = await make_class(world, c, attach=False)
        other = (await c.post("/api/cohorts", json={"name": "Other class"}, headers=k.h(k.admin))).json()
        not_student = await c.put(f"/api/ventures/{k.ventures[k.alice]}/cohort", json={"cohort_id": other["id"]},
                                  headers=k.h(k.alice))
        admin_any = await c.put(f"/api/ventures/{k.ventures[k.alice]}/cohort", json={"cohort_id": other["id"]},
                                headers=k.h(k.admin))
        detach = await c.put(f"/api/ventures/{k.ventures[k.alice]}/cohort", json={"cohort_id": None}, headers=k.h(k.alice))
    assert not_student.status_code == 403 and not_student.json()["detail"] == "not_a_student_of_cohort"
    assert admin_any.status_code == 204
    assert detach.status_code == 204


@pytest.mark.asyncio(loop_scope="session")
async def test_queue_puts_submitted_decisions_first(world):
    rationale = "Eight landlord interviews confirmed the problem, so we keep validating before any pilot."
    async with client() as c:
        k = await make_class(world, c)
        submitted = await c.put(f"/api/ventures/{k.ventures[k.bob]}/stages/decision_roadmap",
                                json={"answers": {"choice": "validate_further", "rationale": rationale}, "complete": True},
                                headers=k.h(k.bob))
        assert submitted.status_code == 200, submitted.text
        queue = (await c.get("/api/faculty/queue", headers=k.h(k.faculty))).json()
        student_queue = (await c.get("/api/faculty/queue", headers=k.h(k.alice))).json()
    assert [c_["name"] for c_ in queue["cohorts"]] == ["Venture Lab"]
    assert [i["venture_id"] for i in queue["items"]] == [k.ventures[k.bob], k.ventures[k.alice]]
    first = queue["items"][0]
    assert first["decision_submitted"] is True and first["decision_choice"] == "validate_further"
    assert first["owner"] == k.bob and first["total_stages"] == 15
    assert student_queue == {"cohorts": [], "items": []}


@pytest.mark.asyncio(loop_scope="session")
async def test_feedback_is_faculty_written_team_readable_and_append_only(world):
    async with client() as c:
        k = await make_class(world, c)
        alice_v = k.ventures[k.alice]
        given = await c.post(f"/api/ventures/{alice_v}/feedback",
                             json={"body": "Interview more tenants before pricing.", "stage_slug": "value_proposition"},
                             headers=k.h(k.faculty))
        team_read = (await c.get(f"/api/ventures/{alice_v}/feedback", headers=k.h(k.alice))).json()
        student_write = await c.post(f"/api/ventures/{alice_v}/feedback", json={"body": "self praise"}, headers=k.h(k.alice))
        classmate = await c.get(f"/api/ventures/{alice_v}/feedback", headers=k.h(k.bob))
        empty = await c.post(f"/api/ventures/{alice_v}/feedback", json={"body": ""}, headers=k.h(k.faculty))
    assert given.status_code == 201
    assert [(f["body"], f["stage_slug"], f["author"]) for f in team_read] == [
        ("Interview more tenants before pricing.", "value_proposition", "member"),
    ]
    assert student_write.status_code == 403 and student_write.json()["detail"] == "faculty_only"
    assert classmate.status_code == 404
    assert empty.status_code == 422
    async with async_session() as session:
        await set_current_organization(session, k.org.id)
        with pytest.raises(DBAPIError, match="immutable"):
            await session.execute(text("UPDATE faculty_feedback SET body = 'edited'"))
        await session.rollback()


@pytest.mark.asyncio(loop_scope="session")
async def test_cohorts_are_isolated_between_organizations(world):
    async with client() as c:
        a = await make_class(world, c)
        b = await make_class(world, c)
        b_view = (await c.get("/api/cohorts", headers=b.h(b.admin))).json()
        cross_add = await c.post(f"/api/cohorts/{a.cohort['id']}/members", json={"email": b.alice, "role": "student"},
                                 headers=b.h(b.admin))
        cross_attach = await c.put(f"/api/ventures/{b.ventures[b.alice]}/cohort", json={"cohort_id": a.cohort["id"]},
                                   headers=b.h(b.admin))
        b_queue = (await c.get("/api/faculty/queue", headers=b.h(b.faculty))).json()
    assert [c_["id"] for c_ in b_view] == [b.cohort["id"]]
    assert cross_add.status_code == 404 and cross_attach.status_code == 404
    assert {i["venture_id"] for i in b_queue["items"]} == set(b.ventures.values())
