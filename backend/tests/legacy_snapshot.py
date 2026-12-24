"""
Builds a published assignment with legacy graded and flagged rows in a throwaway
PostgreSQL schema, migrates it, and reads it back through the HTTP API.

fixtures/legacy_published_expected.json was recorded by running this file
(`python -m tests.legacy_snapshot`) against the code from before the
security-scan change. Do not regenerate it from newer code: that would turn the
"nothing changed" test into a comparison of the code with itself.
"""

import asyncio
import io
import json
import sys
import tempfile
import zipfile
from pathlib import Path

import httpx
from alembic import command
from alembic.config import Config
from sqlalchemy import pool, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth import create_access_token
from app.config import get_settings
from app.database import get_async_db_url, get_db
from app.main import app

BACKEND = Path(__file__).resolve().parent.parent
EXPECTED = Path(__file__).resolve().parent / "fixtures" / "legacy_published_expected.json"
SCHEMA = "legacy_published"
BEFORE_REVISION = "b2d5a8e31c42"
TABLES = ("students", "classes", "class_enrollments", "assignments", "submissions", "grades")

TEACHER, ALICE, BOB, CAROL, DAN, EVE, FRANK = 9001, 9002, 9003, 9004, 9005, 9006, 9007
CLASS_ID, ASSIGNMENT_ID = 9100, 9200
# name -> (submission id, grade id, file extension)
SUBMISSIONS = {
    ALICE: (9301, 9401, ".ipynb"),
    BOB: (9302, 9402, ".ipynb"),
    CAROL: (9303, 9403, ".py"),
    DAN: (9304, 9404, ".py"),
    FRANK: (9305, None, ".ipynb"),
}
COPY_REASON = (
    "Code match of 93.0% detected with Student ID 9003 (Bob, bob@example.edu) across 3 cell(s)."
)
GRADES = {
    ALICE: (0, "Flagged for copy case: 93% code match with student 9003 (bob@example.edu)",
            True, COPY_REASON, "flagged", False),
    BOB: (8.5, "Correct.\n\n💡 What would raise this grade: add tests.", False, None, "graded", False),
    CAROL: (7, "Works, but unclear.", True,
            "Possible copy, please review (marks not changed): 97.0% similar to the "
            "submission of Dan (dan@example.edu, Student ID 9005).", "flagged", False),
    DAN: (6, "Edited by the teacher.", True, "Edited by the teacher.", "flagged", True),
}
NAMES = {TEACHER: "Teacher", ALICE: "Alice", BOB: "Bob", CAROL: "Carol", DAN: "Dan",
         EVE: "Eve", FRANK: "Frank"}


def engine_for_schema():
    return create_async_engine(
        get_async_db_url(get_settings().DATABASE_URL),
        poolclass=pool.NullPool,
        connect_args={"server_settings": {"search_path": SCHEMA}},
    )


async def run_alembic(engine, revision):
    def work(connection):
        config = Config(str(BACKEND / "alembic.ini"))
        config.set_main_option("script_location", str(BACKEND / "alembic"))
        config.attributes["connection"] = connection
        command.upgrade(config, revision)

    async with engine.begin() as conn:
        await conn.run_sync(work)


async def _execute(engine, statement, **params):
    async with engine.begin() as conn:
        result = await conn.execute(text(statement), params)
        return result.mappings().all() if result.returns_rows else None


async def seed(engine, folder: Path):
    for uid, name in NAMES.items():
        role = "admin" if uid == TEACHER else "student"
        await _execute(
            engine,
            "INSERT INTO students (id, name, student_id_str, email, hashed_password, role, "
            "profile_completed, created_at) VALUES (:id, :name, :sid, :email, 'x', "
            f"'{role}', TRUE, '2026-01-01T00:00:00+00:00')",
            id=uid, name=name, sid=str(uid), email=f"{name.lower()}@example.edu",
        )
    await _execute(
        engine,
        "INSERT INTO classes (id, name, section, code, color, teacher_id, created_at) VALUES "
        "(:id, 'Legacy class', 'A', 'LEGACY', 'c', :t, '2026-01-02T00:00:00+00:00')",
        id=CLASS_ID, t=TEACHER,
    )
    for n, uid in enumerate((ALICE, BOB, CAROL, DAN, EVE, FRANK)):
        await _execute(
            engine,
            "INSERT INTO class_enrollments (id, class_id, student_id, enrolled_at) VALUES "
            "(:id, :c, :s, '2026-01-03T00:00:00+00:00')",
            id=9500 + n, c=CLASS_ID, s=uid,
        )
    await _execute(
        engine,
        "INSERT INTO assignments (id, class_id, title, description, rubric_text, max_marks, "
        "deadline, results_published, allowed_file_types, created_at) VALUES (:id, :c, 'Lab', "
        "'Do it', 'R', 10, '2026-02-01T00:00:00+00:00', TRUE, '.ipynb,.py', "
        "'2026-01-04T00:00:00+00:00')",
        id=ASSIGNMENT_ID, c=CLASS_ID,
    )
    for uid, (sub_id, grade_id, ext) in SUBMISSIONS.items():
        name = f"{NAMES[uid].lower()}{ext}"
        path = folder / f"student_{uid}_{name}"
        path.write_text('{"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}')
        status = GRADES[uid][4] if uid in GRADES else "pending"
        await _execute(
            engine,
            "INSERT INTO submissions (id, student_id, assignment_id, file_path, "
            "original_filename, file_type, submitted_at, status) VALUES (:id, :s, :a, :p, :n, "
            f":e, '2026-01-20T00:00:00+00:00', '{status}')",
            id=sub_id, s=uid, a=ASSIGNMENT_ID, p=str(path), n=name, e=ext,
        )
        if grade_id is None:
            continue
        marks, reasoning, flagged, reason, _, edited = GRADES[uid]
        await _execute(
            engine,
            "INSERT INTO grades (id, submission_id, marks, max_marks, reasoning_text, flagged, "
            "flag_reason, graded_at, manually_edited) VALUES (:id, :s, :m, 10, :r, :f, :fr, "
            "'2026-02-02T00:00:00+00:00', :me)",
            id=grade_id, s=sub_id, m=marks, r=reasoning, f=flagged, fr=reason, me=edited,
        )


async def table_rows(engine) -> dict:
    """Every row of every seeded table, with whatever columns exist right now."""
    found = {}
    for table in TABLES:
        rows = await _execute(engine, f"SELECT * FROM {table} ORDER BY id")
        found[table] = [{k: str(v) for k, v in row.items() if k != "file_path"} for row in rows]
    return found


def requests_to_read() -> dict:
    """label -> (user id, path) for every read endpoint that shows this assignment."""
    a, c = ASSIGNMENT_ID, CLASS_ID
    reads = {
        "teacher grades": (TEACHER, f"/admin/assignments/{a}/grades"),
        "teacher assignment": (TEACHER, f"/assignments/{a}"),
        "teacher assignments": (TEACHER, "/assignments"),
        "teacher class assignments": (TEACHER, f"/classes/{c}/assignments"),
        "teacher class": (TEACHER, f"/classes/{c}"),
        "teacher people": (TEACHER, f"/classes/{c}/people"),
        "portal stats": (TEACHER, "/admin/stats"),
        "portal submissions": (TEACHER, "/admin/submissions"),
        "student assignment": (ALICE, f"/assignments/{a}"),
    }
    for uid in (ALICE, BOB, CAROL, DAN, EVE, FRANK):
        reads[f"grades of {NAMES[uid]}"] = (uid, "/students/me/grades")
    return reads


def auth(uid):
    return {"Authorization": f"Bearer {create_access_token({'sub': str(uid)})}"}


async def read_api(client) -> dict:
    found = {}
    for label, (uid, path) in requests_to_read().items():
        resp = await client.get(path, headers=auth(uid))
        found[label] = {"status": resp.status_code, "body": resp.json()}

    single = await client.get("/admin/submissions/9303/download", headers=auth(TEACHER))
    found["download one"] = {
        "status": single.status_code,
        "body": {"disposition": single.headers.get("content-disposition"), "bytes": len(single.content)},
    }
    bundle = await client.get(
        f"/admin/assignments/{ASSIGNMENT_ID}/download-all", headers=auth(TEACHER)
    )
    found["download all"] = {
        "status": bundle.status_code,
        "body": sorted(zipfile.ZipFile(io.BytesIO(bundle.content)).namelist()),
    }
    return found


class LegacyDatabase:
    """The throwaway schema, with the app's get_db pointed at it."""

    def __init__(self, folder: Path):
        self.folder = folder

    async def __aenter__(self):
        admin = create_async_engine(
            get_async_db_url(get_settings().DATABASE_URL), poolclass=pool.NullPool
        )
        async with admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
            await conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
        self.admin = admin
        self.engine = engine_for_schema()
        self.sessions = async_sessionmaker(self.engine, class_=AsyncSession, expire_on_commit=False)

        async def override():
            async with self.sessions() as session:
                yield session
                await session.commit()

        app.dependency_overrides[get_db] = override
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        )
        return self

    async def __aexit__(self, *exc):
        app.dependency_overrides.pop(get_db, None)
        await self.client.aclose()
        await self.engine.dispose()
        async with self.admin.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA {SCHEMA} CASCADE"))
        await self.admin.dispose()


async def record():
    with tempfile.TemporaryDirectory() as tmp:
        async with LegacyDatabase(Path(tmp)) as db:
            await run_alembic(db.engine, BEFORE_REVISION)
            await seed(db.engine, db.folder)
            EXPECTED.write_text(
                json.dumps(await read_api(db.client), indent=1, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )


if __name__ == "__main__":
    asyncio.run(record())
    sys.exit(0)
