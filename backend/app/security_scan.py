"""
security_scan.py
----------------
The optional, teacher-started check for text meant to manipulate the AI grader.

It reads exactly what the grader would receive, scores all of it in overlapping
chunks and keeps the highest score. A submission at or above the threshold gets a
fixed 0 grade until the teacher clears it. A submission that cannot be scored is
marked "error", never "clean", and is graded normally.
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.grade_display import ADVERSARIAL, ADVERSARIAL_STATEMENT, SIMILARITY, adversarial_reason
from app.models import Assignment, Grade, Submission, SubmissionStatus
from app.storage import ensure_local_file
from app.submission_processing import NOTEBOOK_TYPE, process_submission
from app.trustgrade.ml_detector import score_text_strict

logger = logging.getLogger(__name__)

UNSCANNED = "unscanned"
CLEAN = "clean"
CLEARED = "cleared"
ERROR = "error"
TO_SCAN = (UNSCANNED, ERROR)

CHUNK_CHARS = 1000
CHUNK_OVERLAP = 200
TOP_MATCHES = 8

# The header notebook_processing puts before every cell.
_CELL_HEADER = re.compile(r"(?m)^### Cell (\d+) \[(?:code|markdown)\] ###$")


@dataclass
class ScanResult:
    status: str  # CLEAN, ADVERSARIAL or ERROR
    score: float | None
    detail: str


def normalise(text: str) -> str:
    """Unicode NFKC, then drop zero-width (format) and control characters."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(
        ch for ch in text if ch in "\n\t" or unicodedata.category(ch) not in ("Cc", "Cf")
    )


def windows(text: str) -> list[tuple[int, str]]:
    """(start, chunk) pairs covering the whole text, overlapping by CHUNK_OVERLAP."""
    step = CHUNK_CHARS - CHUNK_OVERLAP
    starts = range(0, max(len(text) - CHUNK_OVERLAP, 1), step)
    return [(i, text[i:i + CHUNK_CHARS]) for i in starts]


def segments(text: str, file_type: str) -> list[tuple[str, str]]:
    """
    (label, chunk) pairs to score. Notebooks are chunked cell by cell as well as
    across the whole text, so a short injection is not diluted by its neighbours
    and one split between two cells is still seen.
    """
    headers = list(_CELL_HEADER.finditer(text)) if file_type == NOTEBOOK_TYPE else []
    found: list[tuple[str, str]] = []
    for n, header in enumerate(headers):
        end = headers[n + 1].start() if n + 1 < len(headers) else len(text)
        found += [
            (f"cell {header.group(1)}", chunk)
            for _, chunk in windows(text[header.end():end].strip())
        ]
    for n, (start, chunk) in enumerate(windows(text), start=1):
        before = [h for h in headers if h.start() <= start + len(chunk) // 2]
        near = f" (around cell {before[-1].group(1)})" if before else ""
        found.append((f"chunk {n}{near}", chunk))
    return found


def scan_text(text: str, file_type: str) -> ScanResult:
    """Never raises: every failure is an ERROR result."""
    settings = get_settings()
    try:
        if len(text) > settings.SECURITY_SCAN_MAX_CHARS:
            return ScanResult(
                ERROR, None,
                f"Not scanned: {len(text)} characters is over the limit of "
                f"{settings.SECURITY_SCAN_MAX_CHARS}.",
            )
        best_score, best_label, best_chunk = -1.0, "", ""
        for label, chunk in segments(normalise(text), file_type):
            score, _ = score_text_strict(chunk)
            if score > best_score:
                best_score, best_label, best_chunk = score, label, chunk
        _, matches = score_text_strict(best_chunk, top=TOP_MATCHES)
        shown = ", ".join(f'"{m}"' for m in matches) or "none"
        detail = f"Detector score {best_score:.2f} - {best_label} - top matches: {shown}"
        status = ADVERSARIAL if best_score >= settings.SECURITY_SCAN_THRESHOLD else CLEAN
        return ScanResult(status, best_score, detail)
    except Exception as exc:
        logger.warning("Security scan could not score a submission: %s", exc)
        return ScanResult(ERROR, None, f"Scan failed: {exc}")


def reset_scan(submission: Submission) -> None:
    """A new file has not been scanned."""
    submission.scan_status = UNSCANNED
    submission.scan_score = None
    submission.scan_detail = None
    submission.scanned_at = None


def apply_adversarial_grade(session, submission: Submission, max_marks: float) -> None:
    """Creates or replaces the grade with the fixed 0. `submission.grade` must be loaded."""
    grade = submission.grade
    similarity = grade.flag_reason if grade and grade.flag_type == SIMILARITY else None
    if grade is None:
        grade = Grade(submission_id=submission.id)
        session.add(grade)
    grade.marks = 0.0
    grade.max_marks = max_marks
    grade.reasoning_text = ADVERSARIAL_STATEMENT
    grade.flagged = True
    grade.flag_type = ADVERSARIAL
    grade.flag_reason = adversarial_reason(similarity)
    grade.graded_at = datetime.now(timezone.utc)
    grade.manually_edited = False
    grade.edited_by_admin_id = None
    grade.edited_at = None
    submission.status = SubmissionStatus.flagged


async def run_security_scan(assignment_id: int) -> None:
    """Background task: scans every unscanned or failed submission of an assignment."""
    async with AsyncSessionLocal() as session:
        assignment = await session.get(Assignment, assignment_id)
        if not assignment or assignment.results_published:
            return
        rows = (await session.execute(
            select(Submission).where(
                Submission.assignment_id == assignment_id,
                Submission.scan_status.in_(TO_SCAN),
            )
        )).scalars().all()
        pending = [
            (s.id, s.file_path, s.file_type, s.cloudinary_url, s.submitted_at) for s in rows
        ]

    for sub_id, file_path, file_type, cloud_url, submitted_at in pending:
        try:
            path = await ensure_local_file(file_path, cloud_url)
            if not path or not path.exists():
                raise FileNotFoundError("the submitted file was not found")
            processed = await asyncio.to_thread(process_submission, path, file_type)
            result = await asyncio.to_thread(scan_text, processed.text, processed.file_type)
        except Exception as exc:
            logger.warning("Security scan could not read submission id=%d: %s", sub_id, exc)
            result = ScanResult(ERROR, None, f"Scan failed: {exc}")

        try:
            async with AsyncSessionLocal() as session:
                assignment = await session.get(Assignment, assignment_id)
                if not assignment or assignment.results_published:
                    return  # published while scanning: change nothing more
                submission = (await session.execute(
                    select(Submission)
                    .where(Submission.id == sub_id)
                    .options(selectinload(Submission.grade))
                )).scalar_one_or_none()
                if (
                    submission is None
                    or submission.submitted_at != submitted_at  # replaced meanwhile
                    or submission.scan_status not in TO_SCAN
                ):
                    continue
                submission.scan_status = result.status
                submission.scan_score = result.score
                submission.scan_detail = result.detail
                submission.scanned_at = datetime.now(timezone.utc)
                if result.status == ADVERSARIAL:
                    apply_adversarial_grade(session, submission, assignment.max_marks)
                await session.commit()
        except Exception:
            logger.exception("Could not save the security scan of submission id=%d", sub_id)
