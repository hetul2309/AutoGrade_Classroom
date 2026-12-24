"""
main.py
-------
FastAPI backend application for the Automated Notebook Grading System.
Provides endpoints for:
- Authentication (JWT login, profile)
- Assignments inspection
- Student submission upload (with deadline checks and server-side student isolation)
- Student self-service grade retrieval (filtered strictly by authenticated user ID)
- Admin assignment grades dashboard
- Admin manual grade adjustments
- Admin pipeline trigger (invoking Phase 5's LangGraph batch grading)
"""

import asyncio
import io
import logging
import os
import shutil
import string
import secrets
import zipfile
from collections import Counter
logging.basicConfig(level=logging.INFO)
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from sqlalchemy import and_, delete, desc, func, or_, select, String, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload


from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from app.auth import (
    create_access_token,
    get_current_user,
    hash_password,
    require_admin,
    require_student,
    verify_password,
)
from contextlib import asynccontextmanager
from app.config import get_settings
from app.database import engine, Base, get_db
from app.models import (
    Assignment,
    Class,
    ClassEnrollment,
    ClassTeacher,
    Grade,
    InvitationStatus,
    Student,
    Submission,
    SubmissionStatus,
    TeacherInvitation,
    UserNotification,
    UserRole,
)
from app.grade_display import ADVERSARIAL, ADVERSARIAL_STATEMENT, SIMILARITY, display_reasoning
from app.pipeline import run_grading_pipeline
from app.security_scan import CLEARED, TO_SCAN, reset_scan, run_security_scan
from app.similarity import SOURCE_TYPES
from app.submission_processing import NOTEBOOK_TYPE, resolve_file_type
from app.storage import (
    delete_file_from_cloudinary,
    ensure_local_file,
    upload_file_to_cloudinary,
)
from app.email_service import generate_otp, send_otp_email, send_teacher_invitation_email, verify_stored_otp
from app.schemas import (
    AdminClassItem,
    AdminGradeItem,
    AdminStatsResponse,
    AdminSubmissionItem,
    AdminUpdateUserRequest,
    AdminUserItem,
    AssignmentCreateRequest,
    AssignmentResponse,
    ChangePasswordRequest,
    ClassCreateRequest,
    ClassJoinRequest,
    ClassMemberResponse,
    ClassPeopleResponse,
    ClassResponse,
    ClassStudentMember,
    ClassTeacherMember,
    GoogleAuthRequest,
    GradePatchRequest,
    InvitationActionRequest,
    LoginRequest,
    NotificationResponse,
    RegisterRequest,
    ResetPasswordRequest,
    SendOtpRequest,
    StudentGradeView,
    SubmissionResponse,
    TeacherInviteRequest,
    TeacherInvitationResponse,
    TokenResponse,
    TriggerGradingResponse,
    UpdateProfileRequest,
    UserResponse,
    VerifyOtpRequest,
    parse_file_types,
)
from app.uploads import (
    ValidatedUpload,
    download_name_and_type,
    stored_display_name,
    submission_name_and_type,
    validate_upload,
)




logger = logging.getLogger("app.main")
settings = get_settings()

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Automatically initialize database tables on startup
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("Database tables verified/created successfully.")
    except Exception as e:
        logger.warning("Database schema initialization notice: %s", e)
    yield

app = FastAPI(
    title="Notebook Grading System API",
    description="Automated grading and plagiarism detection system for machine learning lab assignments",
    version="0.1.0",
    lifespan=lifespan,
)

# ── CORS Middleware ───────────────────────────────────────────────────────────

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # configure specific domains in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)


# ── Health Check ──────────────────────────────────────────────────────────────

@app.get("/health", tags=["Health"])
async def health_check():
    return {"status": "healthy", "environment": settings.ENVIRONMENT}


@app.get("/trustgrade/status", tags=["TrustGrade"])
async def get_trustgrade_status(current_user: Student = Depends(get_current_user)):
    """The TrustGrade grader-side defences are always on."""
    return {"enabled": True}


# ── Authentication Helpers ────────────────────────────────────────────────────

def is_admin_email(email: Optional[str]) -> bool:
    if not email:
        return False
    configured_admin = (settings.ADMIN_EMAIL or os.getenv("ADMIN_EMAIL", "")).strip().lower()
    return bool(configured_admin and email.strip().lower() == configured_admin)


def get_admin_pass() -> str:
    """Returns the password required to log into the Admin portal."""
    return (
        settings.ADMIN_PASSWORD
        or os.getenv("ADMIN_PASSWORD", "")
        or settings.ADMIN_PASS
        or os.getenv("ADMIN_PASS", "")
    ).strip()


# ── Authentication Endpoints ──────────────────────────────────────────────────

@app.post("/auth/send-otp", tags=["Auth"])
async def send_otp(payload: SendOtpRequest, session: AsyncSession = Depends(get_db)):
    """
    Dispatches a 6-digit OTP to the requested email for signup or password recovery.
    Uses SMTP with the configured admin email (with development console fallback).
    """
    clean_email = payload.email.strip().lower()
    if payload.purpose == "forgot_password":
        stmt = select(Student).where(func.lower(Student.email) == clean_email)
        user = (await session.execute(stmt)).scalar_one_or_none()
        if not user:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"No account found with email '{clean_email}'.",
            )
    elif payload.purpose == "signup":
        stmt = select(Student).where(func.lower(Student.email) == clean_email)
        existing = (await session.execute(stmt)).scalar_one_or_none()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"An account with email '{clean_email}' already exists. Please log in.",
            )

    otp = generate_otp()
    sent, err_msg, _ = await send_otp_email(clean_email, otp, payload.purpose)
    if not sent:
        logger.error("Failed to send OTP email to %s: %s", clean_email, err_msg)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unable to send verification email: {err_msg or 'Email dispatch failed'}",
        )

    return {
        "message": f"Verification code sent to {clean_email}.",
        "email": clean_email,
        "dispatched_via_smtp": True,
    }


@app.post("/auth/verify-otp", tags=["Auth"])
async def verify_otp(payload: VerifyOtpRequest):
    """
    Validates a submitted OTP without consuming it immediately.
    """
    valid = verify_stored_otp(payload.email, payload.purpose, payload.otp, consume=False)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification code.",
        )
    return {"verified": True, "email": payload.email.strip().lower()}


@app.post("/auth/forgot-password/reset", tags=["Auth"])
async def reset_password(payload: ResetPasswordRequest, session: AsyncSession = Depends(get_db)):
    """
    Resets a user's password using a verified OTP.
    """
    if payload.new_password != payload.confirm_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passwords do not match.",
        )
    if len(payload.new_password) < 4:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 4 characters long.",
        )

    clean_email = payload.email.strip().lower()
    valid = verify_stored_otp(clean_email, "forgot_password", payload.otp, consume=True)
    if not valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired verification code.",
        )

    stmt = select(Student).where(func.lower(Student.email) == clean_email)
    user = (await session.execute(stmt)).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User account not found.")

    user.hashed_password = hash_password(payload.new_password)
    await session.commit()
    logger.info("Password successfully reset for user %s (%d)", user.email, user.id)
    return {"message": "Password has been successfully reset. You can now log in with your new password."}


@app.post("/auth/change-password", tags=["Auth"])
async def change_password(
    payload: ChangePasswordRequest,
    current_user: Student = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """
    Authenticated user changes their password by supplying old and new passwords.
    """
    if not verify_password(payload.old_password, current_user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Incorrect current password.",
        )
    if payload.new_password != payload.confirm_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New passwords do not match.",
        )
    if len(payload.new_password) < 4:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 4 characters long.",
        )

    current_user.hashed_password = hash_password(payload.new_password)
    await session.commit()
    logger.info("User %s (%d) changed password successfully", current_user.email, current_user.id)
    return {"message": "Password changed successfully."}


@app.put("/auth/profile", response_model=UserResponse, tags=["Auth"])
async def update_profile(
    payload: UpdateProfileRequest,
    current_user: Student = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """
    Updates the authenticated user's profile details (first name, last name, student ID, avatar).
    """
    if payload.first_name is not None:
        fn = payload.first_name.strip()
        if fn and fn[0].isdigit():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="First name cannot start with a number.",
            )
        current_user.first_name = fn

    if payload.last_name is not None:
        ln = payload.last_name.strip()
        if ln and ln[0].isdigit():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Last name cannot start with a number.",
            )
        current_user.last_name = ln

    if payload.student_id_str is not None:
        current_user.student_id_str = payload.student_id_str.strip()
    if payload.avatar_url is not None:
        current_user.avatar_url = payload.avatar_url.strip()

    full_name = f"{current_user.first_name or ''} {current_user.last_name or ''}".strip()
    if full_name:
        current_user.name = full_name
    current_user.profile_completed = True

    await session.commit()
    await session.refresh(current_user)
    return current_user


@app.post("/auth/profile/avatar", response_model=UserResponse, tags=["Auth"])
async def upload_avatar(
    file: UploadFile = File(...),
    current_user: Student = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
):
    """
    Uploads a user avatar photo, saving it locally and uploading to Cloudinary if available.
    """
    avatar_dir = Path("uploads/avatars")
    avatar_dir.mkdir(parents=True, exist_ok=True)
    clean_name = f"user_{current_user.id}_{Path(file.filename).name}"
    dest_path = avatar_dir / clean_name

    with open(dest_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    avatar_url = str(dest_path)
    try:
        cloud_res = await upload_file_to_cloudinary(
            dest_path,
            folder="autograde/avatars",
            resource_type="image",
        )
        if cloud_res and cloud_res.get("secure_url"):
            avatar_url = cloud_res.get("secure_url")
    except Exception as e:
        logger.warning("Cloudinary upload failed for avatar: %s", str(e))

    current_user.avatar_url = avatar_url
    await session.commit()
    await session.refresh(current_user)
    return current_user


@app.post("/auth/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED, tags=["Auth"])
@app.post("/auth/signup", response_model=TokenResponse, status_code=status.HTTP_201_CREATED, tags=["Auth"])
async def register(
    payload: RegisterRequest,
    session: AsyncSession = Depends(get_db),
):
    """
    Registers a new user (teacher, student, or admin) into the AutoGrade platform.
    Requires First Name, Last Name, Email, Student ID, Password, Confirm Password.
    """
    if payload.password != payload.confirm_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Passwords do not match.",
        )

    if len(payload.password) < 4:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 4 characters long.",
        )

    email_clean = payload.email.strip().lower()
    first_name_clean = payload.first_name.strip()
    last_name_clean = payload.last_name.strip()
    student_id_clean = payload.student_id.strip()
    full_name = f"{first_name_clean} {last_name_clean}".strip() or "Student"
    user_role = UserRole.admin if is_admin_email(email_clean) else UserRole.student

    # Check email uniqueness
    stmt = select(Student).where(func.lower(Student.email) == email_clean)
    existing_user = (await session.execute(stmt)).scalar_one_or_none()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An account with email '{email_clean}' already exists. Please log in.",
        )

    # The admin role needs proof that the caller reads this mailbox.
    if user_role == UserRole.admin and not verify_stored_otp(
        email_clean, "signup", payload.otp or "", consume=True
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or expired verification code.",
        )

    # Check if student_id is numeric and can be used as primary key id if available
    user_id = None
    if student_id_clean.isdigit():
        numeric_id = int(student_id_clean)
        id_check = (await session.execute(select(Student.id).where(Student.id == numeric_id))).scalar_one_or_none()
        if not id_check:
            user_id = numeric_id

    hashed_pw = hash_password(payload.password)

    new_user = Student(
        name=full_name,
        first_name=first_name_clean,
        last_name=last_name_clean,
        student_id_str=student_id_clean or ("ADMIN" if user_role == UserRole.admin else ""),
        email=email_clean,
        hashed_password=hashed_pw,
        role=user_role,
        profile_completed=True,
    )
    if user_id is not None:
        new_user.id = user_id

    session.add(new_user)
    await session.commit()
    await session.refresh(new_user)

    logger.info("New user registered: %s (%s, ID: %d, Role: %s)", new_user.name, new_user.email, new_user.id, new_user.role.value)

    access_token = create_access_token(
        data={"sub": str(new_user.id), "email": new_user.email, "role": new_user.role.value}
    )

    return TokenResponse(
        access_token=access_token,
        role=new_user.role.value,
        user_id=new_user.id,
        name=new_user.name,
        first_name=new_user.first_name,
        last_name=new_user.last_name,
        student_id_str=new_user.student_id_str,
        email=new_user.email,
        avatar_url=new_user.avatar_url,
        profile_completed=new_user.profile_completed,
    )


@app.post("/auth/login", response_model=TokenResponse, tags=["Auth"])
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db),
):
    """
    Authenticates a student or admin user with email and password.
    Returns a JWT access token containing the user's role and ID.
    """
    email_clean = payload.email.strip().lower()
    admin_pass = get_admin_pass()
    is_admin = is_admin_email(email_clean)

    stmt = select(Student).where(func.lower(Student.email) == email_clean)
    res = await session.execute(stmt)
    user = res.scalar_one_or_none()

    if is_admin:
        # Check against configured admin password or DB password. Only the
        # configured password can create the admin or promote an account.
        used_admin_pass = bool(admin_pass) and payload.password == admin_pass
        if not used_admin_pass and not (
            user and verify_password(payload.password, user.hashed_password)
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

        if not user:
            # Auto-provision the admin account
            user = Student(
                name="Admin User",
                first_name="Admin",
                last_name="User",
                student_id_str="ADMIN",
                email=email_clean,
                hashed_password=hash_password(payload.password),
                role=UserRole.admin,
                profile_completed=True,
            )
            session.add(user)
            await session.commit()
            await session.refresh(user)
            logger.info("Admin user created automatically on login: %s (ID: %d)", user.email, user.id)
        elif user.role != UserRole.admin and used_admin_pass:
            user.role = UserRole.admin
            # Drop the old password: whoever set it was never verified.
            user.hashed_password = hash_password(payload.password)
            await session.commit()
            await session.refresh(user)
    else:
        if not user or not verify_password(payload.password, user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Incorrect email or password",
                headers={"WWW-Authenticate": "Bearer"},
            )

    access_token = create_access_token(
        data={"sub": str(user.id), "email": user.email, "role": user.role.value}
    )

    return TokenResponse(
        access_token=access_token,
        role=user.role.value,
        user_id=user.id,
        name=user.name,
        first_name=user.first_name,
        last_name=user.last_name,
        student_id_str=user.student_id_str,
        email=user.email,
        avatar_url=user.avatar_url,
        profile_completed=user.profile_completed,
    )


@app.post("/auth/google", response_model=TokenResponse, tags=["Auth"])
async def google_auth(
    payload: GoogleAuthRequest,
    session: AsyncSession = Depends(get_db),
):
    """
    Authenticates a user via Google Sign-In ID token.
    If the email matches the configured admin email, sets the role to admin,
    provided GOOGLE_CLIENT_ID is configured (so the token was issued to this app).
    That email is rejected unless Google says it is verified.
    Otherwise, registers them as a student.
    Marks profile_completed = False for new users missing student ID so they can set it.
    """
    token_str = payload.credential.strip()
    if not token_str:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing Google credential token",
        )

    try:
        client_id = settings.GOOGLE_CLIENT_ID or os.getenv("GOOGLE_CLIENT_ID") or None
        id_info = id_token.verify_oauth2_token(
            token_str,
            google_requests.Request(),
            audience=client_id if client_id else None,
        )
    except Exception as e:
        logger.warning("Google token verification failed: %s", str(e))
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid Google token: {str(e)}",
        )

    email = id_info.get("email", "").strip().lower()
    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google account did not provide a verified email",
        )

    name = id_info.get("name", "").strip() or email.split("@")[0]
    first_name = id_info.get("given_name", "").strip() or name
    last_name = id_info.get("family_name", "").strip() or ""
    picture = id_info.get("picture", None)
    is_admin = is_admin_email(email)
    if is_admin and id_info.get("email_verified") not in (True, "true"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google account did not provide a verified email",
        )
    # Without a client ID, a token issued to any other app would be accepted.
    grant_admin = is_admin and bool(client_id)

    # Detect student ID from email (e.g. 202401045@...) or numeric identifier
    email_user = email.split("@")[0] if "@" in email else ""
    detected_student_id = ""
    if email_user.isdigit():
        detected_student_id = email_user
    elif first_name.isdigit():
        detected_student_id = first_name

    # If first_name starts with a number, do not use it as the name
    if first_name and first_name[0].isdigit():
        first_name = ""
    if last_name and last_name[0].isdigit():
        last_name = ""
    if name and name[0].isdigit():
        name = ""

    # Check if user already exists
    stmt = select(Student).where(func.lower(Student.email) == email)
    user = (await session.execute(stmt)).scalar_one_or_none()

    if not user:
        random_pw = secrets.token_urlsafe(16)
        user = Student(
            name=name,
            first_name=first_name,
            last_name=last_name,
            student_id_str="ADMIN" if grant_admin else detected_student_id,
            email=email,
            hashed_password=hash_password(random_pw),
            role=UserRole.admin if grant_admin else UserRole.student,
            avatar_url=picture,
            profile_completed=True if grant_admin else False,  # Prompt student to add student ID
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        logger.info("New user registered via Google: %s (%s, ID: %d, Role: %s)", user.name, user.email, user.id, user.role.value)
    else:
        if grant_admin and user.role != UserRole.admin:
            user.role = UserRole.admin
            # Drop the old password: whoever set it was never verified.
            user.hashed_password = hash_password(secrets.token_urlsafe(16))
            await session.commit()
            await session.refresh(user)
            logger.info("Promoted user %s to admin role upon Google sign-in", user.email)

    access_token = create_access_token(
        data={"sub": str(user.id), "email": user.email, "role": user.role.value}
    )

    return TokenResponse(
        access_token=access_token,
        role=user.role.value,
        user_id=user.id,
        name=user.name,
        first_name=user.first_name,
        last_name=user.last_name,
        student_id_str=user.student_id_str,
        email=user.email,
        avatar_url=user.avatar_url,
        profile_completed=user.profile_completed,
    )


@app.get("/auth/me", response_model=UserResponse, tags=["Auth"])
async def get_my_profile(current_user: Student = Depends(get_current_user)):
    """Returns the profile of the currently authenticated user."""
    return current_user


# ── Assignment Helper ─────────────────────────────────────────────────────────

def format_assignment_response(a: Assignment, *, include_private: bool) -> AssignmentResponse:
    """include_private must be True only for the class's teachers and admins."""
    has_att = bool((a.attachment_path and os.path.exists(a.attachment_path)) or a.cloudinary_url)
    return AssignmentResponse(
        id=a.id,
        class_id=a.class_id,
        title=a.title,
        description=a.description,
        llm_prompt=a.llm_prompt if include_private else None,
        rubric_text=a.rubric_text if include_private else "",
        plagiarism_policy=a.plagiarism_policy if include_private else None,
        max_marks=a.max_marks,
        deadline=a.deadline,
        results_published=a.results_published,
        attachment_name=a.attachment_name,
        has_attachment=has_att,
        cloudinary_url=a.cloudinary_url,
        created_at=a.created_at,
        allowed_file_types=a.allowed_file_types,
    )


def submission_file_fields(submission: Submission) -> dict:
    """The file name and type shown in AdminGradeItem."""
    name, ext = submission_name_and_type(submission)
    return {"original_filename": name, "file_type": ext}


def flag_and_scan_fields(submission: Submission, grade: Optional[Grade]) -> dict:
    """The flag type, composed reasoning and scan results shown in AdminGradeItem."""
    return {
        "flag_type": grade.flag_type if grade else None,
        "display_reasoning": display_reasoning(grade),
        "scan_status": submission.scan_status,
        "scan_score": submission.scan_score,
        "scan_detail": submission.scan_detail,
        "scanned_at": submission.scanned_at,
    }


def require_unpublished(assignment: Assignment) -> None:
    """Published results must not change."""
    if assignment.results_published:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Results for this assignment are published. Unpublish them before "
                   "scanning, grading or clearing flags.",
        )


def same_type_peer_counts(submissions) -> dict[int, Optional[int]]:
    """
    For each submission id, how many other submissions in the list have the same file
    type, typed as the similarity check types them. None for types it never compares.
    """
    types = {s.id: resolve_file_type(s.file_type, s.file_path) for s in submissions}
    totals = Counter(types.values())
    return {
        sid: totals[t] - 1 if t == NOTEBOOK_TYPE or t in SOURCE_TYPES else None
        for sid, t in types.items()
    }


def parse_file_types_or_422(value) -> str:
    """Validates allowed_file_types from a request and returns the stored form."""
    try:
        return ",".join(parse_file_types(value))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))



# ── Classes Endpoints (Google Classroom Clone) ────────────────────────────────

async def is_user_teacher_or_admin(class_id: int, user: Student, session: AsyncSession) -> bool:
    """Returns True if the user is the class creator, a co-teacher, or an admin."""
    if user.role == UserRole.admin:
        return True
    target_class = await session.get(Class, class_id)
    if not target_class:
        return False
    if target_class.teacher_id == user.id:
        return True
    co_teacher = await session.execute(
        select(ClassTeacher.id).where(
            and_(
                ClassTeacher.class_id == class_id,
                ClassTeacher.teacher_id == user.id,
            )
        )
    )
    return co_teacher.scalar_one_or_none() is not None


@app.get("/classes", response_model=List[ClassResponse], tags=["Classes"])
async def list_classes(
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Lists classes for the authenticated user.
    Isolation rule:
    A user can see classes that they created, are a co-teacher in, OR are enrolled in.
    """
    enrolled_class_ids_subquery = (
        select(ClassEnrollment.class_id)
        .where(ClassEnrollment.student_id == current_user.id)
        .scalar_subquery()
    )

    co_taught_class_ids_subquery = (
        select(ClassTeacher.class_id)
        .where(ClassTeacher.teacher_id == current_user.id)
        .scalar_subquery()
    )

    stmt = (
        select(Class)
        .where(
            or_(
                Class.teacher_id == current_user.id,
                Class.id.in_(co_taught_class_ids_subquery),
                Class.id.in_(enrolled_class_ids_subquery),
            )
        )
        .order_by(Class.created_at.desc())
    )

    res = await session.execute(stmt)
    classes = res.scalars().all()

    co_taught_res = await session.execute(
        select(ClassTeacher.class_id).where(ClassTeacher.teacher_id == current_user.id)
    )
    co_taught_set = set(co_taught_res.scalars().all())

    class_responses = []
    for c in classes:
        teacher = await session.get(Student, c.teacher_id)
        teacher_name = teacher.name if teacher else "Faculty"

        s_count_res = await session.execute(
            select(func.count(ClassEnrollment.id)).where(ClassEnrollment.class_id == c.id)
        )
        student_count = s_count_res.scalar() or 0

        a_count_res = await session.execute(
            select(func.count(Assignment.id)).where(Assignment.class_id == c.id)
        )
        assignment_count = a_count_res.scalar() or 0

        is_creator = (c.teacher_id == current_user.id)
        is_teacher = is_creator or (c.id in co_taught_set)

        class_responses.append(
            ClassResponse(
                id=c.id,
                name=c.name,
                section=c.section,
                code=c.code,
                color=c.color,
                teacher_id=c.teacher_id,
                teacher_name=teacher_name,
                student_count=student_count,
                assignment_count=assignment_count,
                is_teacher=is_teacher,
                is_creator=is_creator,
                created_at=c.created_at,
            )
        )

    return class_responses


@app.post("/classes", response_model=ClassResponse, status_code=status.HTTP_201_CREATED, tags=["Classes"])
async def create_class(
    payload: ClassCreateRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Creates a new class with an auto-generated unique 6-character code."""
    charset = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    for _ in range(10):
        candidate_code = "".join(secrets.choice(charset) for _ in range(6))
        exists_res = await session.execute(select(Class.id).where(Class.code == candidate_code))
        if not exists_res.scalar_one_or_none():
            break
    else:
        candidate_code = secrets.token_hex(3).upper()

    new_class = Class(
        name=payload.name,
        section=payload.section,
        code=candidate_code,
        color=payload.color,
        teacher_id=current_user.id,
    )
    session.add(new_class)
    await session.commit()
    await session.refresh(new_class)

    return ClassResponse(
        id=new_class.id,
        name=new_class.name,
        section=new_class.section,
        code=new_class.code,
        color=new_class.color,
        teacher_id=new_class.teacher_id,
        teacher_name=current_user.name,
        student_count=0,
        assignment_count=0,
        is_teacher=True,
        is_creator=True,
        created_at=new_class.created_at,
    )


@app.post("/classes/join", response_model=ClassResponse, tags=["Classes"])
async def join_class(
    payload: ClassJoinRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Student joins a class using a 6-character class code."""
    cleaned_code = payload.code.strip().upper()
    res = await session.execute(select(Class).where(Class.code == cleaned_code))
    target_class = res.scalar_one_or_none()

    if not target_class:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No class found with code '{cleaned_code}'. Please verify the code with your instructor.",
        )

    # Mutual Exclusivity: Teachers (creator or co-teacher) cannot enroll as students
    if target_class.teacher_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are the creator of this class and cannot enroll as a student.",
        )

    co_teacher = await session.execute(
        select(ClassTeacher.id).where(
            and_(
                ClassTeacher.class_id == target_class.id,
                ClassTeacher.teacher_id == current_user.id,
            )
        )
    )
    if co_teacher.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are a teacher of this class and cannot enroll as a student.",
        )

    # Check if already enrolled
    enrolled_res = await session.execute(
        select(ClassEnrollment).where(
            and_(
                ClassEnrollment.class_id == target_class.id,
                ClassEnrollment.student_id == current_user.id,
            )
        )
    )
    if not enrolled_res.scalar_one_or_none():
        enrollment = ClassEnrollment(class_id=target_class.id, student_id=current_user.id)
        session.add(enrollment)
        await session.commit()

    teacher = await session.get(Student, target_class.teacher_id)
    teacher_name = teacher.name if teacher else "Faculty"

    s_count_res = await session.execute(
        select(func.count(ClassEnrollment.id)).where(ClassEnrollment.class_id == target_class.id)
    )
    student_count = s_count_res.scalar() or 0

    a_count_res = await session.execute(
        select(func.count(Assignment.id)).where(Assignment.class_id == target_class.id)
    )
    assignment_count = a_count_res.scalar() or 0

    return ClassResponse(
        id=target_class.id,
        name=target_class.name,
        section=target_class.section,
        code=target_class.code,
        color=target_class.color,
        teacher_id=target_class.teacher_id,
        teacher_name=teacher_name,
        student_count=student_count,
        assignment_count=assignment_count,
        is_teacher=False,
        is_creator=False,
        created_at=target_class.created_at,
    )


async def get_accessible_class(class_id: int, user: Student, session: AsyncSession) -> Class:
    """
    Verifies that the user is either the creator, a co-teacher, or an enrolled student.
    Rejects unauthorized access with 403 Forbidden.
    """
    target_class = await session.get(Class, class_id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")

    if target_class.teacher_id == user.id:
        return target_class

    co_teacher = await session.execute(
        select(ClassTeacher.id).where(
            and_(
                ClassTeacher.class_id == class_id,
                ClassTeacher.teacher_id == user.id,
            )
        )
    )
    if co_teacher.scalar_one_or_none():
        return target_class

    enrolled = await session.execute(
        select(ClassEnrollment.id).where(
            and_(
                ClassEnrollment.class_id == class_id,
                ClassEnrollment.student_id == user.id,
            )
        )
    )
    if not enrolled.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. You are neither an instructor nor an enrolled student in this class.",
        )
    return target_class


@app.get("/classes/{id}", response_model=ClassResponse, tags=["Classes"])
async def get_class(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    target_class = await get_accessible_class(id, current_user, session)

    teacher = await session.get(Student, target_class.teacher_id)
    teacher_name = teacher.name if teacher else "Faculty"

    s_count = (
        await session.execute(
            select(func.count(ClassEnrollment.id)).where(ClassEnrollment.class_id == id)
        )
    ).scalar() or 0

    a_count = (
        await session.execute(
            select(func.count(Assignment.id)).where(Assignment.class_id == id)
        )
    ).scalar() or 0

    is_creator = (target_class.teacher_id == current_user.id)
    is_teacher = is_creator or (
        await is_user_teacher_or_admin(id, current_user, session)
    )

    return ClassResponse(
        id=target_class.id,
        name=target_class.name,
        section=target_class.section,
        code=target_class.code,
        color=target_class.color,
        teacher_id=target_class.teacher_id,
        teacher_name=teacher_name,
        student_count=s_count,
        assignment_count=a_count,
        is_teacher=is_teacher,
        is_creator=is_creator,
        created_at=target_class.created_at,
    )




@app.get("/classes/{id}/assignments", response_model=List[AssignmentResponse], tags=["Classes"])
async def list_class_assignments(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Lists all assignments belonging to a specific class for authorized members."""
    target_class = await get_accessible_class(id, current_user, session)

    stmt = (
        select(Assignment)
        .where(Assignment.class_id == id)
        .order_by(Assignment.created_at.desc())
    )
    res = await session.execute(stmt)
    is_instructor_or_admin = await is_user_teacher_or_admin(id, current_user, session)
    return [format_assignment_response(a, include_private=is_instructor_or_admin) for a in res.scalars().all()]


@app.post(
    "/classes/{id}/assignments",
    response_model=AssignmentResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Classes"],
)
async def create_class_assignment(
    id: int,
    title: str = Form(...),
    description: str = Form(...),
    llm_prompt: Optional[str] = Form(None),
    rubric_text: Optional[str] = Form(""),
    plagiarism_policy: Optional[str] = Form(None),
    max_marks: float = Form(100.0),
    deadline: str = Form(...),
    allowed_file_types: Optional[str] = Form(None),
    attachment: Optional[UploadFile] = File(None),
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher creates an assignment inside a class.
    Only asks for student-facing description and basics.
    LLM prompt and rubrics can be defined in the Notebook Evaluation & Grading section.
    """
    target_class = await session.get(Class, id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")
    if not await is_user_teacher_or_admin(id, current_user, session):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers of this class can publish assignments.",
        )
    try:
        deadline_dt = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid deadline format. Please provide a valid ISO 8601 string.",
        )

    file_types = (
        ".ipynb" if allowed_file_types is None else parse_file_types_or_422(allowed_file_types)
    )

    assignment = Assignment(
        allowed_file_types=file_types,
        class_id=id,
        title=title,
        description=description,
        llm_prompt=llm_prompt or description,
        rubric_text=rubric_text or "",
        plagiarism_policy=plagiarism_policy,
        max_marks=max_marks,
        deadline=deadline_dt,
    )
    session.add(assignment)
    await session.commit()
    await session.refresh(assignment)

    if attachment and attachment.filename:
        handout_dir = Path("uploads/handouts") / f"assignment_{assignment.id}"
        handout_dir.mkdir(parents=True, exist_ok=True)
        safe_name = os.path.basename(attachment.filename)
        dest_path = handout_dir / safe_name
        with open(dest_path, "wb") as f:
            shutil.copyfileobj(attachment.file, f)
        assignment.attachment_path = str(dest_path)
        assignment.attachment_name = safe_name

        # Upload attachment to Cloudinary if configured
        try:
            cloud_res = await upload_file_to_cloudinary(
                dest_path,
                folder=f"autograde/assignments/assignment_{assignment.id}",
                resource_type="auto",
            )
            if cloud_res:
                assignment.cloudinary_url = cloud_res.get("secure_url")
                assignment.cloudinary_public_id = cloud_res.get("public_id")
        except Exception as err:
            logger.warning("Cloudinary upload failed for assignment %d attachment: %s", assignment.id, err)

        await session.commit()
        await session.refresh(assignment)

    logger.info(
        "Teacher %s created assignment id=%d in class id=%d (attachment=%s, cloudinary=%s)",
        current_user.name, assignment.id, id, bool(assignment.attachment_path), bool(assignment.cloudinary_url)
    )
    return format_assignment_response(assignment, include_private=True)


@app.patch("/assignments/{id}", response_model=AssignmentResponse, tags=["Assignments"])
@app.put("/assignments/{id}", response_model=AssignmentResponse, tags=["Assignments"])
async def update_assignment(
    id: int,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher updates an assignment:
    - Extend or change the deadline
    - Update instructions given to students (description)
    - Update private prompt given specifically to LLM (llm_prompt)
    - Update prompt / criteria given to LLM (rubric_text)
    - Update plagiarism & cheating policy (plagiarism_policy)
    - Update max marks
    - Optionally upload a new / replacement PDF handout
    Supports both JSON payloads and multipart/form-data.
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only teachers of this class can edit its assignments.",
            )
    elif current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only admins can edit this assignment.",
        )

    content_type = request.headers.get("content-type", "").lower()

    if "multipart/form-data" in content_type:
        form = await request.form()
        title = form.get("title")
        description = form.get("description")
        llm_prompt = form.get("llm_prompt")
        rubric_text = form.get("rubric_text")
        plagiarism_policy = form.get("plagiarism_policy")
        max_marks = form.get("max_marks")
        deadline = form.get("deadline")
        attachment = form.get("attachment")
        allowed_file_types = form.get("allowed_file_types")

        if allowed_file_types is not None:
            assignment.allowed_file_types = parse_file_types_or_422(str(allowed_file_types))
        if title is not None and str(title).strip():
            assignment.title = str(title).strip()
        if description is not None:
            assignment.description = str(description).strip()
        if llm_prompt is not None:
            assignment.llm_prompt = str(llm_prompt).strip()
        if rubric_text is not None:
            assignment.rubric_text = str(rubric_text).strip()
        if plagiarism_policy is not None:
            assignment.plagiarism_policy = str(plagiarism_policy).strip()
        if max_marks is not None and str(max_marks).strip():
            try:
                assignment.max_marks = float(max_marks)
            except ValueError:
                pass
        if deadline is not None and str(deadline).strip():
            try:
                assignment.deadline = datetime.fromisoformat(str(deadline).replace("Z", "+00:00"))
            except Exception:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid deadline format. Please provide a valid ISO 8601 string.",
                )
        if attachment and hasattr(attachment, "filename") and attachment.filename:
            handout_dir = Path("uploads/handouts") / f"assignment_{assignment.id}"
            handout_dir.mkdir(parents=True, exist_ok=True)
            safe_name = os.path.basename(attachment.filename)
            dest_path = handout_dir / safe_name
            with open(dest_path, "wb") as f:
                shutil.copyfileobj(attachment.file, f)
            assignment.attachment_path = str(dest_path)
            assignment.attachment_name = safe_name

            # Upload updated attachment to Cloudinary
            try:
                cloud_res = await upload_file_to_cloudinary(
                    dest_path,
                    folder=f"autograde/assignments/assignment_{assignment.id}",
                    resource_type="auto",
                )
                if cloud_res:
                    assignment.cloudinary_url = cloud_res.get("secure_url")
                    assignment.cloudinary_public_id = cloud_res.get("public_id")
            except Exception as err:
                logger.warning("Cloudinary upload failed for updated assignment %d attachment: %s", assignment.id, err)
    else:
        # JSON Payload
        try:
            body = await request.json()
        except Exception:
            body = {}

        if body.get("allowed_file_types") is not None:
            assignment.allowed_file_types = parse_file_types_or_422(body["allowed_file_types"])
        if "title" in body and body["title"] and str(body["title"]).strip():
            assignment.title = str(body["title"]).strip()
        if "description" in body and body["description"] is not None:
            assignment.description = str(body["description"]).strip()
        if "llm_prompt" in body and body["llm_prompt"] is not None:
            assignment.llm_prompt = str(body["llm_prompt"]).strip()
        if "rubric_text" in body and body["rubric_text"] is not None:
            assignment.rubric_text = str(body["rubric_text"]).strip()
        if "plagiarism_policy" in body and body["plagiarism_policy"] is not None:
            assignment.plagiarism_policy = str(body["plagiarism_policy"]).strip()
        if "max_marks" in body and body["max_marks"] is not None:
            try:
                assignment.max_marks = float(body["max_marks"])
            except ValueError:
                pass
        if "deadline" in body and body["deadline"]:
            try:
                assignment.deadline = datetime.fromisoformat(str(body["deadline"]).replace("Z", "+00:00"))
            except Exception:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid deadline format. Please provide a valid ISO 8601 string.",
                )

    await session.commit()
    await session.refresh(assignment)
    logger.info(
        "User %s updated assignment id=%d (%s): desc_len=%d, llm_prompt_len=%d, rubric_len=%d, plag_len=%d",
        current_user.name, assignment.id, assignment.title,
        len(assignment.description or ""), len(assignment.llm_prompt or ""),
        len(assignment.rubric_text or ""), len(assignment.plagiarism_policy or "")
    )
    return format_assignment_response(assignment, include_private=True)


@app.get("/assignments/{id}/attachment", tags=["Assignments"])
async def download_assignment_attachment(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Downloads the TA's uploaded PDF or document handout for an assignment."""
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found.")

    local_path = None
    if assignment.attachment_path or assignment.cloudinary_url:
        fallback_path = assignment.attachment_path or f"uploads/handouts/assignment_{id}/{assignment.attachment_name or 'handout.pdf'}"
        local_path = await ensure_local_file(fallback_path, assignment.cloudinary_url)

    if not local_path or not os.path.exists(local_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No handout attached for this assignment.")

    return FileResponse(
        path=str(local_path),
        filename=assignment.attachment_name or f"assignment_{id}_handout.pdf",
        media_type="application/octet-stream",
    )


@app.delete("/assignments/{id}", tags=["Assignments"])
async def delete_assignment(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher or Co-teacher deletes an assignment:
    - Verifies that the current user is a teacher or co-teacher of the class (or system admin)
    - Deletes assignment handout files from Cloudinary and local storage
    - Deletes student notebook submission files from Cloudinary and local storage
    - Deletes the assignment record (cascading all student submissions and grades)
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only teachers or co-teachers of this class can delete this assignment.",
            )
    elif current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only teachers or admins can delete this assignment.",
        )

    assignment_title = assignment.title

    # 1. Clean up assignment handout from Cloudinary and local storage
    if assignment.cloudinary_public_id:
        try:
            await delete_file_from_cloudinary(assignment.cloudinary_public_id, resource_type="raw")
        except Exception as e:
            logger.warning("Could not delete Cloudinary attachment for assignment %d: %s", id, e)

    if assignment.attachment_path and os.path.exists(assignment.attachment_path):
        try:
            os.remove(assignment.attachment_path)
        except Exception as e:
            logger.warning("Could not delete local attachment file for assignment %d: %s", id, e)

    # 2. Clean up student submissions (Cloudinary assets and local files)
    subs_res = await session.execute(
        select(Submission).where(Submission.assignment_id == id)
    )
    submissions = subs_res.scalars().all()
    for sub in submissions:
        if sub.cloudinary_public_id:
            try:
                await delete_file_from_cloudinary(sub.cloudinary_public_id, resource_type="raw")
            except Exception as e:
                logger.warning("Could not delete Cloudinary file for submission %d: %s", sub.id, e)
        if sub.file_path and os.path.exists(sub.file_path):
            try:
                os.remove(sub.file_path)
            except Exception as e:
                logger.warning("Could not delete local file for submission %d: %s", sub.id, e)

    # 3. Delete assignment (cascading delete to submissions & grades in database)
    await session.delete(assignment)
    await session.commit()

    logger.info("User %s deleted assignment id=%d ('%s')", current_user.name, id, assignment_title)
    return {"message": f"Assignment '{assignment_title}' was successfully deleted.", "assignment_id": id}



@app.get("/classes/{id}/students", response_model=List[ClassMemberResponse], tags=["Classes"])
async def list_class_students(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Lists students enrolled in a class."""
    stmt = (
        select(Student, ClassEnrollment.enrolled_at)
        .join(ClassEnrollment, ClassEnrollment.student_id == Student.id)
        .where(ClassEnrollment.class_id == id)
        .order_by(Student.name.asc())
    )
    res = await session.execute(stmt)
    members = []
    for student_obj, enrolled_at in res.all():
        members.append(
            ClassMemberResponse(
                student_id=student_obj.id,
                name=student_obj.name,
                email=student_obj.email,
                role=student_obj.role.value,
                enrolled_at=enrolled_at,
            )
        )
    return members


@app.get("/classes/{id}/people", response_model=ClassPeopleResponse, tags=["Classes"])
async def get_class_people(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Returns full list of teachers (creator + co-teachers) and enrolled students.
    """
    target_class = await get_accessible_class(id, current_user, session)

    # Primary creator / lead instructor
    primary_teacher = await session.get(Student, target_class.teacher_id)
    teachers_list = []
    if primary_teacher:
        teachers_list.append(
            ClassTeacherMember(
                id=primary_teacher.id,
                name=primary_teacher.name,
                email=primary_teacher.email,
                role="owner",
                is_owner=True,
                avatar_url=primary_teacher.avatar_url,
                added_at=target_class.created_at,
            )
        )

    # Co-teachers
    stmt_coteachers = (
        select(Student, ClassTeacher.added_at)
        .join(ClassTeacher, ClassTeacher.teacher_id == Student.id)
        .where(ClassTeacher.class_id == id)
        .order_by(ClassTeacher.added_at.asc())
    )
    res_coteachers = await session.execute(stmt_coteachers)
    for teacher_obj, added_at in res_coteachers.all():
        teachers_list.append(
            ClassTeacherMember(
                id=teacher_obj.id,
                name=teacher_obj.name,
                email=teacher_obj.email,
                role="co_teacher",
                is_owner=False,
                avatar_url=teacher_obj.avatar_url,
                added_at=added_at,
            )
        )

    # Enrolled students
    stmt_students = (
        select(Student, ClassEnrollment.enrolled_at)
        .join(ClassEnrollment, ClassEnrollment.student_id == Student.id)
        .where(ClassEnrollment.class_id == id)
        .order_by(Student.name.asc())
    )
    res_students = await session.execute(stmt_students)
    students_list = []
    for st_obj, enrolled_at in res_students.all():
        students_list.append(
            ClassStudentMember(
                id=st_obj.id,
                name=st_obj.name,
                email=st_obj.email,
                student_id_str=st_obj.student_id_str,
                avatar_url=st_obj.avatar_url,
                enrolled_at=enrolled_at,
            )
        )

    is_owner = (target_class.teacher_id == current_user.id)
    is_teacher = is_owner or any(t.id == current_user.id for t in teachers_list)

    return ClassPeopleResponse(
        class_id=id,
        teachers=teachers_list,
        students=students_list,
        is_owner=is_owner,
        is_teacher=is_teacher,
    )


@app.post("/classes/{id}/teachers/invite", response_model=TeacherInvitationResponse, tags=["Classes"])
async def invite_class_teacher(
    id: int,
    payload: TeacherInviteRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Class creator invites a registered user to co-teach.
    Strictly checks that only the creator can invite and that the user is not an enrolled student.
    Dispatches in-app notification and styled invitation email.
    """
    target_class = await session.get(Class, id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")

    if target_class.teacher_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the class creator can invite co-teachers.",
        )

    clean_email = payload.email.strip().lower()
    target_user_res = await session.execute(
        select(Student).where(func.lower(Student.email) == clean_email)
    )
    target_user = target_user_res.scalar_one_or_none()
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No account found with email '{payload.email}'. Please ask them to sign up on AutoGrade Classroom first.",
        )

    if target_user.id == target_class.teacher_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This user is already the primary creator of this class.",
        )

    existing_coteacher = await session.execute(
        select(ClassTeacher.id).where(
            and_(
                ClassTeacher.class_id == id,
                ClassTeacher.teacher_id == target_user.id,
            )
        )
    )
    if existing_coteacher.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{target_user.name} is already a co-teacher of this class.",
        )

    # CRITICAL: A student in this class cannot be a teacher of this same class
    enrolled_res = await session.execute(
        select(ClassEnrollment.id).where(
            and_(
                ClassEnrollment.class_id == id,
                ClassEnrollment.student_id == target_user.id,
            )
        )
    )
    if enrolled_res.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{target_user.name} is currently enrolled as a student in this class and cannot be invited as a teacher.",
        )

    # Check for active pending invitation
    pending_res = await session.execute(
        select(TeacherInvitation).where(
            and_(
                TeacherInvitation.class_id == id,
                TeacherInvitation.invitee_id == target_user.id,
                TeacherInvitation.status == InvitationStatus.pending,
            )
        )
    )
    if pending_res.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"An invitation has already been sent to {target_user.name} ({target_user.email}) and is pending.",
        )

    invitation = TeacherInvitation(
        class_id=id,
        inviter_id=current_user.id,
        invitee_id=target_user.id,
        status=InvitationStatus.pending,
    )
    session.add(invitation)
    await session.commit()
    await session.refresh(invitation)

    # In-app notification for invitee
    notif = UserNotification(
        user_id=target_user.id,
        type="teacher_invitation",
        title="Co-Teacher Invitation",
        message=f"{current_user.name} invited you to co-teach '{target_class.name}'.",
        invitation_id=invitation.id,
        class_id=id,
    )
    session.add(notif)
    await session.commit()

    # Send HTML notification email
    try:
        await send_teacher_invitation_email(
            to_email=target_user.email,
            inviter_name=current_user.name,
            class_name=target_class.name,
            dashboard_url="http://localhost:5173",
        )
    except Exception as email_err:
        logger.warning("Failed to send teacher invitation email: %s", email_err)

    return TeacherInvitationResponse(
        id=invitation.id,
        class_id=target_class.id,
        class_name=target_class.name,
        inviter_id=current_user.id,
        inviter_name=current_user.name,
        invitee_id=target_user.id,
        invitee_email=target_user.email,
        status=invitation.status.value,
        created_at=invitation.created_at,
        responded_at=invitation.responded_at,
    )


@app.post("/teachers/invitations/{id}/respond", tags=["Classes"])
async def respond_to_teacher_invitation(
    id: int,
    payload: InvitationActionRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Invitee accepts or declines a teacher invitation.
    """
    invitation = await session.get(TeacherInvitation, id)
    if not invitation:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invitation not found")

    if invitation.invitee_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not the recipient of this invitation.",
        )

    if invitation.status != InvitationStatus.pending:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"This invitation has already been {invitation.status.value}.",
        )

    target_class = await session.get(Class, invitation.class_id)
    class_name = target_class.name if target_class else "Class"

    action = payload.action.strip().lower()

    if action == "accept":
        # Double check mutual exclusivity
        enrolled = await session.execute(
            select(ClassEnrollment.id).where(
                and_(
                    ClassEnrollment.class_id == invitation.class_id,
                    ClassEnrollment.student_id == current_user.id,
                )
            )
        )
        if enrolled.scalar_one_or_none():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="You are enrolled as a student in this class and cannot accept a teacher invitation.",
            )

        # Add to ClassTeacher
        existing = await session.execute(
            select(ClassTeacher.id).where(
                and_(
                    ClassTeacher.class_id == invitation.class_id,
                    ClassTeacher.teacher_id == current_user.id,
                )
            )
        )
        if not existing.scalar_one_or_none():
            co_teacher = ClassTeacher(
                class_id=invitation.class_id,
                teacher_id=current_user.id,
            )
            session.add(co_teacher)

        invitation.status = InvitationStatus.accepted
        invitation.responded_at = datetime.now()

        # Update notification to read
        await session.execute(
            update(UserNotification)
            .where(UserNotification.invitation_id == invitation.id)
            .values(is_read=True)
        )

        # Send in-app notification to inviter
        inviter_notif = UserNotification(
            user_id=invitation.inviter_id,
            type="general",
            title="Invitation Accepted",
            message=f"{current_user.name} accepted your invitation to co-teach '{class_name}'.",
            class_id=invitation.class_id,
        )
        session.add(inviter_notif)
        await session.commit()

        return {
            "message": f"You are now a co-teacher of '{class_name}'!",
            "status": "accepted",
            "class_id": invitation.class_id,
        }

    elif action == "decline":
        invitation.status = InvitationStatus.declined
        invitation.responded_at = datetime.now()

        # Update notification to read
        await session.execute(
            update(UserNotification)
            .where(UserNotification.invitation_id == invitation.id)
            .values(is_read=True)
        )
        await session.commit()

        return {
            "message": f"Invitation to co-teach '{class_name}' declined.",
            "status": "declined",
            "class_id": invitation.class_id,
        }
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid action '{payload.action}'. Expected 'accept' or 'decline'.",
        )


@app.delete("/classes/{class_id}/teachers/{teacher_id}", tags=["Classes"])
async def remove_class_teacher(
    class_id: int,
    teacher_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Class creator removes a co-teacher from the class.
    """
    target_class = await session.get(Class, class_id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")

    if target_class.teacher_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the class creator can remove co-teachers.",
        )

    if teacher_id == target_class.teacher_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="The class creator cannot be removed from the class.",
        )

    co_teacher_res = await session.execute(
        select(ClassTeacher).where(
            and_(
                ClassTeacher.class_id == class_id,
                ClassTeacher.teacher_id == teacher_id,
            )
        )
    )
    co_teacher = co_teacher_res.scalar_one_or_none()
    if not co_teacher:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Teacher not found in this class.",
        )

    removed_teacher = await session.get(Student, teacher_id)
    teacher_name = removed_teacher.name if removed_teacher else "Teacher"

    await session.delete(co_teacher)
    await session.commit()

    return {"message": f"{teacher_name} has been removed as co-teacher."}


@app.delete("/classes/{class_id}/students/{student_id}", tags=["Classes"])
async def remove_class_student(
    class_id: int,
    student_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Class creator removes an enrolled student from the class.
    """
    target_class = await session.get(Class, class_id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")

    if target_class.teacher_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the class creator can remove students from this class.",
        )

    enrollment_res = await session.execute(
        select(ClassEnrollment).where(
            and_(
                ClassEnrollment.class_id == class_id,
                ClassEnrollment.student_id == student_id,
            )
        )
    )
    enrollment = enrollment_res.scalar_one_or_none()
    if not enrollment:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Student not enrolled in this class.",
        )

    student_obj = await session.get(Student, student_id)
    student_name = student_obj.name if student_obj else "Student"

    await session.delete(enrollment)
    await session.commit()

    return {"message": f"{student_name} has been removed from '{target_class.name}'."}


@app.post("/classes/{class_id}/unenroll", tags=["Classes"])
async def unenroll_from_class(
    class_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Student voluntarily unenrolls from a class.
    Preserves existing submissions/grades in the database should they re-enroll later.
    """
    target_class = await session.get(Class, class_id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")

    if target_class.teacher_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="As the class creator, you cannot unenroll. You can delete the class instead.",
        )

    co_teacher = (await session.execute(
        select(ClassTeacher).where(
            and_(ClassTeacher.class_id == class_id, ClassTeacher.teacher_id == current_user.id)
        )
    )).scalar_one_or_none()
    if co_teacher:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are a co-teacher of this class. Use 'Leave Class' instead of unenroll.",
        )

    enrollment = (await session.execute(
        select(ClassEnrollment).where(
            and_(ClassEnrollment.class_id == class_id, ClassEnrollment.student_id == current_user.id)
        )
    )).scalar_one_or_none()
    if not enrollment:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are not enrolled in this class.",
        )

    await session.delete(enrollment)
    await session.commit()

    return {"message": f"Successfully unenrolled from '{target_class.name}'."}


@app.post("/classes/{class_id}/teachers/leave", tags=["Classes"])
async def leave_class_teacher(
    class_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Co-teacher voluntarily leaves/unenrolls from a class.
    Primary creators cannot leave; they must delete the class instead.
    """
    target_class = await session.get(Class, class_id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")

    if target_class.teacher_id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="As the primary creator, you cannot leave the class. You can delete the class instead.",
        )

    co_teacher = (await session.execute(
        select(ClassTeacher).where(
            and_(ClassTeacher.class_id == class_id, ClassTeacher.teacher_id == current_user.id)
        )
    )).scalar_one_or_none()
    if not co_teacher:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You are not a co-teacher of this class.",
        )

    await session.delete(co_teacher)
    await session.commit()

    return {"message": f"Successfully left '{target_class.name}'."}


@app.delete("/classes/{class_id}", tags=["Classes"])
async def delete_class(
    class_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Class creator deletes the entire class.
    Deletes all assignments, student submissions, grades, enrollments, and teacher invitations.
    """
    target_class = await session.get(Class, class_id)
    if not target_class:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Class not found")

    if target_class.teacher_id != current_user.id and current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the class creator can delete this class.",
        )

    class_name = target_class.name

    # 1. Delete associated notifications
    await session.execute(
        delete(UserNotification).where(UserNotification.class_id == class_id)
    )

    # 2. Delete teacher invitations
    await session.execute(
        delete(TeacherInvitation).where(TeacherInvitation.class_id == class_id)
    )

    # 3. Delete assignments (cascades submissions and grades)
    assignments_res = await session.execute(
        select(Assignment).where(Assignment.class_id == class_id)
    )
    for a in assignments_res.scalars().all():
        await session.delete(a)

    # 4. Delete the class (cascades class_enrollments and class_teachers)
    await session.delete(target_class)
    await session.commit()

    return {"message": f"Class '{class_name}' and all associated assignments and materials have been deleted."}


# ── In-App Notifications Endpoints ────────────────────────────────────────────

@app.get("/notifications", response_model=List[NotificationResponse], tags=["Notifications"])
async def list_notifications(
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Lists real-time in-app notifications for the current authenticated user.
    """
    stmt = (
        select(UserNotification)
        .where(UserNotification.user_id == current_user.id)
        .order_by(UserNotification.created_at.desc())
        .limit(50)
    )
    res = await session.execute(stmt)
    notifs = res.scalars().all()

    items = []
    for n in notifs:
        invitation_status = None
        if n.invitation_id:
            inv = await session.get(TeacherInvitation, n.invitation_id)
            if inv:
                invitation_status = inv.status.value

        class_name = None
        if n.class_id:
            cls = await session.get(Class, n.class_id)
            if cls:
                class_name = cls.name

        items.append(
            NotificationResponse(
                id=n.id,
                user_id=n.user_id,
                type=n.type,
                title=n.title,
                message=n.message,
                is_read=n.is_read,
                invitation_id=n.invitation_id,
                class_id=n.class_id,
                invitation_status=invitation_status,
                class_name=class_name,
                created_at=n.created_at,
            )
        )
    return items


@app.patch("/notifications/{id}/read", tags=["Notifications"])
async def mark_notification_read(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Marks a single notification as read."""
    notif = await session.get(UserNotification, id)
    if not notif or notif.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found")
    notif.is_read = True
    await session.commit()
    return {"message": "Notification marked as read."}


@app.post("/notifications/mark-all-read", tags=["Notifications"])
async def mark_all_notifications_read(
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Marks all notifications for current user as read."""
    await session.execute(
        update(UserNotification)
        .where(UserNotification.user_id == current_user.id)
        .values(is_read=True)
    )
    await session.commit()
    return {"message": "All notifications marked as read."}


@app.delete("/notifications/{id}", tags=["Notifications"])
async def delete_notification(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """Deletes a notification."""
    notif = await session.get(UserNotification, id)
    if not notif or notif.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found")
    await session.delete(notif)
    await session.commit()
    return {"message": "Notification deleted."}


# ── Assignments Endpoints ─────────────────────────────────────────────────────


@app.get("/assignments", response_model=List[AssignmentResponse], tags=["Assignments"])
async def list_assignments(
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Lists all assignments. The rubric, LLM prompt and plagiarism policy are
    included only for admins and for teachers of the assignment's class.
    """
    stmt = select(Assignment).order_by(Assignment.created_at.desc())
    assignments = (await session.execute(stmt)).scalars().all()
    taught_class_ids = set(
        (await session.execute(
            select(Class.id).where(Class.teacher_id == current_user.id).union(
                select(ClassTeacher.class_id).where(ClassTeacher.teacher_id == current_user.id)
            )
        )).scalars().all()
    )
    is_admin = current_user.role == UserRole.admin
    return [
        format_assignment_response(a, include_private=is_admin or a.class_id in taught_class_ids)
        for a in assignments
    ]


@app.get("/assignments/{id}", response_model=AssignmentResponse, tags=["Assignments"])
async def get_assignment(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Fetches one assignment. Allowed for admins and the class's teachers, and for
    enrolled students, who do not get the rubric, LLM prompt or plagiarism policy.
    An assignment without a class is visible to admins only.
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        is_instructor = await is_user_teacher_or_admin(assignment.class_id, current_user, session)
        if not is_instructor:
            await get_accessible_class(assignment.class_id, current_user, session)
    else:
        is_instructor = current_user.role == UserRole.admin
        if not is_instructor:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    return format_assignment_response(assignment, include_private=is_instructor)




@app.post(
    "/admin/assignments",
    response_model=AssignmentResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Admin"],
)
async def create_assignment(
    payload: AssignmentCreateRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Creates a new assignment with rubric criteria, task description, max marks, and deadline.
    Accessible by course instructors and admins.
    """
    if payload.class_id:
        if not await is_user_teacher_or_admin(payload.class_id, current_user, session):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only teachers of this class can add assignments to it.",
            )
    elif current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Only faculty instructors or admins can create assignments.",
        )

    assignment = Assignment(
        class_id=payload.class_id,
        title=payload.title,
        description=payload.description,
        rubric_text=payload.rubric_text,
        max_marks=payload.max_marks,
        deadline=payload.deadline,
        allowed_file_types=",".join(payload.allowed_file_types),
    )
    session.add(assignment)
    await session.commit()
    await session.refresh(assignment)
    logger.info(
        "User %s (id=%d) created assignment id=%d: '%s'",
        current_user.name, current_user.id, assignment.id, assignment.title,
    )
    return format_assignment_response(assignment, include_private=True)


# ── Submission Storage ────────────────────────────────────────────────────────

async def store_submission_file(
    upload: ValidatedUpload, assignment_id: int, student_id: int
) -> tuple[str, Optional[str], Optional[str]]:
    """
    Writes a validated upload to local disk and, if possible, copies it to Cloudinary.
    Returns (file_path, cloudinary_url, cloudinary_public_id). The Cloudinary copy is
    optional: when it is unavailable or rejects the file, the last two are None.
    """
    upload_dir = Path(settings.UPLOAD_DIR) / f"assignment_{assignment_id}"
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved_path = upload_dir / f"student_{student_id}_{upload.stored_name}"
    saved_path.write_bytes(upload.data)

    cloud_res = None
    try:
        cloud_res = await upload_file_to_cloudinary(
            saved_path,
            folder=f"autograde/submissions/assignment_{assignment_id}",
            resource_type="raw",
        )
    except Exception as err:
        logger.warning(
            "Cloudinary upload failed for submission student %d assignment %d: %s",
            student_id, assignment_id, err,
        )
    cloud_res = cloud_res or {}
    return str(saved_path.resolve()), cloud_res.get("secure_url"), cloud_res.get("public_id")


# ── Student Endpoints ─────────────────────────────────────────────────────────

@app.post("/submissions/upload", response_model=SubmissionResponse, tags=["Submissions"])
async def upload_submission(
    assignment_id: int = Form(...),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Student uploads their file for an assignment before the deadline.
    Stores the file and creates/updates a submission row with status='pending'.
    """
    # 1. Check assignment exists and deadline
    assignment = await session.get(Assignment, assignment_id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    now_utc = datetime.now(timezone.utc)
    if now_utc > assignment.deadline:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Assignment deadline passed on {assignment.deadline.isoformat()}.",
        )

    # 2. Validate the file
    upload = await validate_upload(file, assignment.allowed_file_types)

    # 3. Check for existing submission
    sub_stmt = (
        select(Submission)
        .where(
            Submission.assignment_id == assignment_id,
            Submission.student_id == current_user.id,
        )
        .options(selectinload(Submission.grade))
    )
    existing_sub = (await session.execute(sub_stmt)).scalar_one_or_none()

    # 4. Save file to storage
    file_path, cloud_url, cloud_pub_id = await store_submission_file(
        upload, assignment_id, current_user.id
    )

    # 5. Persist submission record (allow replacing/resubmitting before deadline)
    if existing_sub:
        if existing_sub.grade:
            await session.delete(existing_sub.grade)
        existing_sub.file_path = file_path
        # Never keep the old URL: it points at the file being replaced.
        existing_sub.cloudinary_url = cloud_url
        existing_sub.cloudinary_public_id = cloud_pub_id or existing_sub.cloudinary_public_id
        existing_sub.submitted_at = now_utc
        existing_sub.status = SubmissionStatus.pending
        submission_obj = existing_sub
    else:
        submission_obj = Submission(
            assignment_id=assignment_id,
            student_id=current_user.id,
            file_path=file_path,
            cloudinary_url=cloud_url,
            cloudinary_public_id=cloud_pub_id,
            submitted_at=now_utc,
            status=SubmissionStatus.pending,
        )
        session.add(submission_obj)

    # Set after file_path, which clears the previous name when the path changes.
    submission_obj.original_filename = upload.original_filename
    submission_obj.file_type = upload.file_type
    reset_scan(submission_obj)

    await session.commit()
    await session.refresh(submission_obj)
    logger.info(
        "Student %s (id=%d) submitted/replaced file '%s' for assignment id=%d (cloudinary=%s)",
        current_user.name, current_user.id, upload.original_filename, assignment_id, bool(submission_obj.cloudinary_url)
    )
    return submission_obj


@app.get("/students/me/grades", response_model=List[StudentGradeView], tags=["Students"])
async def get_my_grades(
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    CRITICAL SECURITY REQUIREMENT:
    Returns ONLY the authenticated student's own grades.
    Filtered strictly server-side by current_user.id — never trusts a client-provided student_id.
    """
    stmt = (
        select(Submission)
        .where(Submission.student_id == current_user.id)
        .options(selectinload(Submission.assignment), selectinload(Submission.grade))
        .order_by(desc(Submission.submitted_at))
    )
    result = await session.execute(stmt)
    submissions = result.scalars().all()

    views: List[StudentGradeView] = []
    submitted_ass_ids = set()

    for sub in submissions:
        submitted_ass_ids.add(sub.assignment_id)
        grade = sub.grade
        fname = sub.original_filename or (
            stored_display_name(sub.file_path, sub.assignment_id, sub.student_id)
            if sub.file_path else None
        )

        is_published = bool(sub.assignment and sub.assignment.results_published)
        # Grades with a flag_type are shown to the student with their flag line. For
        # older grades, source file similarity flags stay for teachers only.
        shown_status = sub.status
        flag_line = display_reasoning(grade)
        if (
            shown_status == SubmissionStatus.flagged
            and flag_line is None
            and resolve_file_type(sub.file_type, sub.file_path or "") != NOTEBOOK_TYPE
        ):
            shown_status = SubmissionStatus.graded
        views.append(
            StudentGradeView(
                submission_id=sub.id,
                assignment_id=sub.assignment_id,
                assignment_title=sub.assignment.title if sub.assignment else "Unknown Assignment",
                file_name=fname,
                status=shown_status.value if is_published else "pending",
                marks=grade.marks if (grade and is_published) else None,
                max_marks=grade.max_marks if (grade and is_published) else None,
                reasoning_text=(flag_line or grade.reasoning_text) if (grade and is_published) else None,
                submitted_at=sub.submitted_at,
                graded_at=grade.graded_at if (grade and is_published) else None,
            )
        )

    # Find assignments in classes the student is enrolled in where they did NOT submit
    class_ass_stmt = (
        select(Assignment)
        .join(ClassEnrollment, ClassEnrollment.class_id == Assignment.class_id)
        .where(ClassEnrollment.student_id == current_user.id)
    )
    all_class_assignments = (await session.execute(class_ass_stmt)).scalars().all()

    for ass in all_class_assignments:
        if ass.id not in submitted_ass_ids:
            is_published = bool(ass.results_published)
            views.append(
                StudentGradeView(
                    submission_id=None,
                    assignment_id=ass.id,
                    assignment_title=ass.title,
                    file_name=None,
                    status="no_submission",
                    marks=0.0 if is_published else None,
                    max_marks=ass.max_marks if is_published else None,
                    reasoning_text="No file uploaded (Not submitted)." if is_published else None,
                    submitted_at=None,
                    graded_at=None,
                )
            )

    return views


# ── Evaluation & Grading Endpoints (Accessible by Course Teacher & Admin) ───────

@app.post("/admin/assignments/{id}/publish-results", response_model=AssignmentResponse, tags=["Admin"])
async def publish_assignment_results(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher publishes evaluated grades and AI feedback to students for an assignment.
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    assignment.results_published = True
    await session.commit()
    await session.refresh(assignment)
    logger.info("Teacher %s published results for assignment id=%d ('%s')", current_user.name, assignment.id, assignment.title)
    return format_assignment_response(assignment, include_private=True)


@app.post("/admin/assignments/{id}/unpublish-results", response_model=AssignmentResponse, tags=["Admin"])
async def unpublish_assignment_results(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher unpublishes grades and AI feedback to students for an assignment.
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    assignment.results_published = False
    await session.commit()
    await session.refresh(assignment)
    logger.info("Teacher %s unpublished results for assignment id=%d ('%s')", current_user.name, assignment.id, assignment.title)
    return format_assignment_response(assignment, include_private=True)

@app.get(
    "/admin/assignments/{id}/grades",
    response_model=List[AdminGradeItem],
    tags=["Admin"],
)
async def get_assignment_grades_for_admin(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher/Admin views full table of submissions and grades for a specific assignment:
    student details, marks, reasoning, flagged status, and manual edit audit trail.
    Includes all enrolled students in the class (assigning 0 for unsubmitted).
    """
    # Verify assignment exists
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    stmt = (
        select(Submission)
        .where(Submission.assignment_id == id)
        .options(selectinload(Submission.student), selectinload(Submission.grade))
        .order_by(Submission.id.asc())
    )
    result = await session.execute(stmt)
    submissions = result.scalars().all()
    sub_map = {sub.student_id: sub for sub in submissions}
    peer_counts = same_type_peer_counts(submissions)

    items: List[AdminGradeItem] = []
    processed_student_ids = set()

    # If assignment belongs to a class, fetch all enrolled students
    if assignment.class_id:
        enr_stmt = (
            select(Student)
            .join(ClassEnrollment, ClassEnrollment.student_id == Student.id)
            .where(ClassEnrollment.class_id == assignment.class_id)
            .order_by(Student.student_id_str.asc(), Student.email.asc())
        )
        enrolled_students = (await session.execute(enr_stmt)).scalars().all()

        for student in enrolled_students:
            processed_student_ids.add(student.id)
            if student.id in sub_map:
                sub = sub_map[student.id]
                grade = sub.grade
                items.append(
                    AdminGradeItem(
                        grade_id=grade.id if grade else None,
                        submission_id=sub.id,
                        **submission_file_fields(sub),
                        compared_with=peer_counts[sub.id],
                        **flag_and_scan_fields(sub, grade),
                        student_id=sub.student_id,
                        student_id_str=sub.student.student_id_str if (sub.student and sub.student.student_id_str) else (student.student_id_str if student else None),
                        student_name=sub.student.name if sub.student else student.name,
                        student_email=sub.student.email if sub.student else student.email,
                        assignment_id=sub.assignment_id,
                        marks=grade.marks if grade else None,
                        max_marks=grade.max_marks if grade else None,
                        reasoning_text=grade.reasoning_text if grade else None,
                        flagged=grade.flagged if grade else False,
                        flag_reason=grade.flag_reason if grade else None,
                        submission_status=sub.status.value,
                        submitted_at=sub.submitted_at,
                        graded_at=grade.graded_at if grade else None,
                        manually_edited=grade.manually_edited if grade else False,
                        edited_by_admin_id=grade.edited_by_admin_id if grade else None,
                        edited_at=grade.edited_at if grade else None,
                    )
                )
            else:
                # Student enrolled in class but has NOT submitted a notebook file
                items.append(
                    AdminGradeItem(
                        grade_id=None,
                        submission_id=None,
                        student_id=student.id,
                        student_id_str=student.student_id_str,
                        student_name=student.name,
                        student_email=student.email,
                        assignment_id=assignment.id,
                        marks=0.0,
                        max_marks=assignment.max_marks,
                        reasoning_text="No file uploaded (Not submitted).",
                        flagged=False,
                        flag_reason=None,
                        submission_status="no_submission",
                        submitted_at=None,
                        graded_at=None,
                        manually_edited=False,
                        edited_by_admin_id=None,
                        edited_at=None,
                    )
                )

    # Any other submissions from students not currently enrolled
    for sub in submissions:
        if sub.student_id not in processed_student_ids:
            grade = sub.grade
            items.append(
                AdminGradeItem(
                    grade_id=grade.id if grade else None,
                    submission_id=sub.id,
                    **submission_file_fields(sub),
                    compared_with=peer_counts[sub.id],
                    **flag_and_scan_fields(sub, grade),
                    student_id=sub.student_id,
                    student_id_str=sub.student.student_id_str if sub.student else None,
                    student_name=sub.student.name if sub.student else "Unknown",
                    student_email=sub.student.email if sub.student else "Unknown",
                    assignment_id=sub.assignment_id,
                    marks=grade.marks if grade else None,
                    max_marks=grade.max_marks if grade else None,
                    reasoning_text=grade.reasoning_text if grade else None,
                    flagged=grade.flagged if grade else False,
                    flag_reason=grade.flag_reason if grade else None,
                    submission_status=sub.status.value,
                    submitted_at=sub.submitted_at,
                    graded_at=grade.graded_at if grade else None,
                    manually_edited=grade.manually_edited if grade else False,
                    edited_by_admin_id=grade.edited_by_admin_id if grade else None,
                    edited_at=grade.edited_at if grade else None,
                )
            )

    def get_sort_key(item: AdminGradeItem):
        raw_id = (item.student_id_str or str(item.student_id or "")).strip()
        numeric_part = int(raw_id) if raw_id.isdigit() else 0
        return (numeric_part, raw_id.lower(), (item.student_email or "").lower())

    items.sort(key=get_sort_key)
    return items


@app.get("/admin/submissions/{id}/download", tags=["Admin"])
async def download_single_submission(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher downloads an individual student's submitted file.
    """
    submission = await session.get(Submission, id)
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    assignment = await session.get(Assignment, submission.assignment_id)
    if assignment and assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session) and submission.student_id != current_user.id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin and submission.student_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    local_path = await ensure_local_file(submission.file_path, submission.cloudinary_url)
    if not local_path or not os.path.exists(local_path):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Submission file not found on disk or remote storage."
        )

    download_filename, media_type = download_name_and_type(submission)
    return FileResponse(
        path=str(Path(local_path).resolve()),
        filename=download_filename,  # sent as Content-Disposition: attachment
        media_type=media_type,
        headers={"X-Content-Type-Options": "nosniff"},
    )


@app.get("/admin/assignments/{id}/download-all", tags=["Admin"])
async def download_all_submissions_zip(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher downloads a ZIP archive containing all submitted files for this assignment.
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    stmt = (
        select(Submission)
        .where(Submission.assignment_id == id)
        .options(selectinload(Submission.student))
        .order_by(Submission.student_id.asc())
    )
    submissions = (await session.execute(stmt)).scalars().all()

    # Pre-cache any remote files locally
    valid_subs = []
    for sub in submissions:
        p = await ensure_local_file(sub.file_path, sub.cloudinary_url)
        if p and os.path.exists(p):
            valid_subs.append((sub, p))

    if not valid_subs:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No submitted files found for this assignment."
        )

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for sub, file_p in valid_subs:
            in_zip_filename, _ = download_name_and_type(sub)

            zip_file.write(str(file_p.resolve()), arcname=in_zip_filename)

    zip_buffer.seek(0)
    # HTTP headers must be Latin-1, so only ASCII from the title goes into the name.
    safe_title = "".join(c for c in assignment.title if c.isascii() and (c.isalnum() or c in ("-", "_")))
    if not any(c.isalnum() for c in safe_title):
        safe_title = f"assignment_{id}"
    zip_name = f"{safe_title}_submissions.zip"

    return Response(
        content=zip_buffer.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{zip_name}"'
        }
    )


@app.patch("/admin/grades/{id}", response_model=AdminGradeItem, tags=["Admin"])
async def edit_grade_manually(
    id: int,
    payload: GradePatchRequest,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher/Admin manually updates a grade (marks, reasoning, or similarity flag).
    Records manually_edited=true, edited_by_admin_id, and edited_at timestamp.
    """
    grade = await session.get(Grade, id)
    if not grade:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Grade not found")

    sub = await session.get(Submission, grade.submission_id)
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Associated submission not found")

    assignment = await session.get(Assignment, sub.assignment_id)
    if assignment and assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    student = await session.get(Student, sub.student_id)

    if grade.flag_type == ADVERSARIAL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This file is held at 0 by the security check. Use \"Remove flag and "
                   "grade this file\" first.",
        )
    old_flag_reason = grade.flag_reason

    # Apply updates
    if payload.marks is not None:
        clamped_marks = max(0.0, min(payload.marks, grade.max_marks))
        grade.marks = clamped_marks

    if payload.reasoning_text is not None:
        grade.reasoning_text = payload.reasoning_text

    if payload.flagged is not None:
        grade.flagged = payload.flagged
        if not payload.flagged:
            grade.flag_reason = None
            grade.flag_type = None
            sub.status = SubmissionStatus.graded
        else:
            sub.status = SubmissionStatus.flagged

    if payload.flag_reason is not None:
        grade.flag_reason = payload.flag_reason
        if grade.flag_type == SIMILARITY:
            if not grade.flag_reason.strip():
                grade.flag_type = None
            elif grade.reasoning_text == old_flag_reason:
                grade.reasoning_text = grade.flag_reason

    grade.manually_edited = True
    grade.edited_by_admin_id = current_user.id
    grade.edited_at = datetime.now(timezone.utc)

    await session.commit()
    await session.refresh(grade)
    await session.refresh(sub)

    return AdminGradeItem(
        grade_id=grade.id,
        submission_id=sub.id,
        **submission_file_fields(sub),
        **flag_and_scan_fields(sub, grade),
        student_id=sub.student_id,
        student_id_str=student.student_id_str if student else None,
        student_name=student.name if student else "Unknown",
        student_email=student.email if student else "Unknown",
        assignment_id=sub.assignment_id,
        marks=grade.marks,
        max_marks=grade.max_marks,
        reasoning_text=grade.reasoning_text,
        flagged=grade.flagged,
        flag_reason=grade.flag_reason,
        submission_status=sub.status.value,
        submitted_at=sub.submitted_at,
        graded_at=grade.graded_at,
        manually_edited=grade.manually_edited,
        edited_by_admin_id=grade.edited_by_admin_id,
        edited_at=grade.edited_at,
    )


@app.post(
    "/admin/assignments/{id}/submissions/upload",
    response_model=AdminGradeItem,
    tags=["Admin"],
)
async def upload_student_submission_by_teacher(
    id: int,
    student_id: int = Form(...),
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher/Admin uploads a file on behalf of a specific student for an assignment
    (e.g., student missed deadline, offline turn-in).
    Bypasses deadline checks, sets status to 'pending', deletes previous grade (if any),
    and returns an AdminGradeItem ready for single Recheck or batch grading.
    """
    # 1. Check assignment exists and authorization
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access denied. Only teachers or admins can upload on behalf of students.",
            )
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied. Admin role required.")

    # 2. Check student exists
    student = await session.get(Student, student_id)
    if not student:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Student not found.")

    # 3. Validate the file
    upload = await validate_upload(file, assignment.allowed_file_types)

    # 4. Save file to storage
    file_path, cloud_url, cloud_pub_id = await store_submission_file(upload, id, student_id)

    # 5. Find or create submission record
    now_utc = datetime.now(timezone.utc)
    sub_stmt = (
        select(Submission)
        .where(
            Submission.assignment_id == id,
            Submission.student_id == student_id,
        )
        .options(selectinload(Submission.grade))
    )
    existing_sub = (await session.execute(sub_stmt)).scalar_one_or_none()

    if existing_sub:
        if existing_sub.grade:
            await session.delete(existing_sub.grade)
        existing_sub.file_path = file_path
        # Never keep the old URL: it points at the file being replaced.
        existing_sub.cloudinary_url = cloud_url
        existing_sub.cloudinary_public_id = cloud_pub_id or existing_sub.cloudinary_public_id
        existing_sub.submitted_at = now_utc
        existing_sub.status = SubmissionStatus.pending
        submission_obj = existing_sub
    else:
        submission_obj = Submission(
            assignment_id=id,
            student_id=student_id,
            file_path=file_path,
            cloudinary_url=cloud_url,
            cloudinary_public_id=cloud_pub_id,
            submitted_at=now_utc,
            status=SubmissionStatus.pending,
        )
        session.add(submission_obj)

    # Set after file_path, which clears the previous name when the path changes.
    submission_obj.original_filename = upload.original_filename
    submission_obj.file_type = upload.file_type
    reset_scan(submission_obj)

    await session.commit()
    await session.refresh(submission_obj)
    logger.info(
        "Teacher %s (id=%d) uploaded file '%s' for student %s (id=%d) on assignment id=%d (status=pending)",
        current_user.name, current_user.id, upload.original_filename, student.name, student_id, id
    )

    return AdminGradeItem(
        grade_id=None,
        submission_id=submission_obj.id,
        **submission_file_fields(submission_obj),
        **flag_and_scan_fields(submission_obj, None),
        student_id=student.id,
        student_id_str=student.student_id_str,
        student_name=student.name,
        student_email=student.email,
        assignment_id=assignment.id,
        marks=None,
        max_marks=assignment.max_marks,
        reasoning_text=None,
        flagged=False,
        flag_reason=None,
        submission_status=SubmissionStatus.pending.value,
        submitted_at=submission_obj.submitted_at,
        graded_at=None,
        manually_edited=False,
        edited_by_admin_id=None,
        edited_at=None,
    )


@app.post(
    "/admin/submissions/{id}/recheck",
    response_model=AdminGradeItem,
    tags=["Admin"],
)
async def recheck_single_submission(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher/Admin rechecks a single student submission using the latest assignment instructions and grading rubric.
    """
    sub = await session.get(Submission, id)
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")

    assignment = await session.get(Assignment, sub.assignment_id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    # Verify teacher access
    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    require_unpublished(assignment)
    held = HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This file is flagged by the security check. Clear the flag with Edit first.",
    )
    if sub.scan_status == ADVERSARIAL:
        raise held

    # 1. Preprocess the submitted file
    from app.grading import grade_submission
    from app.submission_processing import process_submission

    path = await ensure_local_file(sub.file_path, sub.cloudinary_url)
    if not path or not path.exists():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Submission file not found at {sub.file_path}")

    processed = await asyncio.to_thread(process_submission, path, sub.file_type)

    # 2. Grade with LLM strictly using latest Academic Marking Rubric & LLM Task Prompt
    res = await asyncio.to_thread(
        grade_submission,
        rubric=assignment.rubric_text,
        task_description=assignment.llm_prompt or assignment.description,
        notebook_text=processed.text,
        file_type=processed.file_type,
        similarity_flag=None,
        max_marks=assignment.max_marks,
    )

    # Results may have been published, or the file flagged, while the model was grading
    await session.refresh(assignment)
    await session.refresh(sub)
    require_unpublished(assignment)
    if sub.scan_status == ADVERSARIAL:
        raise held

    # 4. Save to DB
    grade_stmt = select(Grade).where(Grade.submission_id == sub.id)
    grade_obj = (await session.execute(grade_stmt)).scalar_one_or_none()

    if grade_obj:
        grade_obj.marks = res.marks
        grade_obj.max_marks = res.max_marks
        grade_obj.reasoning_text = res.reasoning
        grade_obj.flagged = False
        grade_obj.flag_reason = None
        grade_obj.flag_type = None
        grade_obj.graded_at = datetime.now(timezone.utc)
        grade_obj.manually_edited = False
    else:
        grade_obj = Grade(
            submission_id=sub.id,
            marks=res.marks,
            max_marks=res.max_marks,
            reasoning_text=res.reasoning,
            flagged=False,
            flag_reason=None,
            graded_at=datetime.now(timezone.utc),
        )
        session.add(grade_obj)

    sub.status = SubmissionStatus.graded
    await session.commit()
    await session.refresh(grade_obj)
    await session.refresh(sub)

    student = await session.get(Student, sub.student_id)
    return AdminGradeItem(
        grade_id=grade_obj.id,
        submission_id=sub.id,
        **submission_file_fields(sub),
        **flag_and_scan_fields(sub, grade_obj),
        student_id=sub.student_id,
        student_id_str=student.student_id_str if student else None,
        student_name=student.name if student else "Unknown",
        student_email=student.email if student else "Unknown",
        assignment_id=sub.assignment_id,
        marks=grade_obj.marks,
        max_marks=grade_obj.max_marks,
        reasoning_text=grade_obj.reasoning_text,
        flagged=grade_obj.flagged,
        flag_reason=grade_obj.flag_reason,
        submission_status=sub.status.value,
        submitted_at=sub.submitted_at,
        graded_at=grade_obj.graded_at,
        manually_edited=grade_obj.manually_edited,
        edited_by_admin_id=grade_obj.edited_by_admin_id,
        edited_at=grade_obj.edited_at,
    )


@app.post(
    "/admin/assignments/{id}/trigger-grading",
    response_model=TriggerGradingResponse,
    tags=["Admin"],
)
async def trigger_grading_pipeline(
    id: int,
    direct: bool = False,
    recheck_all: bool = False,
    background_tasks: BackgroundTasks = BackgroundTasks(),
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher/Admin triggers Phase 5's LangGraph batch grading pipeline for an assignment.
    Processes all pending submissions through preprocessing, similarity checking,
    batch LLM evaluation, and database persistence.
    If recheck_all=True, resets all existing submissions to pending to re-evaluate them with latest prompt/rubric.
    The pipeline always runs as a background task so the HTTP request returns immediately.
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")

    # Verify teacher access
    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, current_user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif current_user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")

    require_unpublished(assignment)

    held = 0  # flagged by the security scan: compared again, never re-graded
    if recheck_all:
        regraded = and_(Submission.assignment_id == id, Submission.scan_status != ADVERSARIAL)
        flagged_ids = select(Submission.id).where(
            Submission.assignment_id == id, Submission.scan_status == ADVERSARIAL
        )
        held = len((await session.execute(flagged_ids)).scalars().all())
        # Erase old marks, AI reasoning and flags; security-flagged grades stay at 0
        await session.execute(
            delete(Grade).where(Grade.submission_id.in_(select(Submission.id).where(regraded)))
        )
        await session.execute(
            update(Submission).where(regraded).values(status=SubmissionStatus.pending)
        )
        # Their similarity line, if any, is recomputed by this run
        await session.execute(
            update(Grade)
            .where(Grade.submission_id.in_(flagged_ids), Grade.flag_type == ADVERSARIAL)
            .values(flag_reason=ADVERSARIAL_STATEMENT)
        )
        await session.commit()

    # Count submissions ready to be graded (pending, processing, or errored)
    stmt = select(Submission).where(
        Submission.assignment_id == id,
        Submission.status.in_([SubmissionStatus.pending, SubmissionStatus.processing, SubmissionStatus.error]),
        Submission.scan_status != ADVERSARIAL,
    )
    pending_subs = (await session.execute(stmt)).scalars().all()
    count = len(pending_subs)

    if count == 0 and held == 0:
        return TriggerGradingResponse(
            message="No submissions found to grade for this assignment.",
            assignment_id=id,
            processed_count=0,
            flagged_count=0,
        )

    # Always run in the background: a 10+ minute HTTP request is fragile on Render
    # and keeps a database connection idle (Neon closes it).
    background_tasks.add_task(
        run_grading_pipeline, assignment_id=id, direct_execution=direct
    )
    return TriggerGradingResponse(
        message=f"Grading started for {count} submission(s). Refresh in a few minutes to see results.",
        assignment_id=id,
        processed_count=count,
        flagged_count=0,
    )

    # Launch pipeline
    if direct:
        # Synchronous/direct execution (e.g. for testing)
        state = await run_grading_pipeline(assignment_id=id, direct_execution=True)
        return TriggerGradingResponse(
            message=f"Grading pipeline completed for {count} submission(s).",
            assignment_id=id,
            processed_count=count,
            flagged_count=len([s for s in state.get("submissions", []) if s.get("similarity_flag")]),
        )
    else:
        # Background task for Message Batches API
        background_tasks.add_task(run_grading_pipeline, assignment_id=id)
        return TriggerGradingResponse(
            message=f"Grading pipeline triggered for {count} submission(s).",
            assignment_id=id,
            processed_count=count,
            flagged_count=0,
        )


# ── Security Scan ─────────────────────────────────────────────────────────────

async def require_assignment_teacher(
    assignment: Assignment, user: Student, session: AsyncSession
) -> None:
    if assignment.class_id:
        if not await is_user_teacher_or_admin(assignment.class_id, user, session):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")
    elif user.role != UserRole.admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied.")


@app.post(
    "/admin/assignments/{id}/security-scan",
    response_model=TriggerGradingResponse,
    tags=["Admin"],
)
async def start_security_scan(
    id: int,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher starts the security scan of every unscanned or failed submission. It
    runs in the background; flagged files get a fixed 0 until the flag is cleared.
    """
    assignment = await session.get(Assignment, id)
    if not assignment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignment not found")
    await require_assignment_teacher(assignment, current_user, session)
    require_unpublished(assignment)

    count = (await session.execute(
        select(func.count(Submission.id)).where(
            Submission.assignment_id == id, Submission.scan_status.in_(TO_SCAN)
        )
    )).scalar() or 0
    if count:
        background_tasks.add_task(run_security_scan, id)
    return TriggerGradingResponse(
        message=(
            f"Security scan started for {count} submission(s)." if count
            else "No submissions left to scan for this assignment."
        ),
        assignment_id=id,
        processed_count=count,
        flagged_count=0,
    )


@app.post(
    "/admin/submissions/{id}/clear-security-flag",
    response_model=AdminGradeItem,
    tags=["Admin"],
)
async def clear_security_flag(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Student = Depends(get_current_user),
):
    """
    Teacher removes a security flag: the placeholder 0 is deleted and the file
    waits for grading. It is not scanned again until a new file is uploaded.
    """
    sub = (await session.execute(
        select(Submission).where(Submission.id == id).options(selectinload(Submission.grade))
    )).scalar_one_or_none()
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found")
    assignment = await session.get(Assignment, sub.assignment_id)
    await require_assignment_teacher(assignment, current_user, session)
    require_unpublished(assignment)
    if sub.scan_status != ADVERSARIAL:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This submission has no security flag to remove.",
        )

    if sub.grade:
        await session.delete(sub.grade)
    sub.scan_status = CLEARED
    sub.status = SubmissionStatus.pending
    await session.commit()

    student = await session.get(Student, sub.student_id)
    return AdminGradeItem(
        submission_id=sub.id,
        **submission_file_fields(sub),
        **flag_and_scan_fields(sub, None),
        student_id=sub.student_id,
        student_id_str=student.student_id_str if student else None,
        student_name=student.name if student else "Unknown",
        student_email=student.email if student else "Unknown",
        assignment_id=sub.assignment_id,
        max_marks=assignment.max_marks,
        submission_status=sub.status.value,
        submitted_at=sub.submitted_at,
    )


# ── System Admin Portal Endpoints ─────────────────────────────────────────────

@app.get("/admin/stats", response_model=AdminStatsResponse, tags=["Admin Portal"])
async def get_admin_stats(
    session: AsyncSession = Depends(get_db),
    admin_user: Student = Depends(require_admin),
):
    """Returns platform-wide statistics for the admin dashboard."""
    total_users = (await session.execute(select(func.count(Student.id)))).scalar() or 0
    total_admins = (await session.execute(select(func.count(Student.id)).where(Student.role == UserRole.admin))).scalar() or 0
    total_students = total_users - total_admins
    total_classes = (await session.execute(select(func.count(Class.id)))).scalar() or 0
    total_assignments = (await session.execute(select(func.count(Assignment.id)))).scalar() or 0
    total_submissions = (await session.execute(select(func.count(Submission.id)))).scalar() or 0
    total_graded = (await session.execute(select(func.count(Grade.id)))).scalar() or 0

    # Distinct instructors count
    distinct_teachers = (await session.execute(select(func.count(func.distinct(Class.teacher_id))))).scalar() or 0

    return AdminStatsResponse(
        total_users=total_users,
        total_students=total_students,
        total_admins=total_admins,
        total_instructors=distinct_teachers,
        total_classes=total_classes,
        total_assignments=total_assignments,
        total_submissions=total_submissions,
        total_graded=total_graded,
    )


@app.get("/admin/users", response_model=List[AdminUserItem], tags=["Admin Portal"])
async def get_admin_users(
    search: Optional[str] = None,
    role: Optional[str] = None,
    session: AsyncSession = Depends(get_db),
    admin_user: Student = Depends(require_admin),
):
    """
    Returns all registered users in the database with their metadata and statistics.
    Supports filtering by search query and role (admin or user).
    """
    stmt = select(Student)

    if role and role != "all":
        if role in ("user", "student"):
            stmt = stmt.where(Student.role != UserRole.admin)
        elif role == "admin":
            stmt = stmt.where(Student.role == UserRole.admin)

    if search and search.strip():
        q = f"%{search.strip().lower()}%"
        stmt = stmt.where(
            or_(
                func.lower(Student.name).like(q),
                func.lower(Student.email).like(q),
                func.lower(Student.student_id_str).like(q),
                func.cast(Student.id, String).like(q),
            )
        )

    stmt = stmt.order_by(Student.student_id_str.asc(), Student.id.asc())
    res = await session.execute(stmt)
    users = res.scalars().all()

    user_items = []
    for u in users:
        # Count enrolled classes
        enrolled_res = await session.execute(
            select(func.count(ClassEnrollment.id)).where(ClassEnrollment.student_id == u.id)
        )
        enrolled_count = enrolled_res.scalar() or 0

        # Count teaching classes
        teaching_res = await session.execute(
            select(func.count(Class.id)).where(Class.teacher_id == u.id)
        )
        teaching_count = teaching_res.scalar() or 0

        # Count submissions
        subs_res = await session.execute(
            select(func.count(Submission.id)).where(Submission.student_id == u.id)
        )
        subs_count = subs_res.scalar() or 0

        user_items.append(
            AdminUserItem(
                id=u.id,
                name=u.name,
                first_name=u.first_name,
                last_name=u.last_name,
                email=u.email,
                student_id_str=u.student_id_str,
                role="admin" if u.role == UserRole.admin else "user",
                created_at=u.created_at,
                enrolled_classes_count=enrolled_count,
                teaching_classes_count=teaching_count,
                submissions_count=subs_count,
            )
        )

    def get_user_sort_key(u: AdminUserItem):
        raw_id = (u.student_id_str or str(u.id or "")).strip()
        if raw_id.isdigit():
            return (1, int(raw_id), (u.email or "").lower())
        else:
            return (0, raw_id.lower(), (u.email or "").lower())

    user_items.sort(key=get_user_sort_key)
    return user_items


@app.put("/admin/users/{user_id}", response_model=AdminUserItem, tags=["Admin Portal"])
async def admin_update_user(
    user_id: int,
    payload: AdminUpdateUserRequest,
    session: AsyncSession = Depends(get_db),
    admin_user: Student = Depends(require_admin),
):
    """
    Allows an administrator to edit a user's first name, last name, and student ID / roll number.
    Automatically updates the user's full name.
    """
    target_user = await session.get(Student, user_id)
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    if payload.first_name is not None:
        fn = payload.first_name.strip()
        if fn and fn[0].isdigit():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="First name cannot start with a number.",
            )
        target_user.first_name = fn

    if payload.last_name is not None:
        ln = payload.last_name.strip()
        if ln and ln[0].isdigit():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Last name cannot start with a number.",
            )
        target_user.last_name = ln

    if payload.student_id_str is not None:
        target_user.student_id_str = payload.student_id_str.strip()

    full_name = f"{target_user.first_name or ''} {target_user.last_name or ''}".strip()
    if full_name:
        target_user.name = full_name

    await session.commit()
    await session.refresh(target_user)

    enrolled_res = await session.execute(
        select(func.count(ClassEnrollment.id)).where(ClassEnrollment.student_id == target_user.id)
    )
    enrolled_count = enrolled_res.scalar() or 0

    teaching_res = await session.execute(
        select(func.count(Class.id)).where(Class.teacher_id == target_user.id)
    )
    teaching_count = teaching_res.scalar() or 0

    subs_res = await session.execute(
        select(func.count(Submission.id)).where(Submission.student_id == target_user.id)
    )
    subs_count = subs_res.scalar() or 0

    logger.info("Admin %s updated user #%d (%s)", admin_user.email, target_user.id, target_user.name)

    return AdminUserItem(
        id=target_user.id,
        name=target_user.name,
        first_name=target_user.first_name,
        last_name=target_user.last_name,
        email=target_user.email,
        student_id_str=target_user.student_id_str,
        role="admin" if target_user.role == UserRole.admin else "user",
        created_at=target_user.created_at,
        enrolled_classes_count=enrolled_count,
        teaching_classes_count=teaching_count,
        submissions_count=subs_count,
    )


@app.delete("/admin/users/{user_id}", tags=["Admin Portal"])
async def delete_user(
    user_id: int,
    session: AsyncSession = Depends(get_db),
    admin_user: Student = Depends(require_admin),
):
    """Deletes a user from the system. (Admin cannot delete themselves)."""
    if user_id == admin_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot delete your own admin account.",
        )

    target_user = await session.get(Student, user_id)
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # 1. If user is a teacher of classes, delete those classes (which cascades to assignments & submissions)
    teaching_classes = (
        await session.execute(select(Class).where(Class.teacher_id == user_id))
    ).scalars().all()
    for tc in teaching_classes:
        await session.delete(tc)

    # 2. Delete user's enrollments and submissions
    await session.execute(delete(ClassEnrollment).where(ClassEnrollment.student_id == user_id))
    
    # Submissions and their linked Grades (cascade="all, delete-orphan")
    user_submissions = (
        await session.execute(select(Submission).where(Submission.student_id == user_id))
    ).scalars().all()
    for sub in user_submissions:
        await session.delete(sub)

    # 3. Delete student record
    await session.delete(target_user)
    await session.commit()

    logger.info("Admin %s deleted user ID %d (%s)", admin_user.email, user_id, target_user.email)
    return {"message": f"User {target_user.name} ({target_user.email}) deleted successfully."}


@app.get("/admin/classes", response_model=List[AdminClassItem], tags=["Admin Portal"])
async def get_admin_classes(
    session: AsyncSession = Depends(get_db),
    admin_user: Student = Depends(require_admin),
):
    """Returns all classes across the system with teacher and student counts."""
    classes = (await session.execute(select(Class).order_by(Class.created_at.desc()))).scalars().all()

    class_items = []
    for c in classes:
        teacher = await session.get(Student, c.teacher_id)
        teacher_name = teacher.name if teacher else "Unknown Faculty"
        teacher_email = teacher.email if teacher else "N/A"

        student_count = (await session.execute(
            select(func.count(ClassEnrollment.id)).where(ClassEnrollment.class_id == c.id)
        )).scalar() or 0

        assignment_count = (await session.execute(
            select(func.count(Assignment.id)).where(Assignment.class_id == c.id)
        )).scalar() or 0

        class_items.append(
            AdminClassItem(
                id=c.id,
                name=c.name,
                section=c.section,
                code=c.code,
                color=c.color,
                teacher_id=c.teacher_id,
                teacher_name=teacher_name,
                teacher_email=teacher_email,
                student_count=student_count,
                assignment_count=assignment_count,
                created_at=c.created_at,
            )
        )

    return class_items


@app.get("/admin/submissions", response_model=List[AdminSubmissionItem], tags=["Admin Portal"])
async def get_admin_submissions(
    session: AsyncSession = Depends(get_db),
    admin_user: Student = Depends(require_admin),
):
    """Returns all student submissions across all courses with grade info."""
    stmt = (
        select(Submission)
        .order_by(Submission.submitted_at.desc())
        .limit(100)
    )
    submissions = (await session.execute(stmt)).scalars().all()

    sub_items = []
    for s in submissions:
        student = await session.get(Student, s.student_id)
        assignment = await session.get(Assignment, s.assignment_id)
        cls = await session.get(Class, assignment.class_id) if assignment and assignment.class_id else None
        grade = (await session.execute(
            select(Grade).where(Grade.submission_id == s.id)
        )).scalar_one_or_none()

        sub_items.append(
            AdminSubmissionItem(
                id=s.id,
                assignment_id=s.assignment_id,
                assignment_title=assignment.title if assignment else "Unknown Assignment",
                class_id=cls.id if cls else 0,
                class_name=cls.name if cls else "Unknown Class",
                student_id=s.student_id,
                student_name=student.name if student else "Unknown Student",
                student_email=student.email if student else "N/A",
                file_name=s.original_filename or os.path.basename(s.file_path),
                status=s.status.value,
                marks=grade.marks if grade else None,
                max_marks=assignment.max_marks if assignment else None,
                flagged=grade.flagged if grade else False,
                submitted_at=s.submitted_at,
                graded_at=grade.graded_at if grade else None,
            )
        )

    return sub_items

