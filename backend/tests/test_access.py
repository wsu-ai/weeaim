"""Venture access inside one organization (EEAIM v2.0 SRS WF-01, E11-01,
AT-07): students see only their own team's ventures, cohort faculty read
only, org admins everything. Not-visible is reported as 404.
"""

import re
import uuid

import pytest

from app.main import app
from tests.cohort_helpers import client, make_class, world  # noqa: F401


@pytest.mark.asyncio(loop_scope="session")
async def test_students_only_see_their_own_ventures(world):
    async with client() as c:
        k = await make_class(world, c)
        alice_v, bob_v = k.ventures[k.alice], k.ventures[k.bob]
        alice_list = [v["id"] for v in (await c.get("/api/ventures", headers=k.h(k.alice))).json()]
        cross_get = await c.get(f"/api/ventures/{bob_v}", headers=k.h(k.alice))
        cross_stage = await c.get(f"/api/ventures/{bob_v}/stages", headers=k.h(k.alice))
        cross_write = await c.post(f"/api/ventures/{bob_v}/evidence",
                                   json={"origin": "survey", "statement": "x"}, headers=k.h(k.alice))
        admin_list = [v["id"] for v in (await c.get("/api/ventures", headers=k.h(k.admin))).json()]
        admin_get = await c.get(f"/api/ventures/{bob_v}", headers=k.h(k.admin))
    assert alice_list == [alice_v]
    assert cross_get.status_code == cross_stage.status_code == cross_write.status_code == 404
    assert set(admin_list) == {alice_v, bob_v} and admin_get.status_code == 200


@pytest.mark.asyncio(loop_scope="session")
async def test_faculty_read_assigned_cohort_ventures_but_cannot_write(world):
    async with client() as c:
        k = await make_class(world, c)
        alice_v = k.ventures[k.alice]
        listing = [v["id"] for v in (await c.get("/api/ventures", headers=k.h(k.faculty))).json()]
        reads = [
            (await c.get(path, headers=k.h(k.faculty))).status_code
            for path in (f"/api/ventures/{alice_v}", f"/api/ventures/{alice_v}/stages",
                         f"/api/ventures/{alice_v}/evidence", f"/api/ventures/{alice_v}/gates",
                         f"/api/ventures/{alice_v}/decision-dossier")
        ]
        writes = [
            (await c.put(f"/api/ventures/{alice_v}/stages/problem_definition",
                         json={"answers": {"problem_statement": "x", "evidence_for_problem": "x", "who_experiences_it": "x",
                                     "frequency_severity": "x"}, "complete": False},
                         headers=k.h(k.faculty))).status_code,
            (await c.post(f"/api/ventures/{alice_v}/evidence", json={"origin": "survey", "statement": "x"},
                          headers=k.h(k.faculty))).status_code,
            (await c.post(f"/api/ventures/{alice_v}/hypotheses", json={"claim": "x"}, headers=k.h(k.faculty))).status_code,
            (await c.post(f"/api/ventures/{alice_v}/risks", json={"title": "x", "lens": "people", "category": "safety",
                                                                  "severity": "low", "residual_severity": "low"},
                          headers=k.h(k.faculty))).status_code,
        ]
        access = (await c.get(f"/api/ventures/{alice_v}/my-access", headers=k.h(k.faculty))).json()
    assert set(listing) == set(k.ventures.values())
    assert reads == [200] * 5
    assert writes == [403] * 4
    assert access == {"access": "faculty_read", "read_only": True, "can_give_feedback": True, "cohort_id": k.cohort["id"]}


@pytest.mark.asyncio(loop_scope="session")
async def test_faculty_cannot_see_ventures_outside_their_cohorts(world):
    async with client() as c:
        k = await make_class(world, c, attach=False)  # ventures not attached to the cohort
        alice_v = k.ventures[k.alice]
        assert (await c.get(f"/api/ventures/{alice_v}", headers=k.h(k.faculty))).status_code == 404
        assert (await c.get("/api/ventures", headers=k.h(k.faculty))).json() == []


def _venture_routes():
    for route in app.routes:
        path = getattr(route, "path", "")
        if "{venture_id}" in path and path.startswith("/api/ventures"):
            for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
                yield method, path


def _fill(path: str, venture_id: str) -> str:
    path = path.replace("{venture_id}", venture_id)
    return re.sub(r"\{[a-z_]+\}", str(uuid.uuid4()), path)


@pytest.mark.asyncio(loop_scope="session")
async def test_route_sweep_outsiders_get_nothing_and_faculty_write_nothing(world):
    """Every venture route: a classmate never gets a success, and cohort
    faculty never get a success on a write (except leaving feedback)."""
    async with client() as c:
        k = await make_class(world, c)
        bob_v = k.ventures[k.bob]
        leaks, faculty_writes = [], []
        for method, path in sorted(set(_venture_routes())):
            url = _fill(path, bob_v)
            outsider = await c.request(method, url, headers=k.h(k.alice), json={})
            if outsider.status_code < 400:
                leaks.append((method, path, outsider.status_code))
            if method != "GET" and not path.endswith("/feedback"):
                as_faculty = await c.request(method, url, headers=k.h(k.faculty), json={})
                if as_faculty.status_code < 400:
                    faculty_writes.append((method, path, as_faculty.status_code))
    assert leaks == []
    assert faculty_writes == []
