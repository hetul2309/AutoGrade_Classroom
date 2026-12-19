"""
API fields the web UI relies on: an assignment's allowed_file_types, and the file
name and type on admin grade rows. Like test_api.py, these write to the database
named by DATABASE_URL.
"""

from datetime import datetime, timezone

from app.database import AsyncSessionLocal
from app.models import Assignment, Grade, Submission
from app.uploads import submission_name_and_type
from tests.test_uploads import client, content_for, headers, isolated_storage, world  # noqa: F401


async def grade_rows(world, assignment_id):
    resp = await world.client.get(
        f"/admin/assignments/{assignment_id}/grades", headers=headers(world.admin)
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_assignment_responses_list_allowed_types(world):
    aid = await world.assignment(".py,.c")
    one = await world.client.get(f"/assignments/{aid}", headers=headers(world.admin))
    assert one.json()["allowed_file_types"] == [".py", ".c"]
    listed = await world.client.get("/assignments", headers=headers(world.admin))
    [mine] = [a for a in listed.json() if a["id"] == aid]
    assert mine["allowed_file_types"] == [".py", ".c"]


async def test_grade_rows_carry_file_name_and_type(world):
    aid = await world.assignment(".py")
    uploaded = await world.teacher_upload(aid, "Main.PY", content_for(".py"))
    assert uploaded.status_code == 200, uploaded.text
    expected = ("Main.PY", ".py")
    assert (uploaded.json()["original_filename"], uploaded.json()["file_type"]) == expected

    [row] = await grade_rows(world, aid)
    assert (row["original_filename"], row["file_type"]) == expected

    # A manual grade edit returns the same fields.
    async with AsyncSessionLocal() as session:
        grade = Grade(
            submission_id=row["submission_id"], marks=1, max_marks=10,
            reasoning_text="r", graded_at=datetime.now(timezone.utc),
        )
        session.add(grade)
        await session.commit()
    patched = await world.client.patch(
        f"/admin/grades/{grade.id}", json={"marks": 2}, headers=headers(world.admin)
    )
    assert patched.status_code == 200, patched.text
    assert (patched.json()["original_filename"], patched.json()["file_type"]) == expected


async def test_grade_rows_for_class_students(world):
    """Enrolled students get a row whether or not they submitted."""
    from app.models import Class, ClassEnrollment

    async with AsyncSessionLocal() as session:
        cls = Class(name="c", section="", code=f"T{world.alice.id}", teacher_id=world.admin.id)
        session.add(cls)
        await session.flush()
        session.add_all(
            [ClassEnrollment(class_id=cls.id, student_id=s.id) for s in (world.alice, world.bob)]
        )
        await session.commit()
    aid = await world.assignment(".c")
    async with AsyncSessionLocal() as session:
        (await session.get(Assignment, aid)).class_id = cls.id
        await session.commit()
    assert (await world.upload(aid, "a.c", content_for(".c"))).status_code == 200

    by_student = {r["student_id"]: r for r in await grade_rows(world, aid)}
    assert by_student[world.alice.id]["original_filename"] == "a.c"
    assert by_student[world.alice.id]["file_type"] == ".c"
    assert by_student[world.bob.id]["original_filename"] is None
    assert by_student[world.bob.id]["file_type"] is None

    async with AsyncSessionLocal() as session:
        await session.delete(await session.get(Assignment, aid))
        await session.delete(await session.get(Class, cls.id))
        await session.commit()


def test_rows_from_before_file_types_were_stored():
    old = Submission(assignment_id=3, student_id=7, file_path="u/assignment_3/student_7_lab.ipynb")
    assert submission_name_and_type(old) == ("lab.ipynb", ".ipynb")
