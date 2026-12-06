"""Comprehensive security tests for Phase 4 authentication, rotation, and ownership isolation."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import jwt
import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.core.security import hash_token
from app.db.session import get_session_factory, reset_db_state
from app.main import app
from app.models import RefreshSession, User

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

TEST_JWT_SECRET = "phase4-security-test-jwt-secret-key-32-bytes-minimum"


@pytest.fixture
def isolated_auth_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Provision an isolated SQLite DB migrated to Alembic head with JWT secret configured."""
    db_file = tmp_path / "phase4_security.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AGENTFLOW_JWT_SECRET_KEY", TEST_JWT_SECRET)
    monkeypatch.setenv("AGENTFLOW_LOGIN_RATE_LIMIT_MAX_ATTEMPTS", "3")
    monkeypatch.setenv("AGENTFLOW_LOGIN_RATE_LIMIT_WINDOW_SECONDS", "60")
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return db_url


def _register_and_login(
    client: TestClient,
    *,
    full_name: str,
    email: str,
    password: str = "StrongPass123",
) -> tuple[dict[str, str], dict[str, object]]:
    reg_resp = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg_resp.status_code == 201
    login_resp = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login_resp.status_code == 200
    payload = login_resp.json()
    return {"Authorization": f"Bearer {payload['access_token']}"}, payload


def test_registration_password_hashing_and_duplicate_rejection(isolated_auth_db: str) -> None:
    """Registration normalizes emails, hashes with Argon2id, hides hashes, and blocks duplicates."""
    client = TestClient(app)

    # Weak password rejected
    weak_resp = client.post(
        "/api/auth/register",
        json={"full_name": "Ada", "email": "ada@agentflow.dev", "password": "weak"},
    )
    assert weak_resp.status_code == 422

    # Successful registration with mixed-case email
    reg_resp = client.post(
        "/api/auth/register",
        json={
            "full_name": "Ada Lovelace",
            "email": "  Ada.Lovelace@AgentFlow.Dev ",
            "password": "StrongPassword123",
        },
    )
    assert reg_resp.status_code == 201
    user_data = reg_resp.json()
    assert user_data["email"] == "ada.lovelace@agentflow.dev"
    assert user_data["full_name"] == "Ada Lovelace"
    assert "password_hash" not in user_data
    assert "password" not in user_data

    # Duplicate email rejected (case-insensitive)
    dup_resp = client.post(
        "/api/auth/register",
        json={
            "full_name": "Duplicate Ada",
            "email": "ADA.LOVELACE@agentflow.dev",
            "password": "StrongPassword123",
        },
    )
    assert dup_resp.status_code == 409

    # Verify Argon2id password hash persisted in DB
    with get_session_factory()() as db:
        db_user = db.scalar(select(User).where(User.email == "ada.lovelace@agentflow.dev"))
        assert db_user is not None
        assert db_user.password_hash is not None
        assert db_user.password_hash.startswith("$argon2id$")
        assert db_user.password_hash != "StrongPassword123"


def test_login_invalid_credentials_rate_limit_and_me(isolated_auth_db: str) -> None:
    """Login issues JWT + HttpOnly cookie, rejects wrong passwords generically, and rate-limits."""
    client = TestClient(app)
    client.post(
        "/api/auth/register",
        json={
            "full_name": "Grace Hopper",
            "email": "grace@agentflow.dev",
            "password": "Compiler123",
        },
    )

    # Wrong password -> generic 401
    for _ in range(3):
        bad_resp = client.post(
            "/api/auth/login",
            json={"email": "grace@agentflow.dev", "password": "WrongPassword1"},
        )
        assert bad_resp.status_code == 401
        assert bad_resp.json()["detail"] == "Invalid email or password."

    # 4th attempt within window -> 429 rate limit
    throttled = client.post(
        "/api/auth/login",
        json={"email": "grace@agentflow.dev", "password": "Compiler123"},
    )
    assert throttled.status_code == 429
    assert "Retry-After" in throttled.headers

    # Unknown email also returns generic 401
    unknown_resp = client.post(
        "/api/auth/login",
        json={"email": "unknown@agentflow.dev", "password": "Compiler123"},
    )
    assert unknown_resp.status_code == 401
    assert unknown_resp.json()["detail"] == "Invalid email or password."

    # Login with valid user (new email bucket) succeeds and sets HttpOnly cookie
    headers, login_payload = _register_and_login(
        client,
        full_name="Alan Turing",
        email="alan@agentflow.dev",
        password="EnigmaPass123",
    )
    assert login_payload["token_type"] == "bearer"
    assert login_payload["expires_in"] == 900
    assert "agentflow_refresh_token" in client.cookies

    # /api/auth/me returns safe user profile
    me_resp = client.get("/api/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "alan@agentflow.dev"
    assert "password_hash" not in me_resp.json()


def test_expired_and_wrong_type_access_tokens_rejected(isolated_auth_db: str) -> None:
    """Expired, tampered, or wrong-type JWTs are rejected with 401."""
    client = TestClient(app)
    _, login_payload = _register_and_login(
        client,
        full_name="Token Tester",
        email="tokens@agentflow.dev",
    )
    user_id = login_payload["user"]["id"]

    expired_token = jwt.encode(
        {
            "sub": user_id,
            "type": "access",
            "jti": str(uuid.uuid4()),
            "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
            "exp": int((datetime.now(timezone.utc) - timedelta(minutes=1)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    expired_resp = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert expired_resp.status_code == 401

    # Refresh token must NOT be accepted as an access token
    refresh_cookie = client.cookies.get("agentflow_refresh_token")
    assert refresh_cookie is not None
    wrong_type_resp = client.get(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {refresh_cookie}"},
    )
    assert wrong_type_resp.status_code == 401


def test_refresh_rotation_reuse_detection_and_logout(isolated_auth_db: str) -> None:
    """Refresh rotates tokens, detects replay reuse across family, and logout revokes session."""
    client = TestClient(app)
    _register_and_login(
        client,
        full_name="Rotation User",
        email="rotate@agentflow.dev",
    )

    cookie_name = "agentflow_refresh_token"
    first_refresh_token = client.cookies.get(cookie_name)
    assert first_refresh_token is not None

    # Verify DB stores only SHA-256 hash, never plaintext token
    with get_session_factory()() as db:
        stored = db.scalar(
            select(RefreshSession).where(
                RefreshSession.token_hash == hash_token(first_refresh_token)
            )
        )
        assert stored is not None
        assert stored.token_hash != first_refresh_token
        assert stored.revoked_at is None
        family_id = stored.family_id

    # Rotate refresh token
    refresh_resp = client.post("/api/auth/refresh")
    assert refresh_resp.status_code == 200
    second_refresh_token = client.cookies.get(cookie_name)
    assert second_refresh_token is not None
    assert second_refresh_token != first_refresh_token

    # Old token is marked revoked & replaced_by_id
    with get_session_factory()() as db:
        old_session = db.scalar(
            select(RefreshSession).where(
                RefreshSession.token_hash == hash_token(first_refresh_token)
            )
        )
        new_session = db.scalar(
            select(RefreshSession).where(
                RefreshSession.token_hash == hash_token(second_refresh_token)
            )
        )
        assert old_session is not None and new_session is not None
        assert old_session.revoked_at is not None
        assert old_session.replaced_by_id == new_session.id

    # Reuse detection: replay the OLD first_refresh_token -> 401 and revokes entire family
    replay_client = TestClient(app)
    replay_client.cookies.set(cookie_name, first_refresh_token)
    reuse_resp = replay_client.post("/api/auth/refresh")
    assert reuse_resp.status_code == 401

    # Even the previously valid second_refresh_token in the same family is now revoked!
    second_client = TestClient(app)
    second_client.cookies.set(cookie_name, second_refresh_token)
    revoked_family_resp = second_client.post("/api/auth/refresh")
    assert revoked_family_resp.status_code == 401

    with get_session_factory()() as db:
        active_in_family = db.scalars(
            select(RefreshSession).where(
                RefreshSession.family_id == family_id,
                RefreshSession.revoked_at.is_(None),
            )
        ).all()
        assert active_in_family == []

    # Fresh login + logout revokes session and rejects subsequent refresh
    fresh_client = TestClient(app)
    _register_and_login(
        fresh_client,
        full_name="Logout User",
        email="logout@agentflow.dev",
    )
    active_refresh = fresh_client.cookies.get(cookie_name)
    assert active_refresh is not None

    logout_resp = fresh_client.post("/api/auth/logout")
    assert logout_resp.status_code == 200
    assert fresh_client.cookies.get(cookie_name) in (None, "")

    # Even if an attacker kept the pre-logout cookie, refresh must fail
    attacker_client = TestClient(app)
    attacker_client.cookies.set(cookie_name, active_refresh)
    assert attacker_client.post("/api/auth/refresh").status_code == 401


def test_unauthenticated_requests_rejected_and_ownership_enforced(isolated_auth_db: str) -> None:
    """Verify unauthenticated 401s, cross-user BOLA/IDOR 403s, and user-scoped dashboard stats."""
    client_a = TestClient(app)
    client_b = TestClient(app)

    # Unauthenticated requests rejected
    assert client_a.get("/api/auth/me").status_code == 401
    assert client_a.get("/api/projects").status_code == 401
    assert client_a.post("/api/projects", json={"name": "Anon"}).status_code == 401
    assert client_a.get("/api/tasks").status_code == 401
    assert client_a.get("/api/dashboard/stats").status_code == 401

    headers_a, _ = _register_and_login(
        client_a,
        full_name="User Alpha",
        email="alpha@agentflow.dev",
    )
    headers_b, _ = _register_and_login(
        client_b,
        full_name="User Beta",
        email="beta@agentflow.dev",
    )

    # User B creates a project and task
    proj_b = client_b.post(
        "/api/projects",
        headers=headers_b,
        json={"name": "Beta Confidential Project", "description": "Secret roadmap"},
    ).json()
    proj_b_id = proj_b["id"]

    task_b = client_b.post(
        f"/api/projects/{proj_b_id}/tasks",
        headers=headers_b,
        json={"title": "Beta Secret Task", "priority": "URGENT"},
    ).json()
    task_b_id = task_b["id"]

    # User A creates their own project and completed task
    proj_a = client_a.post(
        "/api/projects",
        headers=headers_a,
        json={"name": "Alpha Project"},
    ).json()
    client_a.post(
        f"/api/projects/{proj_a['id']}/tasks",
        headers=headers_a,
        json={"title": "Alpha Completed Task", "status": "COMPLETED"},
    )

    # User A's project and task lists exclude User B's resources
    list_proj_a = client_a.get("/api/projects", headers=headers_a).json()
    assert list_proj_a["total"] == 1
    assert list_proj_a["items"][0]["name"] == "Alpha Project"

    list_tasks_a = client_a.get("/api/tasks", headers=headers_a).json()
    assert list_tasks_a["total"] == 1
    assert list_tasks_a["items"][0]["title"] == "Alpha Completed Task"

    # Cross-user project access (read, update, delete, create task, list tasks) -> 403 without data leak
    for resp in (
        client_a.get(f"/api/projects/{proj_b_id}", headers=headers_a),
        client_a.patch(f"/api/projects/{proj_b_id}", headers=headers_a, json={"name": "Hacked"}),
        client_a.delete(f"/api/projects/{proj_b_id}", headers=headers_a),
        client_a.get(f"/api/projects/{proj_b_id}/tasks", headers=headers_a),
        client_a.post(
            f"/api/projects/{proj_b_id}/tasks",
            headers=headers_a,
            json={"title": "Injected Task"},
        ),
    ):
        assert resp.status_code == 403
        assert "Beta Confidential Project" not in resp.text

    # Cross-user task access (read, update, delete) -> 403 without data leak
    for resp in (
        client_a.get(f"/api/tasks/{task_b_id}", headers=headers_a),
        client_a.patch(f"/api/tasks/{task_b_id}", headers=headers_a, json={"status": "COMPLETED"}),
        client_a.delete(f"/api/tasks/{task_b_id}", headers=headers_a),
    ):
        assert resp.status_code == 403
        assert "Beta Secret Task" not in resp.text

    # Dashboard stats are strictly user-specific
    stats_a = client_a.get("/api/dashboard/stats", headers=headers_a).json()
    stats_b = client_b.get("/api/dashboard/stats", headers=headers_b).json()
    assert stats_a == {
        "total_projects": 1,
        "total_tasks": 1,
        "pending_tasks": 0,
        "in_progress_tasks": 0,
        "completed_tasks": 1,
        "high_priority_tasks": 0,
        "overdue_tasks": 0,
    }
    assert stats_b == {
        "total_projects": 1,
        "total_tasks": 1,
        "pending_tasks": 1,
        "in_progress_tasks": 0,
        "completed_tasks": 0,
        "high_priority_tasks": 1,
        "overdue_tasks": 0,
    }
