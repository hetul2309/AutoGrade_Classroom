"""
Access to assignments' private fields, and how the admin role is granted.
Like test_api.py, these write to the database named by DATABASE_URL.
No email is sent and no Google token is really verified.
"""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, func, select

from app import main
from app.auth import create_access_token, hash_password, verify_password
from app.database import AsyncSessionLocal, engine
from app.email_service import _OTP_STORE, store_otp
from app.main import app
from app.models import (
    Assignment,
    Class,
    ClassEnrollment,
    ClassTeacher,
    Student,
    Submission,
    UserRole,
)

PRIVATE = {
    "rubric_text": "SECRET-RUBRIC",
    "llm_prompt": "SECRET-PROMPT",
    "plagiarism_policy": "SECRET-POLICY",
}


@pytest_asyncio.fixture
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as c:
        yield c
    await engine.dispose()


def headers(user: Student) -> dict:
    token = create_access_token(data={"sub": str(user.id), "role": user.role.value})
    return {"Authorization": f"Bearer {token}"}


def assignment(class_id):
    return Assignment(
        class_id=class_id,
        title="Security",
        description="public description",
        deadline=datetime.now(timezone.utc) + timedelta(days=2),
        **PRIVATE,
    )


@pytest_asyncio.fixture
async def world(client):
    """A class with its people, a second class, and an assignment without a class."""
    tag = uuid.uuid4().hex[:8]
    roles = {
        "admin": UserRole.admin,
        "owner": UserRole.student,
        "co_teacher": UserRole.student,
        "student": UserRole.student,
        "other_teacher": UserRole.student,  # teaches the second class only
        "outsider": UserRole.student,
    }
    async with AsyncSessionLocal() as session:
        users = {
            name: Student(name=name, email=f"{name}_{tag}@course.edu", hashed_password="x", role=role)
            for name, role in roles.items()
        }
        session.add_all(users.values())
        await session.flush()
        cls = Class(name="c", section="", code=f"A{tag}"[:10], teacher_id=users["owner"].id)
        other = Class(name="o", section="", code=f"B{tag}"[:10], teacher_id=users["other_teacher"].id)
        session.add_all([cls, other])
        await session.flush()
        session.add(ClassTeacher(class_id=cls.id, teacher_id=users["co_teacher"].id))
        session.add(ClassEnrollment(class_id=cls.id, student_id=users["student"].id))
        in_class, in_other, classless = assignment(cls.id), assignment(other.id), assignment(None)
        session.add_all([in_class, in_other, classless])
        await session.commit()

    yield SimpleNamespace(
        client=client, cls=cls.id, other=other.id, aid=in_class.id,
        other_aid=in_other.id, classless_aid=classless.id, **users,
    )

    async with AsyncSessionLocal() as session:
        class_ids = [cls.id, other.id]
        await session.execute(delete(Assignment).where(
            Assignment.class_id.in_(class_ids) | (Assignment.id == classless.id)
        ))
        await session.execute(delete(Class).where(Class.id.in_(class_ids)))
        await session.execute(delete(Student).where(Student.id.in_([u.id for u in users.values()])))
        await session.commit()


def assert_no_secrets(response, where):
    for secret in PRIVATE.values():
        assert secret not in response.text, f"{where} leaked {secret}"


async def listed(world, user):
    resp = await world.client.get("/assignments", headers=headers(user))
    assert resp.status_code == 200, resp.text
    return {a["id"]: a for a in resp.json()}


def private_of(item):
    return {key: item[key] for key in PRIVATE}


HIDDEN = {"rubric_text": "", "llm_prompt": None, "plagiarism_policy": None}


# ── Private assignment fields ─────────────────────────────────────────────────

@pytest.mark.parametrize("who, sees", [
    ("admin", {"aid", "other_aid", "classless_aid"}),
    ("owner", {"aid"}),
    ("co_teacher", {"aid"}),
    ("other_teacher", {"other_aid"}),
    ("student", set()),
    ("outsider", set()),
])
async def test_list_shows_private_fields_only_to_that_class_teachers(world, who, sees):
    items = await listed(world, getattr(world, who))
    for name in ("aid", "other_aid", "classless_aid"):
        item = items[getattr(world, name)]
        assert private_of(item) == (PRIVATE if name in sees else HIDDEN), name


@pytest.mark.parametrize("who, target, code, private", [
    ("admin", "aid", 200, True),
    ("owner", "aid", 200, True),
    ("co_teacher", "aid", 200, True),
    ("student", "aid", 200, False),
    ("outsider", "aid", 403, False),
    ("other_teacher", "aid", 403, False),
    ("student", "other_aid", 403, False),
    ("student", "classless_aid", 403, False),
    ("owner", "classless_aid", 403, False),
    ("admin", "classless_aid", 200, True),
])
async def test_get_one_assignment(world, who, target, code, private):
    resp = await world.client.get(
        f"/assignments/{getattr(world, target)}", headers=headers(getattr(world, who))
    )
    assert resp.status_code == code, resp.text
    if code == 200:
        assert private_of(resp.json()) == (PRIVATE if private else HIDDEN)
        assert resp.json()["allowed_file_types"] == [".ipynb"]
    else:
        assert_no_secrets(resp, "403 body")


async def test_get_missing_assignment_is_404(world):
    resp = await world.client.get("/assignments/999999999", headers=headers(world.student))
    assert resp.status_code == 404


async def test_no_get_route_shows_a_student_private_fields(world):
    """Calls every GET route, trying every known id for each path parameter."""
    async with AsyncSessionLocal() as session:
        submission = Submission(
            assignment_id=world.aid, student_id=world.student.id, file_path="x.ipynb"
        )
        session.add(submission)
        await session.commit()
    ids = [world.aid, world.other_aid, world.classless_aid, world.cls, world.other, submission.id]

    called = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods:
            continue
        params = list(route.param_convertors)
        for value in ids if params else [None]:
            url = route.path.format(**{p: value for p in params})
            resp = await world.client.get(url, headers=headers(world.student))
            assert resp.status_code < 500, url
            assert_no_secrets(resp, url)
            called.add(route.path)

    assert {
        "/assignments", "/assignments/{id}", "/classes/{id}/assignments", "/students/me/grades",
    } <= called


@pytest.mark.parametrize("who", ["student", "outsider", "other_teacher"])
async def test_no_write_route_shows_private_fields_to_non_teachers(world, who):
    user = headers(getattr(world, who))
    form = {"title": "T", "description": "D", "deadline": "2030-01-01T00:00:00Z"}
    requests = []
    for aid in (world.aid, world.classless_aid):
        for method in ("patch", "put"):
            # An empty update changes nothing but used to return the assignment.
            requests.append((method, f"/assignments/{aid}", {"json": {}}))
        requests += [
            ("post", f"/admin/assignments/{aid}/publish-results", {}),
            ("post", f"/admin/assignments/{aid}/unpublish-results", {}),
            ("delete", f"/assignments/{aid}", {}),
        ]
    requests += [
        ("post", f"/classes/{world.cls}/assignments", {"data": form}),
        ("post", "/admin/assignments", {"json": {**form, "class_id": world.cls}}),
        ("post", "/admin/assignments", {"json": form}),
    ]
    for method, url, kwargs in requests:
        resp = await getattr(world.client, method)(url, headers=user, **kwargs)
        assert resp.status_code == 403, f"{method} {url}: {resp.status_code}"
        assert_no_secrets(resp, url)


@pytest.mark.parametrize("who, target", [
    ("owner", "aid"), ("co_teacher", "aid"), ("admin", "aid"), ("admin", "classless_aid"),
])
async def test_teachers_still_update_assignments(world, who, target):
    resp = await world.client.patch(
        f"/assignments/{getattr(world, target)}", json={}, headers=headers(getattr(world, who))
    )
    assert resp.status_code == 200, resp.text
    assert private_of(resp.json()) == PRIVATE


async def test_class_list_hides_private_fields_from_student(world):
    url = f"/classes/{world.cls}/assignments"
    [item] = (await world.client.get(url, headers=headers(world.student))).json()
    assert private_of(item) == HIDDEN
    [item] = (await world.client.get(url, headers=headers(world.co_teacher))).json()
    assert private_of(item) == PRIVATE


# ── Admin role ────────────────────────────────────────────────────────────────

ADMIN_PASSWORD = "operator-password"


@pytest_asyncio.fixture
async def admin_email(client, monkeypatch):
    email = f"boss_{uuid.uuid4().hex[:8]}@course.edu"
    monkeypatch.setattr(main.settings, "ADMIN_EMAIL", email)
    monkeypatch.setattr(main.settings, "ADMIN_PASSWORD", ADMIN_PASSWORD)
    monkeypatch.setattr(main.settings, "GOOGLE_CLIENT_ID", "test-client-id")
    yield email
    _OTP_STORE.pop((email, "signup"), None)
    async with AsyncSessionLocal() as session:
        await session.execute(delete(Student).where(func.lower(Student.email) == email))
        await session.commit()


async def account(email):
    async with AsyncSessionLocal() as session:
        stmt = select(Student).where(func.lower(Student.email) == email)
        return (await session.execute(stmt)).scalar_one_or_none()


async def add_account(email, role, password):
    async with AsyncSessionLocal() as session:
        session.add(Student(name="n", email=email, role=role, hashed_password=hash_password(password)))
        await session.commit()


def signup(email, **extra):
    return {
        "first_name": "A", "last_name": "B", "email": email, "student_id": "",
        "password": "mine1234", "confirm_password": "mine1234", **extra,
    }


def login(client, email, password):
    return client.post("/auth/login", json={"email": email, "password": password})


@pytest.mark.parametrize("path", ["/auth/register", "/auth/signup"])
async def test_admin_signup_needs_the_emailed_code(client, admin_email, path):
    for extra in ({}, {"otp": "000000"}):
        resp = await client.post(path, json=signup(admin_email.upper(), **extra))
        assert resp.status_code == 403, resp.text
    store_otp(admin_email, "signup", "123456")
    assert (await client.post(path, json=signup(admin_email, otp="654321"))).status_code == 403
    assert await account(admin_email) is None

    resp = await client.post(path, json=signup(admin_email, otp="123456"))
    assert resp.status_code == 201, resp.text
    assert resp.json()["role"] == "admin"
    assert (admin_email, "signup") not in _OTP_STORE


async def test_password_reset_code_does_not_work_for_signup(client, admin_email):
    store_otp(admin_email, "forgot_password", "123456")
    resp = await client.post("/auth/register", json=signup(admin_email, otp="123456"))
    assert resp.status_code == 403
    _OTP_STORE.pop((admin_email, "forgot_password"), None)


async def test_other_signups_are_unchanged(client, admin_email):
    email = f"plain_{uuid.uuid4().hex[:8]}@course.edu"
    resp = await client.post("/auth/register", json=signup(email))
    assert resp.status_code == 201, resp.text
    assert resp.json()["role"] == "student"
    async with AsyncSessionLocal() as session:
        await session.execute(delete(Student).where(Student.email == email))
        await session.commit()


async def test_admin_password_creates_the_admin(client, admin_email):
    assert (await login(client, admin_email, "wrong")).status_code == 401
    resp = await login(client, admin_email, ADMIN_PASSWORD)
    assert resp.json()["role"] == "admin"


async def test_existing_admin_keeps_both_passwords(client, admin_email):
    await add_account(admin_email, UserRole.admin, "own-password")
    for password in ("own-password", ADMIN_PASSWORD, "own-password"):
        resp = await login(client, admin_email, password)
        assert resp.json()["role"] == "admin", password


async def test_account_password_alone_does_not_promote(client, admin_email):
    await add_account(admin_email, UserRole.student, "squatter")
    resp = await login(client, admin_email, "squatter")
    assert resp.status_code == 200
    assert resp.json()["role"] == "student"
    assert (await account(admin_email)).role == UserRole.student

    resp = await login(client, admin_email, ADMIN_PASSWORD)
    assert resp.json()["role"] == "admin"
    assert (await login(client, admin_email, "squatter")).status_code == 401


def fake_google(monkeypatch, email, verified=True):
    claims = {"email": email, "name": "Boss"}
    if verified is not None:
        claims["email_verified"] = verified
    monkeypatch.setattr(main.id_token, "verify_oauth2_token", lambda *a, **k: claims)


def google(client):
    return client.post("/auth/google", json={"credential": "token"})


async def test_google_verified_admin_email_gets_admin(client, admin_email, monkeypatch):
    fake_google(monkeypatch, admin_email)
    assert (await google(client)).json()["role"] == "admin"


@pytest.mark.parametrize("verified", [False, None])
@pytest.mark.parametrize("existing", [None, UserRole.student, UserRole.admin])
async def test_google_unverified_admin_email_is_rejected(
    client, admin_email, monkeypatch, verified, existing
):
    if existing:
        await add_account(admin_email, existing, "pw")
    fake_google(monkeypatch, admin_email, verified)
    assert (await google(client)).status_code == 401
    user = await account(admin_email)
    assert (user and user.role) == existing


async def test_google_promotion_removes_the_old_password(client, admin_email, monkeypatch):
    await add_account(admin_email, UserRole.student, "squatter")
    fake_google(monkeypatch, admin_email)
    assert (await google(client)).json()["role"] == "admin"
    assert not verify_password("squatter", (await account(admin_email)).hashed_password)


@pytest.mark.parametrize("existing, role", [
    (None, "student"), (UserRole.student, "student"), (UserRole.admin, "admin"),
])
async def test_google_without_client_id_grants_nothing_new(
    client, admin_email, monkeypatch, existing, role
):
    monkeypatch.setattr(main.settings, "GOOGLE_CLIENT_ID", "")
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    if existing:
        await add_account(admin_email, existing, "pw")
    fake_google(monkeypatch, admin_email)
    assert (await google(client)).json()["role"] == role
    if existing:
        assert verify_password("pw", (await account(admin_email)).hashed_password)
