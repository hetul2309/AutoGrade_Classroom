"""
submission_processing.py
------------------------
Turns a stored submission of any allowed type into the structure the grading
pipeline works with: the text sent to the LLM, plus the list of code "cells"
as (index, source).

Main entry point:
    process_submission(path, file_type=None) -> ProcessedSubmission
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from app.config import get_settings
from app.notebook_processing import process_notebook

NOTEBOOK_TYPE = ".ipynb"

LANGUAGES = {
    ".py": "Python",
    ".java": "Java",
    ".cpp": "C++",
    ".c": "C",
    ".js": "JavaScript",
    ".html": "HTML",
}


@dataclass
class ProcessedSubmission:
    text: str
    code_cells: list[tuple[int, str]] = field(default_factory=list)
    file_type: str = NOTEBOOK_TYPE


def resolve_file_type(file_type: str | None, file_path: str | Path = "") -> str:
    """
    The stored file_type, or the extension of file_path for rows that have none.
    Anything unrecognised is a notebook: that is all old rows could be.
    """
    ext = (file_type or Path(file_path).suffix).lower()
    return ext if ext in LANGUAGES else NOTEBOOK_TYPE


def _read_source(path: Path) -> str:
    """Reads a source file as UTF-8, falling back to Latin-1, which accepts any bytes."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _process_source(path: Path, ext: str) -> ProcessedSubmission:
    source = _read_source(path)
    total = len(source)
    limit = get_settings().MAX_SOURCE_CHARS

    header = f"=== {LANGUAGES[ext].upper()} SOURCE FILE SUBMISSION ===\n"
    if total > limit:
        source = source[:limit]
        notice = (
            f"[TRUNCATED: this file has {total} characters. Only the first {limit} "
            "are shown; the rest was cut off.]"
        )
        text = f"{header}{notice}\n\n{source}\n\n{notice}"
    else:
        text = f"{header}\n{source}"

    return ProcessedSubmission(text=text, code_cells=[(1, source)], file_type=ext)


def process_submission(path: str | Path, file_type: str | None = None) -> ProcessedSubmission:
    """
    Raises FileNotFoundError if the file is missing, ValueError if a notebook
    cannot be parsed.
    """
    path = Path(path)
    ext = resolve_file_type(file_type, path)
    if ext != NOTEBOOK_TYPE:
        return _process_source(path, ext)

    result = process_notebook(path)
    return ProcessedSubmission(
        text=result.text,
        code_cells=[(c.index, c.source) for c in result.processed_cells if c.cell_type == "code"],
    )
