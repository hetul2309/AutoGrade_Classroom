"""
Upload validation and downloads for single-file submissions.
Like test_api.py, these write to the database named by DATABASE_URL.
"""

import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app import main
from app.auth import create_access_token
from app.config import get_settings
from app.database import AsyncSessionLocal, engine
from app.main import app
from app.models import Assignment, Grade, Student, Submission, UserRole
from app.schemas import ALLOWED_FILE_TYPES

NOTEBOOK = json.dumps({"cells": [], "metadata": {}, "nbformat": 4, "nbformat_minor": 5}).encode()
MB = 1024 * 1024


def content_for(ext: str) -> bytes:
    return NOTEBOOK if ext == ".ipynb" else b"x = 1\n"


@pytest.fixture(autouse=True)
def isolated_storage(tmp_path, monkeypatch):
    """Files go to a temporary folder and nothing is sent to Cloudinary."""
    monkeypatch.setattr(get_settings(), "UPLOAD_DIR", str(tmp_path))

    async def no_cloud(*args, **kwargs):
        return None

    monkeypatch.setattr(main, "upload_file_to_cloudinary", no_cloud)


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    await engine.dispose()


def headers(user: Student) -> dict:
    token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


class World:
    """One admin, two students and any number of assignments, removed afterwards."""

    def __init__(self, client):
        self.client = client
        self.assignment_ids = []

    async def add_users(self):
        tag = uuid.uuid4().hex[:8]
        async with AsyncSessionLocal() as session:
            users = [
                Student(name=n, email=f"{n}_{tag}@course.edu", hashed_password="x", role=r)
                for n, r in (("admin", UserRole.admin), ("alice", UserRole.student),
                             ("bob", UserRole.student))
            ]
            session.add_all(users)
            await session.commit()
        self.admin, self.alice, self.bob = users

    async def assignment(self, types: str = ".ipynb") -> int:
        async with AsyncSessionLocal() as session:
            a = Assignment(
                title="Upload test", description="d", allowed_file_types=types,
                deadline=datetime.now(timezone.utc) + timedelta(days=2),
            )
            session.add(a)
            await session.commit()
        self.assignment_ids.append(a.id)
        return a.id

    async def upload(self, assignment_id, name, data, user=None):
        user = user or self.alice
        return await self.client.post(
            "/submissions/upload",
            data={"assignment_id": str(assignment_id)},
            files={"file": (name, data, "application/octet-stream")},
            headers=headers(user),
        )

    async def teacher_upload(self, assignment_id, name, data, as_user=None):
        return await self.client.post(
            f"/admin/assignments/{assignment_id}/submissions/upload",
            data={"student_id": str(self.alice.id)},
            files={"file": (name, data, "application/octet-stream")},
            headers=headers(as_user or self.admin),
        )

    async def rows(self, assignment_id) -> list[Submission]:
        async with AsyncSessionLocal() as session:
            stmt = select(Submission).where(Submission.assignment_id == assignment_id)
            return list((await session.execute(stmt)).scalars().all())

    async def download(self, submission_id):
        return await self.client.get(
            f"/admin/submissions/{submission_id}/download", headers=headers(self.admin)
        )

    async def cleanup(self):
        async with AsyncSessionLocal() as session:
            for model, ids in ((Assignment, self.assignment_ids),
                               (Student, [self.admin.id, self.alice.id, self.bob.id])):
                for i in ids:
                    obj = await session.get(model, i)
                    if obj:
                        await session.delete(obj)
                await session.commit()


@pytest_asyncio.fixture
async def world(client):
    w = World(client)
    await w.add_users()
    yield w
    await w.cleanup()


@pytest.mark.parametrize("ext", ALLOWED_FILE_TYPES)
async def test_each_type_accepted_when_allowed(world, ext):
    aid = await world.assignment(ext)
    resp = await world.upload(aid, f"main{ext}", content_for(ext))
    assert resp.status_code == 200, resp.text
    [row] = await world.rows(aid)
    assert (row.original_filename, row.file_type) == (f"main{ext}", ext)
    assert Path(row.file_path).read_bytes() == content_for(ext)


@pytest.mark.parametrize("ext", ALLOWED_FILE_TYPES)
async def test_each_type_rejected_when_not_allowed(world, ext):
    others = [t for t in ALLOWED_FILE_TYPES if t != ext]
    aid = await world.assignment(",".join(others))
    for send in (world.upload, world.teacher_upload):
        resp = await send(aid, f"main{ext}", content_for(ext))
        assert resp.status_code == 400
        assert resp.json()["detail"] == f"This assignment accepts only: {', '.join(others)}"
    assert await world.rows(aid) == []


async def test_uppercase_extension(world):
    aid = await world.assignment(".py")
    resp = await world.upload(aid, "Main.PY", b"x = 1\n")
    assert resp.status_code == 200, resp.text
    [row] = await world.rows(aid)
    assert (row.original_filename, row.file_type) == ("Main.PY", ".py")
    resp = await world.download(row.id)
    assert f'filename="{world.alice.id}_Main.PY"' in resp.headers["content-disposition"]


@pytest.mark.parametrize("name", ["file.py.exe", "file.ipynb.exe", "noextension", "py"])
async def test_wrong_final_extension(world, name):
    aid = await world.assignment(".py")
    resp = await world.upload(aid, name, b"x = 1\n")
    assert resp.status_code == 400


async def test_filename_is_sanitized_on_disk(world):
    aid = await world.assignment(".py")
    name = "../../my work (final);v2.py"
    resp = await world.upload(aid, name, b"x = 1\n")
    assert resp.status_code == 200, resp.text
    [row] = await world.rows(aid)
    assert row.original_filename == "my work (final);v2.py"
    saved = Path(row.file_path)
    assert saved.name == f"student_{world.alice.id}_my_work_final_v2.py"
    assert saved.parent.name == f"assignment_{aid}"


async def test_very_long_filename(world):
    aid = await world.assignment(".py")
    resp = await world.upload(aid, "a" * 400 + ".py", b"x = 1\n")
    assert resp.status_code == 200, resp.text
    [row] = await world.rows(aid)
    assert len(row.original_filename) == 255 and row.original_filename.endswith(".py")


@pytest.mark.parametrize("name, data, status, message", [
    ("a.py", b"", 400, "empty"),
    ("a.ipynb", b"", 400, "empty"),
    ("a.py", b"x\x00y", 400, "null bytes"),
    ("a.ipynb", b'{"a": "\x00"}', 400, "null bytes"),
    ("a.ipynb", b"{not json", 400, "not valid JSON"),
    ("a.ipynb", b"[" * 100_000, 400, "not valid JSON"),
    ("a.py", b"a" * (MB + 1), 413, "1 MB"),
    ("a.ipynb", b"a" * (10 * MB + 1), 413, "10 MB"),
], ids=["empty-py", "empty-ipynb", "null-py", "null-ipynb", "bad-json", "deep-json",
        "big-py", "big-ipynb"])
async def test_bad_content_rejected(world, name, data, status, message):
    aid = await world.assignment(".py,.ipynb")
    for send in (world.upload, world.teacher_upload):
        resp = await send(aid, name, data)
        assert resp.status_code == status, resp.text
        assert message in resp.json()["detail"]
    assert await world.rows(aid) == []


async def test_size_limits_are_per_kind_and_configurable(world, monkeypatch):
    aid = await world.assignment(".py,.ipynb")
    assert (await world.upload(aid, "a.py", b"a" * MB)).status_code == 200
    big_notebook = b'{"a": "' + b"a" * (2 * MB) + b'"}'
    assert (await world.upload(aid, "a.ipynb", big_notebook)).status_code == 200
    monkeypatch.setattr(get_settings(), "MAX_UPLOAD_MB_SOURCE", 2)
    assert (await world.upload(aid, "a.py", b"a" * (MB + 1))).status_code == 200


async def test_non_utf8_source_accepted(world):
    aid = await world.assignment(".c")
    data = "// café\nint main(){}\n".encode("latin-1")
    resp = await world.upload(aid, "a.c", data)
    assert resp.status_code == 200, resp.text
    [row] = await world.rows(aid)
    assert (await world.download(row.id)).content == data


async def test_teacher_upload(world):
    aid = await world.assignment(".java")
    resp = await world.teacher_upload(aid, "Main.java", b"class Main {}")
    assert resp.status_code == 200, resp.text
    [row] = await world.rows(aid)
    assert (row.student_id, row.original_filename, row.file_type) == (
        world.alice.id, "Main.java", ".java")
    resp = await world.teacher_upload(aid, "Main.java", b"class Main {}", as_user=world.bob)
    assert resp.status_code == 403


@pytest.mark.parametrize("sender", ["upload", "teacher_upload"])
@pytest.mark.parametrize("failure", ["returns_none", "raises"])
async def test_replacement_clears_old_file(world, monkeypatch, sender, failure):
    aid = await world.assignment(".py,.html")
    send = getattr(world, sender)

    async def cloud_ok(*args, **kwargs):
        return {"secure_url": "https://cloud.example/old.py", "public_id": "old"}

    async def cloud_fails(*args, **kwargs):
        if failure == "raises":
            raise RuntimeError("html not allowed")
        return None

    monkeypatch.setattr(main, "upload_file_to_cloudinary", cloud_ok)
    assert (await send(aid, "old.py", b"old")).status_code == 200
    [row] = await world.rows(aid)
    assert row.cloudinary_url == "https://cloud.example/old.py"
    async with AsyncSessionLocal() as session:
        session.add(Grade(submission_id=row.id, marks=1, max_marks=10, reasoning_text="r",
                          graded_at=datetime.now(timezone.utc)))
        await session.commit()

    monkeypatch.setattr(main, "upload_file_to_cloudinary", cloud_fails)
    assert (await send(aid, "new.html", b"<p>new</p>")).status_code == 200
    [row] = await world.rows(aid)
    assert row.cloudinary_url is None
    assert (row.original_filename, row.file_type) == ("new.html", ".html")
    assert (await world.download(row.id)).content == b"<p>new</p>"
    async with AsyncSessionLocal() as session:
        assert (await session.execute(
            select(Grade).where(Grade.submission_id == row.id))).first() is None


@pytest.mark.parametrize("ext, content_type", [
    (".ipynb", "application/x-ipynb+json"),
    (".py", "text/x-python"),
    (".java", "text/x-java-source"),
    (".cpp", "text/x-c++src"),
    (".c", "text/x-csrc"),
    (".js", "text/plain"),
    (".html", "text/plain"),
])
async def test_download_headers(world, ext, content_type):
    aid = await world.assignment(ext)
    await world.upload(aid, f"main{ext}", content_for(ext))
    [row] = await world.rows(aid)
    resp = await world.download(row.id)
    assert resp.status_code == 200
    assert resp.headers["content-type"].split(";")[0] == content_type
    assert resp.headers["content-disposition"] == f'attachment; filename="{world.alice.id}_main{ext}"'
    assert resp.headers["x-content-type-options"] == "nosniff"


async def test_zip_with_old_and_new_rows(world, tmp_path):
    aid = await world.assignment(".ipynb,.py")
    # A row from before original_filename and file_type existed.
    old = tmp_path / f"student_{world.bob.id}_lab.ipynb"
    old.write_bytes(NOTEBOOK)
    async with AsyncSessionLocal() as session:
        session.add(Submission(assignment_id=aid, student_id=world.bob.id, file_path=str(old)))
        await session.commit()
    assert (await world.upload(aid, "my solution.py", b"x = 1\n")).status_code == 200

    expected = {f"{world.bob.id}_lab.ipynb", f"{world.alice.id}_my solution.py"}
    resp = await world.client.get(
        f"/admin/assignments/{aid}/download-all", headers=headers(world.admin))
    assert resp.status_code == 200
    assert set(zipfile.ZipFile(io.BytesIO(resp.content)).namelist()) == expected

    for row in await world.rows(aid):
        resp = await world.download(row.id)
        assert resp.status_code == 200
        if row.student_id == world.bob.id:
            assert resp.headers["content-type"] == "application/x-ipynb+json"
            assert f'filename="{world.bob.id}_lab.ipynb"' in resp.headers["content-disposition"]


async def test_ipynb_assignment_unchanged(world):
    aid = await world.assignment()  # default: .ipynb only
    resp = await world.upload(aid, "my_lab.ipynb", NOTEBOOK)
    assert resp.status_code == 200, resp.text
    [row] = await world.rows(aid)
    assert Path(row.file_path).name == f"student_{world.alice.id}_my_lab.ipynb"
    resp = await world.download(row.id)
    assert resp.headers["content-type"] == "application/x-ipynb+json"
    assert f'filename="{world.alice.id}_my_lab.ipynb"' in resp.headers["content-disposition"]
    grades = await world.client.get("/students/me/grades", headers=headers(world.alice))
    assert [g["file_name"] for g in grades.json()] == ["my_lab.ipynb"]
