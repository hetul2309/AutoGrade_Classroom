"""Assignment.allowed_file_types: default value and schema validation."""

from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from app.models import Assignment, Submission
from app.schemas import (
    ALLOWED_FILE_TYPES,
    AssignmentCreateRequest,
    AssignmentResponse,
    AssignmentUpdateRequest,
)

BASE = {"title": "A", "description": "D", "deadline": datetime.now(timezone.utc)}


def test_default_value():
    assert AssignmentCreateRequest(**BASE).allowed_file_types == [".ipynb"]
    assert AssignmentUpdateRequest().allowed_file_types is None
    assert Assignment.__table__.c.allowed_file_types.default.arg == ".ipynb"


def test_all_supported_types_accepted():
    request = AssignmentCreateRequest(**BASE, allowed_file_types=list(ALLOWED_FILE_TYPES))
    assert request.allowed_file_types == list(ALLOWED_FILE_TYPES)


@pytest.mark.parametrize("value", [[], [".exe"], ["py"], [".PY"], [".py", ".py"]])
@pytest.mark.parametrize("schema", [AssignmentCreateRequest, AssignmentUpdateRequest])
def test_invalid_types_rejected(schema, value):
    with pytest.raises(ValidationError):
        schema(**BASE, allowed_file_types=value)


def test_response_splits_stored_string():
    response = AssignmentResponse(
        id=1, max_marks=10, created_at=BASE["deadline"], allowed_file_types=".py,.c", **BASE
    )
    assert response.allowed_file_types == [".py", ".c"]


def test_replacing_a_file_clears_the_old_name():
    submission = Submission(file_path="/u/student_1_a.ipynb", original_filename="a.ipynb")
    submission.file_path = "/u/student_1_a.ipynb"
    assert submission.original_filename == "a.ipynb"
    submission.file_path = "/u/student_1_b.ipynb"
    assert submission.original_filename is None
