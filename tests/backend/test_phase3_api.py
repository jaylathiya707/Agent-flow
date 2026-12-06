"""Comprehensive API tests for Phase 3 Project, Task, and Dashboard endpoints (with Phase 4 auth)."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest

from app.core.config import get_settings
from app.db.session import reset_db_state
from app.main import app

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

TEST_JWT_SECRET = "phase3-test-jwt-secret-key-at-least-32-bytes-long"


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Provision an isolated temporary SQLite database migrated to Alembic head."""
    db_file = tmp_path / "phase3_test.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AGENTFLOW_JWT_SECRET_KEY", TEST_JWT_SECRET)
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return db_url


@pytest.fixture
def auth_client(isolated_db: str) -> tuple[TestClient, dict[str, str]]:
    """Return a TestClient and Bearer auth headers for a registered user."""
    client = TestClient(app)
    reg = client.post(
        "/api/auth/register",
        json={
            "full_name": "Phase 3 Tester",
            "email": "phase3@agentflow.dev",
            "password": "StrongPassword123",
        },
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={
            "email": "phase3@agentflow.dev",
            "password": "StrongPassword123",
        },
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    return client, {"Authorization": f"Bearer {token}"}


def test_project_crud_and_task_count_persistence(
    auth_client: tuple[TestClient, dict[str, str]],
) -> None:
    """Verify Project CRUD, task_count aggregation, persistence, and cascade deletion."""
    client, headers = auth_client

    # Empty list initially
    empty_resp = client.get("/api/projects", headers=headers)
    assert empty_resp.status_code == 200
    assert empty_resp.json()["total"] == 0
    assert empty_resp.json()["items"] == []

    # Create project (owned by authenticated user)
    create_resp = client.post(
        "/api/projects",
        headers=headers,
        json={"name": "Adaptive Planner", "description": "Core planner tasks"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    project_id = created["id"]
    assert created["name"] == "Adaptive Planner"
    assert created["task_count"] == 0

    # Add a task to verify task_count updates
    task_resp = client.post(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        json={"title": "Implement graph node"},
    )
    assert task_resp.status_code == 201

    # Reset engine/session cache to prove persistence from disk
    reset_db_state()

    list_resp = client.get("/api/projects", headers=headers)
    assert list_resp.status_code == 200
    list_data = list_resp.json()
    assert list_data["total"] == 1
    assert list_data["items"][0]["task_count"] == 1

    detail_resp = client.get(f"/api/projects/{project_id}", headers=headers)
    assert detail_resp.status_code == 200
    assert detail_resp.json()["task_count"] == 1

    # Update project
    patch_resp = client.patch(
        f"/api/projects/{project_id}",
        headers=headers,
        json={"name": "Adaptive Planner v2", "is_archived": True},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["name"] == "Adaptive Planner v2"
    assert patch_resp.json()["is_archived"] is True

    # Delete project (cascades task)
    delete_resp = client.delete(f"/api/projects/{project_id}", headers=headers)
    assert delete_resp.status_code == 204
    assert client.get(f"/api/projects/{project_id}", headers=headers).status_code == 404
    assert client.get("/api/tasks", headers=headers).json()["total"] == 0


def test_task_crud_and_status_priority_validation(
    auth_client: tuple[TestClient, dict[str, str]],
) -> None:
    """Verify Task CRUD, due_date handling, and status/priority validation."""
    client, headers = auth_client
    project_id = client.post(
        "/api/projects",
        headers=headers,
        json={"name": "Validation Suite"},
    ).json()["id"]

    due_iso = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    create_resp = client.post(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        json={
            "title": "Build tool validator",
            "description": "Schema check for tool calls",
            "status": "todo",
            "priority": "urgent",
            "due_date": due_iso,
            "requires_human_approval": True,
        },
    )
    assert create_resp.status_code == 201
    task = create_resp.json()
    task_id = task["id"]
    assert task["status"] == "TODO"
    assert task["priority"] == "URGENT"
    assert task["requires_human_approval"] is True
    assert task["due_date"] is not None
    assert task["is_overdue"] is False

    # Invalid status & priority rejected with 422
    bad_status = client.post(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        json={"title": "Bad status", "status": "BOGUS"},
    )
    assert bad_status.status_code == 422

    bad_priority = client.post(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        json={"title": "Bad priority", "priority": "EXTREME"},
    )
    assert bad_priority.status_code == 422

    # Get task details
    get_resp = client.get(f"/api/tasks/{task_id}", headers=headers)
    assert get_resp.status_code == 200
    assert get_resp.json()["title"] == "Build tool validator"

    # Update status, priority, and clear due_date
    patch_resp = client.patch(
        f"/api/tasks/{task_id}",
        headers=headers,
        json={"status": "IN_PROGRESS", "priority": "HIGH", "due_date": None},
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["status"] == "IN_PROGRESS"
    assert updated["priority"] == "HIGH"
    assert updated["due_date"] is None

    # Delete task
    assert client.delete(f"/api/tasks/{task_id}", headers=headers).status_code == 204
    assert client.get(f"/api/tasks/{task_id}", headers=headers).status_code == 404


def test_task_filtering_search_sorting_and_pagination(
    auth_client: tuple[TestClient, dict[str, str]],
) -> None:
    """Verify filtering by status/priority, title search, sorting, and pagination."""
    client, headers = auth_client
    project_id = client.post(
        "/api/projects",
        headers=headers,
        json={"name": "Query Engine"},
    ).json()["id"]
    now = datetime.now(timezone.utc)

    fixtures = [
        {
            "title": "Alpha planner setup",
            "status": "TODO",
            "priority": "LOW",
            "due_date": (now + timedelta(days=5)).isoformat(),
        },
        {
            "title": "Beta planner verification",
            "status": "IN_PROGRESS",
            "priority": "HIGH",
            "due_date": (now + timedelta(days=1)).isoformat(),
        },
        {
            "title": "Gamma tool sandbox",
            "status": "TODO",
            "priority": "URGENT",
            "due_date": (now + timedelta(days=3)).isoformat(),
        },
        {
            "title": "Delta planner audit",
            "status": "COMPLETED",
            "priority": "MEDIUM",
            "due_date": None,
        },
    ]
    for item in fixtures:
        assert (
            client.post(
                f"/api/projects/{project_id}/tasks",
                headers=headers,
                json=item,
            ).status_code
            == 201
        )

    # Filter by status
    todo_resp = client.get(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        params={"status": "TODO"},
    )
    assert todo_resp.status_code == 200
    assert todo_resp.json()["total"] == 2

    # Filter by priority
    urgent_resp = client.get(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        params={"priority": "URGENT"},
    )
    assert urgent_resp.status_code == 200
    assert urgent_resp.json()["total"] == 1
    assert urgent_resp.json()["items"][0]["title"] == "Gamma tool sandbox"

    # Search by title
    search_resp = client.get(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        params={"search": "planner"},
    )
    assert search_resp.status_code == 200
    assert search_resp.json()["total"] == 3

    # Sort by due_date ascending (NULLS LAST)
    sort_resp = client.get(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        params={"sort_by": "due_date", "sort_order": "asc"},
    )
    assert sort_resp.status_code == 200
    titles = [t["title"] for t in sort_resp.json()["items"]]
    assert titles == [
        "Beta planner verification",
        "Gamma tool sandbox",
        "Alpha planner setup",
        "Delta planner audit",
    ]

    # Pagination limit & offset
    page1 = client.get(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        params={"sort_by": "due_date", "sort_order": "asc", "limit": 2, "offset": 0},
    ).json()
    page2 = client.get(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        params={"sort_by": "due_date", "sort_order": "asc", "limit": 2, "offset": 2},
    ).json()
    assert page1["total"] == 4
    assert len(page1["items"]) == 2
    assert len(page2["items"]) == 2
    assert [t["title"] for t in page1["items"]] + [t["title"] for t in page2["items"]] == titles

    # Invalid query filter status returns 422
    bad_filter = client.get(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        params={"status": "INVALID"},
    )
    assert bad_filter.status_code == 422


def test_dashboard_stats_reflect_real_database_state(
    auth_client: tuple[TestClient, dict[str, str]],
) -> None:
    """Verify GET /api/dashboard/stats aggregates real DB records accurately."""
    client, headers = auth_client

    initial = client.get("/api/dashboard/stats", headers=headers)
    assert initial.status_code == 200
    assert initial.json() == {
        "total_projects": 0,
        "total_tasks": 0,
        "pending_tasks": 0,
        "in_progress_tasks": 0,
        "completed_tasks": 0,
        "high_priority_tasks": 0,
        "overdue_tasks": 0,
    }

    p1 = client.post("/api/projects", headers=headers, json={"name": "Project One"}).json()["id"]
    p2 = client.post("/api/projects", headers=headers, json={"name": "Project Two"}).json()["id"]

    past_due = (datetime.now(timezone.utc) - timedelta(hours=4)).isoformat()
    future_due = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()

    # Overdue TODO + HIGH
    client.post(
        f"/api/projects/{p1}/tasks",
        headers=headers,
        json={"title": "T1", "status": "TODO", "priority": "HIGH", "due_date": past_due},
    )
    # In progress + URGENT + future due
    client.post(
        f"/api/projects/{p1}/tasks",
        headers=headers,
        json={"title": "T2", "status": "IN_PROGRESS", "priority": "URGENT", "due_date": future_due},
    )
    # Completed with past due date -> must NOT count as overdue
    client.post(
        f"/api/projects/{p2}/tasks",
        headers=headers,
        json={"title": "T3", "status": "COMPLETED", "priority": "LOW", "due_date": past_due},
    )

    stats_resp = client.get("/api/dashboard/stats", headers=headers)
    assert stats_resp.status_code == 200
    assert stats_resp.json() == {
        "total_projects": 2,
        "total_tasks": 3,
        "pending_tasks": 1,
        "in_progress_tasks": 1,
        "completed_tasks": 1,
        "high_priority_tasks": 2,
        "overdue_tasks": 1,
    }


def test_invalid_uuids_and_missing_resources(
    auth_client: tuple[TestClient, dict[str, str]],
) -> None:
    """Verify 422 for malformed UUIDs and 404 for nonexistent resources."""
    client, headers = auth_client
    missing_id = str(uuid.uuid4())

    assert client.get("/api/projects/not-a-uuid", headers=headers).status_code == 422
    assert client.get("/api/tasks/not-a-uuid", headers=headers).status_code == 422
    assert (
        client.post(
            "/api/projects/not-a-uuid/tasks",
            headers=headers,
            json={"title": "X"},
        ).status_code
        == 422
    )

    assert client.get(f"/api/projects/{missing_id}", headers=headers).status_code == 404
    assert (
        client.patch(
            f"/api/projects/{missing_id}",
            headers=headers,
            json={"name": "X"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/projects/{missing_id}", headers=headers).status_code == 404
    assert client.get(f"/api/projects/{missing_id}/tasks", headers=headers).status_code == 404
    assert (
        client.post(
            f"/api/projects/{missing_id}/tasks",
            headers=headers,
            json={"title": "X"},
        ).status_code
        == 404
    )

    assert client.get(f"/api/tasks/{missing_id}", headers=headers).status_code == 404
    assert (
        client.patch(
            f"/api/tasks/{missing_id}",
            headers=headers,
            json={"title": "X"},
        ).status_code
        == 404
    )
    assert client.delete(f"/api/tasks/{missing_id}", headers=headers).status_code == 404
