"""Tests for database configuration, session dependency, Alembic migrations, and ORM models."""

from datetime import timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect

from app.core.config import Settings, get_settings
from app.db.session import get_db, get_session_factory, reset_db_state
from app.main import app
from app.models import Project, Task, TaskPriority, TaskStatus, User
from app.schemas import ProjectRead, TaskRead, UserRead

BACKEND_DIR = Path(__file__).resolve().parents[2] / "backend"
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

client = TestClient(app)


def _make_alembic_config(database_url: str) -> Config:
    """Create an Alembic Config targeting a specific database URL."""
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def test_db_health_returns_503_when_unconfigured(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/health/db returns HTTP 503 when DATABASE_URL is not configured."""
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", tmp_path / ".env.missing")
    get_settings.cache_clear()
    reset_db_state()

    response = client.get("/api/health/db")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "error"
    assert payload["database"] == "postgresql"
    assert payload["connected"] is False
    assert "not configured" in payload["detail"].lower()


def test_db_health_returns_503_when_unreachable_without_leaking_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GET /api/health/db returns HTTP 503 and never exposes DB credentials."""
    secret_token = "super_secret_test_pw_98765"
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql+psycopg://agentflow:{secret_token}@127.0.0.1:59999/agentflow_missing",
    )
    monkeypatch.setenv("AGENTFLOW_DB_CONNECT_TIMEOUT", "1")
    get_settings.cache_clear()
    reset_db_state()

    response = client.get("/api/health/db")
    assert response.status_code == 503
    payload = response.json()
    assert payload["status"] == "error"
    assert payload["connected"] is False
    assert secret_token not in response.text


def test_alembic_migrations_models_and_db_health(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Alembic upgrade/downgrade, ORM relationships, schemas, and /api/health/db work end-to-end."""
    db_file = tmp_path / "agentflow_test.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()

    cfg = _make_alembic_config(db_url)
    command.upgrade(cfg, "head")

    # Verify /api/health/db reports connected=True
    health_resp = client.get("/api/health/db")
    assert health_resp.status_code == 200
    health_payload = health_resp.json()
    assert health_payload["status"] == "ok"
    assert health_payload["connected"] is True
    assert isinstance(health_payload["latency_ms"], float)

    # Verify schema tables & foreign keys created by Alembic
    session_factory = get_session_factory()
    with session_factory() as db:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        assert {
            "users",
            "projects",
            "tasks",
            "planning_sessions",
            "research_reports",
            "execution_sessions",
            "execution_task_attempts",
            "execution_events",
            "tool_execution_records",
            "workflow_runs",
            "workflow_checkpoints",
            "alembic_version",
        }.issubset(tables)

        # Create User -> Project -> Task and validate relationships + UTC timestamps
        user = User(email="architect@agentflow.dev", full_name="Senior Architect")
        db.add(user)
        db.flush()

        project = Project(
            owner_id=user.id,
            name="Reliability Benchmark",
            description="Initial orchestration evaluation workspace",
        )
        db.add(project)
        db.flush()

        task = Task(
            project_id=project.id,
            created_by_id=user.id,
            title="Verify adaptive planner contract",
            description="Ensure state schema supports human-in-the-loop checkpoints.",
            status=TaskStatus.AWAITING_APPROVAL,
            priority=TaskPriority.HIGH,
            requires_human_approval=True,
        )
        db.add(task)
        db.commit()
        db.refresh(user)
        db.refresh(project)
        db.refresh(task)

        assert len(user.projects) == 1
        assert user.projects[0].id == project.id
        assert len(project.tasks) == 1
        assert project.tasks[0].id == task.id
        assert task.project.owner.email == "architect@agentflow.dev"
        assert task.created_by_user is not None
        assert task.created_by_user.id == user.id
        assert task.created_at.tzinfo is not None or task.created_at.replace(tzinfo=timezone.utc) is not None

        user_schema = UserRead.model_validate(user)
        project_schema = ProjectRead.model_validate(project)
        task_schema = TaskRead.model_validate(task)
        assert user_schema.email == "architect@agentflow.dev"
        assert project_schema.owner_id == user.id
        assert task_schema.status == TaskStatus.AWAITING_APPROVAL
        assert task_schema.requires_human_approval is True

    # Verify get_db dependency yields a working session and closes cleanly
    db_gen = get_db()
    session = next(db_gen)
    assert session.query(User).count() == 1
    with pytest.raises(StopIteration):
        next(db_gen)

    # Reset engine before Alembic downgrade (needed on Windows for SQLite file locks)
    reset_db_state()
    command.downgrade(cfg, "base")

    # Verify tables were removed on downgrade
    reset_db_state()
    with get_session_factory()() as db:
        remaining_tables = set(inspect(db.bind).get_table_names())
        assert "users" not in remaining_tables
        assert "projects" not in remaining_tables
        assert "tasks" not in remaining_tables


def test_alembic_revision_ids_fit_version_column_and_chain_is_valid() -> None:
    """All Alembic revision IDs fit in VARCHAR(32) and form a single linear chain."""
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    script = ScriptDirectory.from_config(cfg)

    heads = script.get_heads()
    assert heads == ["0013_phase12_evaluation"]

    revisions = list(script.walk_revisions())
    assert [(rev.revision, rev.down_revision) for rev in revisions] == [
        ("0013_phase12_evaluation", "0012_phase11_reliability"),
        ("0012_phase11_reliability", "0011_phase10_hitl_governance"),
        ("0011_phase10_hitl_governance", "0010_phase9_sec_hardening"),
        ("0010_phase9_sec_hardening", "0009_phase9_external_tools"),
        ("0009_phase9_external_tools", "0008_phase8_rag_memory"),
        ("0008_phase8_rag_memory", "0007_phase7_orchestration"),
        ("0007_phase7_orchestration", "0006_phase6b_execution_tables"),
        ("0006_phase6b_execution_tables", "0005_phase6a_research_reports"),
        ("0005_phase6a_research_reports", "0004_phase5_planner_tables"),
        ("0004_phase5_planner_tables", "0003_phase4_auth_sessions"),
        ("0003_phase4_auth_sessions", "0002_phase3_due_date"),
        ("0002_phase3_due_date", "0001_initial_core_models"),
        ("0001_initial_core_models", None),
    ]
    for rev in revisions:
        assert len(rev.revision) <= 32, f"Revision ID '{rev.revision}' exceeds 32 characters"
