"""
Single and multiple file type assignments, and which submissions get compared.
Like test_api.py, these write to the database named by DATABASE_URL.
"""

import logging
import uuid
from itertools import combinations

import pytest

from app.database import AsyncSessionLocal, engine
from app.models import Class
from app.pipeline import similarity_check_node
from tests.test_source_similarity import C_PROGRAM, JAVA_STATS, item
from tests.test_uploads import client, content_for, headers, isolated_storage, world  # noqa: F401
from tests.test_ui_fields import grade_rows


@pytest.mark.parametrize("first, second", [(".py", ".java,.cpp"), (".c,.js", ".ipynb")])
async def test_create_and_edit_round_trip(world, first, second):
    """Both directions between single and multiple, with the forms the web UI sends."""
    async with AsyncSessionLocal() as session:
        cls = Class(name="c", section="", code=uuid.uuid4().hex[:8], teacher_id=world.admin.id)
        session.add(cls)
        await session.commit()
    auth = headers(world.admin)
    created = await world.client.post(
        f"/classes/{cls.id}/assignments", headers=auth,
        data={"title": "t", "description": "d", "deadline": "2030-01-01T00:00:00Z",
              "allowed_file_types": first},
    )
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    world.assignment_ids.append(aid)
    assert created.json()["allowed_file_types"] == first.split(",")

    edited = await world.client.patch(
        f"/assignments/{aid}", headers=auth,
        files={"allowed_file_types": (None, second)},
    )
    assert edited.status_code == 200, edited.text
    read = await world.client.get(f"/assignments/{aid}", headers=auth)
    assert read.json()["allowed_file_types"] == second.split(",")

    async with AsyncSessionLocal() as session:
        await session.delete(await session.get(Class, cls.id))
        await session.commit()


async def test_multi_type_assignment_accepts_each_of_its_types(world):
    types = (".ipynb", ".py", ".java", ".cpp", ".c", ".js", ".html")
    aid = await world.assignment(",".join(types))
    for ext in types:
        resp = await world.upload(aid, f"main{ext}", content_for(ext))
        assert resp.status_code == 200, resp.text
        [row] = await world.rows(aid)
        assert row.file_type == ext


async def check(*subs) -> dict:
    result = await similarity_check_node({"submissions": list(subs)})
    await engine.dispose()
    return {s["submission_id"]: s["similarity_flag"] for s in result["submissions"]}


async def test_two_java_files_are_compared():
    flags = await check(item(1, ".java", JAVA_STATS), item(2, ".java", JAVA_STATS))
    assert (flags[1].submission_id_a, flags[1].submission_id_b) == (1, 2)
    assert flags[2].overall_score == 1.0


async def test_identical_text_is_never_compared_across_types():
    types = (".ipynb", ".py", ".java", ".cpp", ".c", ".js", ".html")
    for first, second in [*combinations(types, 2), (".html", ".html")]:
        flags = await check(item(1, first, C_PROGRAM), item(2, second, C_PROGRAM))
        assert flags == {1: None, 2: None}, (first, second)


async def test_lone_file_gets_no_flag_and_is_logged(caplog):
    caplog.set_level(logging.INFO, logger="app.pipeline")
    flags = await check(
        item(1, ".java", JAVA_STATS), item(2, ".java", JAVA_STATS), item(3, ".c", C_PROGRAM),
    )
    assert flags[3] is None and flags[1] and flags[2]
    assert "skipped submission id=3: no other .c file" in caplog.text
    assert "submission id=1:" not in caplog.text


async def test_grade_rows_count_same_type_files(world):
    aid = await world.assignment(".py,.c,.html")
    async with AsyncSessionLocal() as session:
        from app.models import Student, Submission, UserRole

        extra = [
            Student(name=f"s{i}", email=f"{uuid.uuid4().hex}@course.edu",
                    hashed_password="x", role=UserRole.student)
            for i in range(5)
        ]
        session.add_all(extra)
        await session.flush()
        session.add_all([
            Submission(assignment_id=aid, student_id=s.id, file_path=f"u/{s.id}{ext}",
                       original_filename=f"f{ext}", file_type=ext)
            for s, ext in zip(extra, (".py", ".py", ".py", ".c", ".html"))
        ])
        await session.commit()

    counts = sorted(
        (r["file_type"], r["compared_with"]) for r in await grade_rows(world, aid)
    )
    assert counts == [(".c", 0), (".html", None), (".py", 2), (".py", 2), (".py", 2)]

    async with AsyncSessionLocal() as session:
        for s in extra:
            await session.delete(await session.get(Student, s.id))
        await session.commit()
