"""
Migration tests. They always run on a temporary SQLite file, and also on PostgreSQL
when MIGRATION_TEST_DATABASE_URL names an empty database ending in "_test".
The PostgreSQL run DROPS the public schema of that database.
"""

import asyncio
import os
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine, inspect, pool, text
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401 — registers the tables on Base.metadata
from app.database import Base

BACKEND = Path(__file__).resolve().parent.parent
INITIAL, CATCH_UP, STAGE_1 = "9189970e1a0d", "a1c4f7d20b31", "b2d5a8e31c42"
POSTGRES_URL = os.environ.get("MIGRATION_TEST_DATABASE_URL", "")


class Database:
    """Runs synchronous work, including Alembic commands, against one test database."""

    def __init__(self, url: str):
        self.url = url

    def run(self, work):
        if self.url.startswith("sqlite"):
            engine = create_engine(self.url)
            try:
                with engine.begin() as conn:
                    return work(conn)
            finally:
                engine.dispose()

        async def go():
            engine = create_async_engine(self.url, poolclass=pool.NullPool)
            try:
                async with engine.begin() as conn:
                    return await conn.run_sync(work)
            finally:
                await engine.dispose()

        return asyncio.run(go())

    def alembic(self, action, revision):
        def work(conn):
            config = Config(str(BACKEND / "alembic.ini"))
            config.set_main_option("script_location", str(BACKEND / "alembic"))
            config.attributes["connection"] = conn
            action(config, revision)

        self.run(work)

    def upgrade(self, revision="head"):
        self.alembic(command.upgrade, revision)

    def downgrade(self, revision):
        self.alembic(command.downgrade, revision)

    def sql(self, statement, **params):
        def work(conn):
            result = conn.execute(text(statement), params)
            return result.fetchall() if result.returns_rows else None

        return self.run(work)

    def columns(self, table):
        return self.run(lambda conn: {c["name"] for c in inspect(conn).get_columns(table)})

    def schema_differences(self):
        """Structural differences from the models (comments and defaults ignored)."""

        def work(conn):
            context = MigrationContext.configure(
                conn, opts={"compare_type": False, "compare_server_default": False}
            )
            found = []
            for diff in compare_metadata(context, Base.metadata):
                kinds = [d[0] for d in diff] if isinstance(diff, list) else [diff[0]]
                if not all(kind.endswith("_comment") for kind in kinds):
                    found.append(diff)
            return found

        return self.run(work)


@pytest.fixture(params=["sqlite", "postgresql"])
def db(request, tmp_path):
    if request.param == "sqlite":
        yield Database(f"sqlite:///{(tmp_path / 'migrations.db').as_posix()}")
        return
    if not POSTGRES_URL:
        pytest.skip("MIGRATION_TEST_DATABASE_URL is not set")
    if not POSTGRES_URL.split("?")[0].endswith("_test"):
        pytest.fail("Refusing to reset a database whose name does not end in _test")
    database = Database(POSTGRES_URL)

    def reset():
        database.sql("DROP SCHEMA public CASCADE")
        database.sql("CREATE SCHEMA public")

    reset()
    yield database
    reset()


def seed_submission(db, file_path="C:\\app\\uploads\\assignment_1\\student_1_my_lab.ipynb"):
    """Inserts one student, assignment and submission into the pre-Stage-1 schema."""
    db.sql(
        "INSERT INTO students (id, name, email, hashed_password, role, profile_completed) "
        "VALUES (1, 'S', 's@example.edu', 'x', 'student', TRUE)"
    )
    db.sql(
        "INSERT INTO assignments (id, title, description, rubric_text, max_marks, deadline, "
        "results_published) VALUES (1, 'A', 'D', 'R', 10, '2027-01-01 00:00:00', FALSE)"
    )
    db.sql(
        "INSERT INTO submissions (id, student_id, assignment_id, file_path, status) "
        "VALUES (1, 1, 1, :path, 'pending')",
        path=file_path,
    )


def test_fresh_database_upgrade_matches_models(db):
    db.upgrade()
    assert db.schema_differences() == []


def test_stage_1_downgrade_and_upgrade_keeps_rows(db):
    db.upgrade(CATCH_UP)
    seed_submission(db)
    db.upgrade()

    db.downgrade(CATCH_UP)
    assert "allowed_file_types" not in db.columns("assignments")
    assert not {"original_filename", "file_type"} & db.columns("submissions")
    assert db.sql("SELECT id FROM submissions") == [(1,)]

    db.upgrade()
    assert db.schema_differences() == []


def test_populated_database_is_backfilled(db):
    db.upgrade(CATCH_UP)
    seed_submission(db)
    db.upgrade()

    assert db.sql("SELECT original_filename, file_type FROM submissions") == [
        ("my_lab.ipynb", ".ipynb")
    ]
    assert db.sql("SELECT allowed_file_types FROM assignments") == [(".ipynb",)]


def test_stamped_up_to_date_database(db):
    """The live plan: tables already exist, so stamp the initial revision and upgrade."""
    db.upgrade(CATCH_UP)
    seed_submission(db, "/srv/uploads/assignment_1/student_1_lab.ipynb")
    db.sql("DROP TABLE alembic_version")

    db.alembic(command.stamp, INITIAL)
    db.upgrade()

    assert db.schema_differences() == []
    assert db.sql("SELECT original_filename FROM submissions") == [("lab.ipynb",)]


def test_catch_up_fills_partially_patched_database(db):
    """Some tables and columns already added by hand or by the old scripts."""
    db.upgrade(INITIAL)
    db.sql("ALTER TABLE students ADD COLUMN avatar_url VARCHAR(500)")
    db.sql("ALTER TABLE submissions ADD COLUMN cloudinary_url VARCHAR(500)")
    db.sql(
        "CREATE TABLE classes (id INTEGER PRIMARY KEY, name VARCHAR(255) NOT NULL, "
        "section VARCHAR(255) NOT NULL, code VARCHAR(10) NOT NULL, color VARCHAR(100) NOT NULL, "
        "teacher_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE, "
        "created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL)"
    )

    db.upgrade()

    assert {"avatar_url", "first_name"} <= db.columns("students")
    assert {"cloudinary_url", "cloudinary_public_id"} <= db.columns("submissions")
    assert db.run(lambda conn: inspect(conn).has_table("user_notifications"))
    assert "ix_classes_code" in db.run(
        lambda conn: {i["name"] for i in inspect(conn).get_indexes("classes")}
    )


# student_id and assignment_id are both 1 for every row below.
BACKFILL_CASES = [
    ("/srv/uploads/assignment_1/student_1_lab.ipynb", "lab.ipynb"),
    ("C:\\app\\uploads\\student_1_lab.ipynb", "lab.ipynb"),
    ("C:\\app/uploads\\mixed/student_1_lab.ipynb", "lab.ipynb"),
    ("assignment_1_1_report.ipynb", "report.ipynb"),
    ("/u/assignment_1_1_student_1_x.ipynb", "student_1_x.ipynb"),  # one prefix only
    ("/u/student_1_student_1_x.ipynb", "student_1_x.ipynb"),
    ("/u/student_2_other.ipynb", "student_2_other.ipynb"),
    ("/u/Student_1_case.ipynb", "Student_1_case.ipynb"),
    ("/u/studentX1_wildcard.ipynb", "studentX1_wildcard.ipynb"),
    ("plain.ipynb", "plain.ipynb"),
    ("/u/student_1_my lab (2) 100% ñ.ipynb", "my lab (2) 100% ñ.ipynb"),
    ("/u/student_1_" + "a" * 300, "a" * 255),
    ("/u/student_1_", None),
    ("/u/folder/", None),
    ("", None),
]


def test_backfill_filename_edge_cases(db):
    db.upgrade(CATCH_UP)
    seed_submission(db, BACKFILL_CASES[0][0])
    for row_id, (path, _) in enumerate(BACKFILL_CASES[1:], start=2):
        db.sql(
            "INSERT INTO submissions (id, student_id, assignment_id, file_path, status) "
            "VALUES (:id, 1, 1, :path, 'pending')",
            id=row_id, path=path,
        )
    db.upgrade()

    rows = db.sql("SELECT original_filename, file_type FROM submissions ORDER BY id")
    assert [tuple(row) for row in rows] == [(name, ".ipynb") for _, name in BACKFILL_CASES]


def test_backfill_keeps_existing_values(db):
    """Columns that already exist (e.g. from create_all) are not overwritten."""
    db.upgrade(CATCH_UP)
    seed_submission(db, "/u/student_1_new.ipynb")
    db.sql("ALTER TABLE submissions ADD COLUMN original_filename VARCHAR(255)")
    db.sql("ALTER TABLE submissions ADD COLUMN file_type VARCHAR(16)")
    db.sql("UPDATE submissions SET original_filename = 'kept.ipynb'")
    db.sql(
        "INSERT INTO submissions (id, student_id, assignment_id, file_path, status, file_type) "
        "VALUES (2, 1, 1, '/u/student_1_done.py', 'pending', '.py')"
    )
    db.upgrade()

    rows = db.sql("SELECT original_filename, file_type FROM submissions ORDER BY id")
    assert [tuple(row) for row in rows] == [("kept.ipynb", ".ipynb"), (None, ".py")]


def test_security_scan_migration_only_adds_columns(db):
    db.upgrade(STAGE_1)
    seed_submission(db)
    db.sql(
        "INSERT INTO grades (id, submission_id, marks, max_marks, reasoning_text, flagged, "
        "flag_reason, manually_edited) VALUES (1, 1, 0, 10, 'r', TRUE, 'old reason', FALSE)"
    )
    select_old = (
        "SELECT s.id, s.file_path, s.status, g.marks, g.reasoning_text, g.flagged, g.flag_reason, "
        "g.graded_at FROM submissions s JOIN grades g ON g.submission_id = s.id"
    )
    before = db.sql(select_old)

    for _ in range(2):  # upgrade, downgrade, upgrade again
        db.upgrade()
        assert db.schema_differences() == []
        assert db.sql(select_old) == before
        assert [tuple(r) for r in db.sql(
            "SELECT scan_status, scan_score, scan_detail, scanned_at FROM submissions"
        )] == [("unscanned", None, None, None)]
        assert [tuple(r) for r in db.sql("SELECT flag_type FROM grades")] == [(None,)]

        db.downgrade(STAGE_1)
        assert not {"scan_status", "scan_score", "scan_detail", "scanned_at"} & db.columns("submissions")
        assert "flag_type" not in db.columns("grades")
        assert db.sql(select_old) == before
