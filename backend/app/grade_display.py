"""
grade_display.py
----------------
The stored flag texts and the reasoning shown for flagged grades.

Only grades with flag_type set are composed here. Grades stored before flag_type
existed have it NULL and are shown exactly as stored.
"""

from __future__ import annotations

from typing import Optional

SIMILARITY = "similarity"
ADVERSARIAL = "adversarial"

ADVERSARIAL_STATEMENT = (
    "This file was flagged by the automated security check because it appears to contain "
    "text meant to manipulate the AI grader. Marks are held at 0 until the instructor "
    "reviews it."
)


def similarity_sentence(partner_name: Optional[str]) -> str:
    """Names the partner only: no email, no student ID, no percentage."""
    name = (partner_name or "").strip() or "another student"
    return (
        f"this submission is highly similar to {name}'s submission and was flagged "
        "for instructor review."
    )


def adversarial_reason(similarity: Optional[str] = None) -> str:
    """flag_reason of an adversarial grade; a similarity sentence goes on a second line."""
    return f"{ADVERSARIAL_STATEMENT}\n{similarity}" if similarity else ADVERSARIAL_STATEMENT


def display_reasoning(grade) -> Optional[str]:
    """The text to show for a grade with flag_type set, else None (show it as stored)."""
    flag_type = getattr(grade, "flag_type", None)
    if flag_type == ADVERSARIAL:
        statement, _, similarity = (grade.flag_reason or ADVERSARIAL_STATEMENT).partition("\n")
        lines = [f"Adversarial Flag: {statement}"]
        if similarity:
            lines.append(f"Similarity Flag: {similarity}")
        return "\n".join(lines)
    if flag_type == SIMILARITY:
        lines = [f"Similarity Flag: {grade.flag_reason}"]
        # A notebook copy case awarded 0 stores the flag sentence as its reasoning.
        if grade.reasoning_text and grade.reasoning_text != grade.flag_reason:
            lines.append(grade.reasoning_text)
        return "\n".join(lines)
    return None
