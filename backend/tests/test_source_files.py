"""
Grading of single-file submissions (.py, .java, ... as well as .ipynb).
The LLM is always mocked. Like test_api.py, the database tests write to the
database named by DATABASE_URL.
"""

import logging
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app import grading
from app.auth import create_access_token
from app.config import get_settings
from app.database import AsyncSessionLocal, engine
from app.grading import GradeResult, _build_system_prompt, _build_user_prompt, _parse_grade_result
from app.main import app
from app.models import Assignment, Grade, Student, Submission, SubmissionStatus, UserRole
from app.notebook_processing import process_notebook
from app.pipeline import run_grading_pipeline, similarity_check_node
from app.submission_processing import process_submission, resolve_file_type

NOTEBOOK = Path(__file__).parent / "fixtures" / "lab1_normal.ipynb"

PY_SOURCE = """def bubble_sort(values):
    for i in range(len(values)):
        for j in range(len(values) - i - 1):
            if values[j] > values[j + 1]:
                values[j], values[j + 1] = values[j + 1], values[j]
    return values


print(bubble_sort([5, 2, 4, 1]))
"""


# ── Dispatcher ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ext, language", [
    (".py", "PYTHON"), (".java", "JAVA"), (".cpp", "C++"), (".c", "C"),
    (".js", "JAVASCRIPT"), (".html", "HTML"),
])
def test_source_file_is_one_labelled_code_cell(tmp_path, ext, language):
    path = tmp_path / f"main{ext}"
    path.write_bytes(b"line one\r\nline two\n")
    result = process_submission(path, ext)
    assert result.file_type == ext
    assert result.code_cells == [(1, "line one\nline two\n")]
    assert result.text.startswith(f"=== {language} SOURCE FILE SUBMISSION ===\n")
    assert "line one\nline two" in result.text
    assert "TRUNCATED" not in result.text


def test_notebook_output_is_unchanged():
    result = process_submission(NOTEBOOK, ".ipynb")
    original = process_notebook(NOTEBOOK)
    assert result.text == original.text
    assert result.code_cells == [
        (c.index, c.source) for c in original.processed_cells if c.cell_type == "code"
    ]


@pytest.mark.parametrize("path, expected", [
    ("a/main.PY", ".py"), ("a/lab.ipynb", ".ipynb"), ("a/no_extension", ".ipynb"),
    ("a/odd.txt", ".ipynb"),
])
def test_null_file_type_falls_back_to_extension(path, expected):
    assert resolve_file_type(None, path) == expected


def test_stored_type_wins_over_extension():
    assert resolve_file_type(".java", "a/main.py") == ".java"


def test_old_rows_are_read_by_extension(tmp_path):
    path = tmp_path / "main.py"
    path.write_text("x = 1\n")
    assert process_submission(path, None).file_type == ".py"
    notebook = tmp_path / "lab.ipynb"
    shutil.copy(NOTEBOOK, notebook)
    assert process_submission(notebook, None).text == process_notebook(NOTEBOOK).text


@pytest.mark.parametrize("data, expected", [
    ("// café".encode("latin-1"), "// café"),
    ("// हिंदी".encode("utf-8-sig"), "// हिंदी"),
])
def test_lenient_decode(tmp_path, data, expected):
    path = tmp_path / "main.c"
    path.write_bytes(data)
    assert process_submission(path, ".c").code_cells == [(1, expected)]


def test_truncation(tmp_path, monkeypatch):
    assert get_settings().MAX_SOURCE_CHARS == 60000
    monkeypatch.setattr(get_settings(), "MAX_SOURCE_CHARS", 10)
    path = tmp_path / "main.py"
    path.write_text("a" * 10 + "b" * 15)
    result = process_submission(path, ".py")
    assert result.code_cells == [(1, "a" * 10)]
    assert "TRUNCATED: this file has 25 characters. Only the first 10" in result.text
    assert "b" not in result.text.split("]", 1)[1].split("[TRUNCATED")[0]

    path.write_text("a" * 10)
    assert "TRUNCATED" not in process_submission(path, ".py").text


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        process_submission(tmp_path / "gone.py", ".py")


# ── Prompt and result parsing ────────────────────────────────────────────────

def test_prompt_for_source_file():
    prompt = _build_user_prompt("task", "rubric", "code", 10.0, None, file_type=".java")
    assert "Java source file" in prompt
    assert "no execution output" in prompt
    assert "do NOT deduct marks for missing output" in prompt
    assert "Similarity checking was not run" in prompt
    assert "notebook" not in prompt.lower()


@pytest.mark.parametrize("file_type", [None, ".ipynb"])
def test_prompt_for_notebook(file_type):
    prompt = _build_user_prompt("task", "rubric", "cells", 10.0, None, file_type=file_type)
    assert "Jupyter notebook" in prompt
    assert "No similarity flag detected" in prompt
    assert "no execution output" not in prompt


def test_system_prompt_is_type_neutral():
    assert "notebook" not in _build_system_prompt().lower()


@pytest.mark.parametrize("file_type, flagged", [(".py", False), (".ipynb", True), (None, True)])
def test_model_cannot_flag_source_files(file_type, flagged):
    result = _parse_grade_result(
        {"marks": 5, "reasoning": "r", "flagged": True, "flag_reason": "looks copied"},
        max_marks=10.0, model="m", usage=None, similarity_flag=None, file_type=file_type,
    )
    assert result.flagged is flagged
    assert result.flag_reason == ("looks copied" if flagged else None)


# ── Pipeline, recheck and ZIP ────────────────────────────────────────────────

@pytest_asyncio.fixture
async def world():
    """One admin, three students and one assignment, removed afterwards."""
    tag = uuid.uuid4().hex[:8]
    async with AsyncSessionLocal() as session:
        users = [
            Student(name=f"u{i}", email=f"u{i}_{tag}@course.edu", hashed_password="x",
                    role=UserRole.admin if i == 0 else UserRole.student)
            for i in range(4)
        ]
        assignment = Assignment(
            title="प्रयोगशाला कार्य", description="Sort a list.", rubric_text="Sorting: 100",
            max_marks=100.0, allowed_file_types=".ipynb,.py",
            deadline=datetime.now(timezone.utc),
        )
        session.add_all([*users, assignment])
        await session.commit()

    yield users[0], users[1:], assignment

    async with AsyncSessionLocal() as session:
        for model, ids in ((Assignment, [assignment.id]), (Student, [u.id for u in users])):
            for i in ids:
                if obj := await session.get(model, i):
                    await session.delete(obj)
            await session.commit()
    await engine.dispose()


async def add_submission(assignment, student, path, file_type) -> int:
    async with AsyncSessionLocal() as session:
        sub = Submission(assignment_id=assignment.id, student_id=student.id, file_path=str(path))
        session.add(sub)
        await session.flush()
        sub.file_type = file_type
        await session.commit()
        return sub.id


def mock_batch_client():
    """Grades every request it is sent with 80 marks. Requests are kept in .prompts."""
    client = MagicMock()
    client.prompts = {}
    client.messages.batches.create.side_effect = lambda requests: (
        client.prompts.update(
            {r["custom_id"]: r["params"]["messages"][0]["content"] for r in requests}
        )
        or MagicMock(id="batch_1", processing_status="ended")
    )

    def results(batch_id):
        items = []
        for cid in client.prompts:
            block = MagicMock(type="tool_use", input={
                "marks": 80, "max_marks": 100, "reasoning": "ok",
                "flagged": False, "flag_reason": None,
            })
            block.name = "submit_grade"
            message = MagicMock(content=[block])
            message.usage = MagicMock(input_tokens=1, output_tokens=1)
            item = MagicMock(custom_id=cid)
            item.result = MagicMock(type="succeeded", message=message)
            items.append(item)
        return items

    client.messages.batches.results.side_effect = results
    return client


async def test_mixed_batch_through_pipeline(world, tmp_path, caplog):
    _, students, assignment = world
    py_a = tmp_path / "a.py"
    py_a.write_text(PY_SOURCE)
    py_b = tmp_path / "b.py"
    py_b.write_text(PY_SOURCE)  # identical, but source files are not compared
    notebook_id = await add_submission(assignment, students[0], NOTEBOOK, ".ipynb")
    a_id = await add_submission(assignment, students[1], py_a, ".py")
    b_id = await add_submission(assignment, students[2], py_b, None)  # old-style row

    client = mock_batch_client()
    with caplog.at_level(logging.INFO, logger="app.pipeline"):
        state = await run_grading_pipeline(assignment.id, client=client, poll_interval_seconds=0)

    assert state["completed"], state.get("errors")
    assert "Jupyter notebook" in client.prompts[str(notebook_id)]
    assert "NOTEBOOK SUBMISSION" in client.prompts[str(notebook_id)]
    for sid in (a_id, b_id):
        assert "Python source file" in client.prompts[str(sid)]
        assert "def bubble_sort" in client.prompts[str(sid)]
    assert "Similarity check skipped for 2 non-notebook submission(s)" in caplog.text
    assert not any(s.get("similarity_flag") for s in state["submissions"])

    async with AsyncSessionLocal() as session:
        for sid in (notebook_id, a_id, b_id):
            assert (await session.get(Submission, sid)).status == SubmissionStatus.graded
            grade = (await session.execute(
                select(Grade).where(Grade.submission_id == sid))).scalar_one()
            assert (grade.marks, grade.flagged) == (80.0, False)


def similarity_item(student, sub_id, file_type):
    return {
        "submission_id": sub_id, "student_id": student, "file_path": f"main{file_type}",
        "file_type": file_type, "cleaned_text": PY_SOURCE, "code_cells": [(1, PY_SOURCE)],
        "similarity_flag": None,
    }


@pytest.mark.parametrize("file_type, flagged", [
    (".ipynb", True), (".py", False), (".java", False), (".c", False),
])
async def test_similarity_only_for_notebooks(file_type, flagged):
    subs = [similarity_item(-1, 1, file_type), similarity_item(-2, 2, file_type)]
    result = await similarity_check_node({"submissions": subs})
    assert [bool(s["similarity_flag"]) for s in result["submissions"]] == [flagged, flagged]
    await engine.dispose()


async def test_similarity_in_a_mixed_batch_flags_only_the_notebooks():
    subs = [
        similarity_item(-1, 1, ".ipynb"), similarity_item(-2, 2, ".ipynb"),
        similarity_item(-3, 3, ".py"),
    ]
    result = await similarity_check_node({"submissions": subs})
    assert [bool(s["similarity_flag"]) for s in result["submissions"]] == [True, True, False]
    await engine.dispose()


async def api(method, url, user):
    token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        return await c.request(method, url, headers={"Authorization": f"Bearer {token}"})


@pytest.mark.parametrize("file_type", [".py", None])
async def test_recheck_python_file(world, tmp_path, monkeypatch, file_type):
    admin, students, assignment = world
    path = tmp_path / "main.py"
    path.write_text(PY_SOURCE)
    sub_id = await add_submission(assignment, students[0], path, file_type)

    seen = {}

    def fake_grade(**kwargs):
        seen.update(kwargs)
        return GradeResult(marks=70, max_marks=100, reasoning="ok", flagged=False, flag_reason=None)

    monkeypatch.setattr(grading, "grade_submission", fake_grade)
    resp = await api("POST", f"/admin/submissions/{sub_id}/recheck", admin)

    assert resp.status_code == 200, resp.text
    assert (resp.json()["marks"], resp.json()["submission_status"]) == (70, "graded")
    assert seen["file_type"] == ".py"
    assert seen["notebook_text"].startswith("=== PYTHON SOURCE FILE SUBMISSION ===")
    assert "def bubble_sort" in seen["notebook_text"]


@pytest.mark.parametrize("title, filename", [
    ("प्रयोगशाला कार्य", "assignment_{id}_submissions.zip"),
    ("Lab 1 — प्रयोग", "Lab1_submissions.zip"),
    ('Lab "2"; final', "Lab2final_submissions.zip"),
])
async def test_zip_header_with_non_latin_title(world, tmp_path, title, filename):
    admin, students, assignment = world
    async with AsyncSessionLocal() as session:
        (await session.get(Assignment, assignment.id)).title = title
        await session.commit()
    path = tmp_path / "main.py"
    path.write_text(PY_SOURCE)
    await add_submission(assignment, students[0], path, ".py")

    resp = await api("GET", f"/admin/assignments/{assignment.id}/download-all", admin)

    assert resp.status_code == 200
    expected = filename.format(id=assignment.id)
    assert resp.headers["content-disposition"] == f'attachment; filename="{expected}"'
