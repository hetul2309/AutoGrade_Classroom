"""
uploads.py
----------
Validation and naming rules for single-file submissions.
Both upload endpoints and both download endpoints go through here.
"""

import json
import re
from dataclasses import dataclass

from fastapi import HTTPException, UploadFile

from app.config import get_settings
from app.schemas import parse_file_types

# Content-Type per extension. .html and .js are served as plain text so that a
# browser never runs a submitted file.
MEDIA_TYPES = {
    ".ipynb": "application/x-ipynb+json",
    ".py": "text/x-python",
    ".java": "text/x-java-source",
    ".cpp": "text/x-c++src",
    ".c": "text/x-csrc",
    ".js": "text/plain",
    ".html": "text/plain",
}

MAX_STEM_LENGTH = 100


@dataclass
class ValidatedUpload:
    original_filename: str  # the client's name, without any directory part
    stored_name: str        # safe to use as part of a path on disk
    file_type: str          # lowercase extension, e.g. ".py"
    data: bytes


def extension_of(filename: str) -> str:
    """Lowercase final extension including the dot, or "" if there is none."""
    _, dot, ext = filename.rpartition(".")
    return f".{ext.lower()}" if dot else ""


def _original_name(filename: str) -> str:
    """Drops directory parts and control characters; fits the database column."""
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable())
    if len(name) > 255:
        ext = extension_of(name)
        name = name[: 255 - len(ext)] + ext
    return name


def _stored_name(original: str, ext: str) -> str:
    stem = original[: -len(ext)]
    stem = re.sub(r"[^\w.\-]+", "_", stem)
    # Cap by bytes: most filesystems limit a name to 255 bytes, not characters.
    stem = stem.encode("utf-8")[:MAX_STEM_LENGTH].decode("utf-8", "ignore")
    return f"{stem}{ext}"


async def validate_upload(file: UploadFile, allowed_file_types: str) -> ValidatedUpload:
    """
    Checks an uploaded submission against the assignment's allowed types and
    returns its bytes. Raises HTTPException (400, or 413 if too large).
    """
    allowed = parse_file_types(allowed_file_types)
    original = _original_name(file.filename or "")
    ext = extension_of(original)
    if ext not in allowed:
        raise HTTPException(400, f"This assignment accepts only: {', '.join(allowed)}")

    settings = get_settings()
    max_mb = (
        settings.MAX_UPLOAD_MB_NOTEBOOK if ext == ".ipynb" else settings.MAX_UPLOAD_MB_SOURCE
    )
    limit = max_mb * 1024 * 1024
    data = await file.read(limit + 1)  # one extra byte reveals an oversized file
    if len(data) > limit:
        raise HTTPException(413, f"File is too large. The limit for {ext} files is {max_mb} MB.")
    if not data:
        raise HTTPException(400, "File is empty.")
    if b"\x00" in data:
        raise HTTPException(400, "File contains null bytes and does not look like a text file.")

    if ext == ".ipynb":
        try:
            json.loads(data.decode("utf-8-sig"))
        except (ValueError, RecursionError):
            raise HTTPException(400, "Invalid .ipynb file: it is not valid JSON.")
    # Source files need no encoding check: UTF-8 is preferred, but the lenient
    # fallback (Latin-1) accepts any bytes, so e.g. a Windows-1252 .c file passes.

    return ValidatedUpload(original, _stored_name(original, ext), ext, data)


def stored_display_name(file_path: str, assignment_id: int, student_id: int) -> str:
    """The file's name recovered from its stored path, for rows with no original_filename."""
    name = file_path.replace("\\", "/").rsplit("/", 1)[-1]
    for prefix in (f"assignment_{assignment_id}_{student_id}_", f"student_{student_id}_"):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def submission_name_and_type(submission) -> tuple[str, str]:
    """A submission's filename and extension, also for rows from before either was stored."""
    name = submission.original_filename or stored_display_name(
        submission.file_path, submission.assignment_id, submission.student_id
    )
    ext = submission.file_type or extension_of(name)
    if ext not in MEDIA_TYPES:
        ext = ".ipynb"  # rows from before file types existed are notebooks
    return name, ext


def download_name_and_type(submission) -> tuple[str, str]:
    """Download filename ("<student id>_<name>") and Content-Type for a submission."""
    name, ext = submission_name_and_type(submission)
    if extension_of(name) != ext:
        name += ext
    return f"{submission.student_id}_{name}", MEDIA_TYPES[ext]
