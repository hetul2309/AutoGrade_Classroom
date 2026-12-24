"""
schemas.py
----------
Pydantic data models and schemas for request validation and API responses.
"""

from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict, EmailStr, field_validator


# ── Submission File Types ─────────────────────────────────────────────────────

ALLOWED_FILE_TYPES = (".ipynb", ".py", ".java", ".cpp", ".c", ".js", ".html")


def parse_file_types(value: list[str] | str) -> list[str]:
    """
    Validates a list (or comma-separated string) of allowed submission extensions.
    Raises ValueError if it is empty or has an unknown or repeated entry.
    """
    if isinstance(value, str):
        value = [item.strip() for item in value.split(",") if item.strip()]
    if not isinstance(value, list) or not value:
        raise ValueError("Select at least one allowed file type.")
    unknown = [item for item in value if item not in ALLOWED_FILE_TYPES]
    if unknown:
        raise ValueError(
            f"Unsupported file type(s): {', '.join(map(str, unknown))}. "
            f"Allowed: {', '.join(ALLOWED_FILE_TYPES)}."
        )
    if len(set(value)) != len(value):
        raise ValueError("Allowed file types must not contain duplicates.")
    return value


# ── Auth & User Schemas ───────────────────────────────────────────────────────

class LoginRequest(BaseModel):
    email: str
    password: str


class GoogleAuthRequest(BaseModel):
    credential: str


class RegisterRequest(BaseModel):
    first_name: str
    last_name: str
    email: str
    student_id: str
    password: str
    confirm_password: str
    otp: Optional[str] = None  # checked only for the ADMIN_EMAIL address



class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    user_id: int
    name: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    student_id_str: Optional[str] = None
    email: str
    avatar_url: Optional[str] = None
    profile_completed: bool = True


class UserResponse(BaseModel):
    id: int
    name: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    student_id_str: Optional[str] = None
    email: str
    role: str
    avatar_url: Optional[str] = None
    profile_completed: bool = True
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str
    confirm_password: str


class UpdateProfileRequest(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    student_id_str: Optional[str] = None
    avatar_url: Optional[str] = None


class SendOtpRequest(BaseModel):
    email: str
    purpose: str = "signup"  # "signup" or "forgot_password"


class VerifyOtpRequest(BaseModel):
    email: str
    otp: str
    purpose: str = "signup"


class ResetPasswordRequest(BaseModel):
    email: str
    otp: str
    new_password: str
    confirm_password: str


# ── Class Schemas ─────────────────────────────────────────────────────────────

class ClassCreateRequest(BaseModel):
    name: str
    section: str = ""
    color: str = "linear-gradient(135deg, #4f46e5, #06b6d4)"


class ClassJoinRequest(BaseModel):
    code: str


class ClassResponse(BaseModel):
    id: int
    name: str
    section: str
    code: str
    color: str
    teacher_id: int
    teacher_name: str
    student_count: int = 0
    assignment_count: int = 0
    is_teacher: bool = False
    is_creator: bool = False
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ClassMemberResponse(BaseModel):
    student_id: int
    name: str
    email: str
    role: str
    enrolled_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TeacherInviteRequest(BaseModel):
    email: str


class InvitationActionRequest(BaseModel):
    action: str  # "accept" or "decline"


class TeacherInvitationResponse(BaseModel):
    id: int
    class_id: int
    class_name: str
    inviter_id: int
    inviter_name: str
    invitee_id: int
    invitee_email: str
    status: str
    created_at: datetime
    responded_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ClassTeacherMember(BaseModel):
    id: int
    name: str
    email: str
    role: str  # "owner" or "co_teacher"
    is_owner: bool
    avatar_url: Optional[str] = None
    added_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ClassStudentMember(BaseModel):
    id: int
    name: str
    email: str
    student_id_str: Optional[str] = None
    avatar_url: Optional[str] = None
    enrolled_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ClassPeopleResponse(BaseModel):
    class_id: int
    teachers: list[ClassTeacherMember]
    students: list[ClassStudentMember]
    is_owner: bool
    is_teacher: bool


class NotificationResponse(BaseModel):
    id: int
    user_id: int
    type: str
    title: str
    message: str
    is_read: bool
    invitation_id: Optional[int] = None
    class_id: Optional[int] = None
    invitation_status: Optional[str] = None
    class_name: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)



# ── Assignment Schemas ────────────────────────────────────────────────────────

class AssignmentCreateRequest(BaseModel):
    class_id: Optional[int] = None
    title: str
    description: str
    llm_prompt: Optional[str] = None
    rubric_text: Optional[str] = ""
    plagiarism_policy: Optional[str] = None
    max_marks: float = 100.0
    deadline: datetime
    allowed_file_types: list[str] = [".ipynb"]

    @field_validator("allowed_file_types")
    @classmethod
    def _check_file_types(cls, value: list[str]) -> list[str]:
        return parse_file_types(value)


class AssignmentUpdateRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    llm_prompt: Optional[str] = None
    rubric_text: Optional[str] = None
    plagiarism_policy: Optional[str] = None
    max_marks: Optional[float] = None
    deadline: Optional[datetime] = None
    results_published: Optional[bool] = None
    allowed_file_types: Optional[list[str]] = None

    @field_validator("allowed_file_types")
    @classmethod
    def _check_file_types(cls, value: Optional[list[str]]) -> Optional[list[str]]:
        return None if value is None else parse_file_types(value)


class AssignmentResponse(BaseModel):
    id: int
    class_id: Optional[int] = None
    title: str
    description: str
    llm_prompt: Optional[str] = None
    rubric_text: Optional[str] = ""
    plagiarism_policy: Optional[str] = None
    max_marks: float
    deadline: datetime
    results_published: bool = False
    attachment_name: Optional[str] = None
    has_attachment: bool = False
    cloudinary_url: Optional[str] = None
    created_at: datetime
    allowed_file_types: list[str] = [".ipynb"]

    model_config = ConfigDict(from_attributes=True)

    @field_validator("allowed_file_types", mode="before")
    @classmethod
    def _split_file_types(cls, value):
        # The database stores a comma-separated string.
        return value.split(",") if isinstance(value, str) else value


# ── Submission Schemas ────────────────────────────────────────────────────────

class SubmissionResponse(BaseModel):
    id: int
    student_id: int
    assignment_id: int
    file_path: str
    cloudinary_url: Optional[str] = None
    submitted_at: datetime
    status: str

    model_config = ConfigDict(from_attributes=True)


# ── Grade Schemas ─────────────────────────────────────────────────────────────

class StudentGradeView(BaseModel):
    """View model for a student looking at their own submission and grade."""
    submission_id: Optional[int] = None
    assignment_id: int
    assignment_title: str
    file_name: Optional[str] = None
    status: str
    marks: Optional[float] = None
    max_marks: Optional[float] = None
    reasoning_text: Optional[str] = None
    submitted_at: Optional[datetime] = None
    graded_at: Optional[datetime] = None


class AdminGradeItem(BaseModel):
    """Full view model for an admin inspecting assignment submissions and grades."""
    grade_id: Optional[int] = None
    submission_id: Optional[int] = None
    student_id: int
    student_id_str: Optional[str] = None
    student_name: str
    student_email: str
    assignment_id: int
    original_filename: Optional[str] = None  # both None when nothing was submitted
    file_type: Optional[str] = None
    # Other submissions of the same file type in this assignment. None where it does
    # not apply (nothing submitted, .html, or a response other than the grades list).
    compared_with: Optional[int] = None
    marks: Optional[float] = None
    max_marks: Optional[float] = None
    reasoning_text: Optional[str] = None
    flagged: bool = False
    flag_reason: Optional[str] = None
    flag_type: Optional[str] = None
    # Composed reasoning for rows with flag_type; None means show the stored text.
    display_reasoning: Optional[str] = None
    # Teacher only: none of these are in any student-facing schema.
    scan_status: str = "unscanned"
    scan_score: Optional[float] = None
    scan_detail: Optional[str] = None
    scanned_at: Optional[datetime] = None
    submission_status: str
    submitted_at: Optional[datetime] = None
    graded_at: Optional[datetime] = None
    manually_edited: bool = False
    edited_by_admin_id: Optional[int] = None
    edited_at: Optional[datetime] = None


class GradePatchRequest(BaseModel):
    """Payload for an admin manually editing a student's grade."""
    marks: Optional[float] = None
    reasoning_text: Optional[str] = None
    flagged: Optional[bool] = None
    flag_reason: Optional[str] = None


class TriggerGradingResponse(BaseModel):
    """Response returned when triggering the grading pipeline."""
    message: str
    assignment_id: int
    processed_count: int
    flagged_count: int
    model_config = ConfigDict(from_attributes=True)


# ── Admin Portal Schemas ──────────────────────────────────────────────────────

class AdminStatsResponse(BaseModel):
    total_users: int
    total_students: int
    total_admins: int = 0
    total_instructors: int
    total_classes: int
    total_assignments: int
    total_submissions: int
    total_graded: int


class AdminUserItem(BaseModel):
    id: int
    name: str
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    email: str
    student_id_str: Optional[str] = None
    role: str
    created_at: datetime
    enrolled_classes_count: int = 0
    teaching_classes_count: int = 0
    submissions_count: int = 0


class AdminUpdateUserRequest(BaseModel):
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    student_id_str: Optional[str] = None


class AdminClassItem(BaseModel):
    id: int
    name: str
    section: Optional[str] = None
    code: str
    color: str
    teacher_id: int
    teacher_name: str
    teacher_email: str
    student_count: int
    assignment_count: int
    created_at: datetime


class AdminSubmissionItem(BaseModel):
    id: int
    assignment_id: int
    assignment_title: str
    class_id: int
    class_name: str
    student_id: int
    student_name: str
    student_email: str
    file_name: str
    status: str
    marks: Optional[float] = None
    max_marks: Optional[float] = None
    flagged: bool = False
    submitted_at: datetime
    graded_at: Optional[datetime] = None
