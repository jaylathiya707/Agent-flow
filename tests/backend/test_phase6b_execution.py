"""Phase 6B tests covering ExecutionAgent, SafeToolRegistry security, lifecycle, API isolation, and DB rollback."""

from pathlib import Path
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session as OrmSession

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.execution import (  # noqa: E402
    ExecutionAgent,
    ExecutionTaskSpec,
    SafeToolRegistry,
    ToolApprovalRequiredError,
    ToolArgumentError,
    ToolNotFoundError,
    ToolPermissionError,
    ToolSecurityError,
)
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.execution import (  # noqa: E402
    ExecutionEvent,
    ExecutionSession,
    ExecutionTaskAttempt,
    ToolExecutionRecord,
)

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
SAMPLE_GOAL = (
    "Build a task orchestration service with user authentication, structured reporting, "
    "and verification pipelines."
)


@pytest.fixture
def isolated_execution_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Provision isolated SQLite DB (migrated to head 0006) + isolated execution workspace."""
    db_file = tmp_path / "phase6b_execution.db"
    workspace_dir = tmp_path / "workspaces"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase6b-test-secret-key-at-least-32-chars")
    monkeypatch.setenv(
        "AGENTFLOW_WORKFLOW_ENCRYPTION_KEY",
        "phase6b-test-workflow-encryption-key-32ch",
    )
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(workspace_dir))
    monkeypatch.setenv("AGENTFLOW_EXECUTION_MAX_FILE_BYTES", "256")
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return workspace_dir


def _register_and_login(
    client: TestClient,
    *,
    full_name: str,
    email: str,
    password: str = "StrongPass!2026",
) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Engine & SafeToolRegistry Security Tests
# ---------------------------------------------------------------------------


def test_safe_tool_registry_enforces_security_permissions_and_sizes(
    tmp_path: Path,
) -> None:
    """Verify AST calculation safety, JSON transforms, traversal blocks, extensions, sizes, and permissions."""
    ws = tmp_path / "sandbox"
    outside_secret = tmp_path / "secret.txt"
    outside_secret.write_text("TOP_SECRET_VALUE", encoding="utf-8")

    registry = SafeToolRegistry(workspace_root=ws, max_file_bytes=64)

    # 1. Pure AST calculation succeeds; unsafe syntax/calls are blocked
    calc_res = registry.execute(
        "python_calculate",
        {"expression": "round(sum([10, 20.5, 4.5]) / 2, 2)"},
        granted_permissions={"COMPUTE"},
        human_approved=False,
    )
    assert calc_res.success is True
    assert calc_res.output["result"] == 17.5

    for unsafe_expr in (
        "__import__('os').system('echo pwn')",
        "(1).__class__",
        "open('secret.txt').read()",
        "10 ** 500",
    ):
        with pytest.raises(ToolArgumentError):
            registry.execute(
                "python_calculate",
                {"expression": unsafe_expr},
                granted_permissions={"COMPUTE"},
                human_approved=False,
            )

    # 2. Structured JSON processing
    json_res = registry.execute(
        "json_process",
        {
            "operation": "sum_field",
            "field": "hours",
            "data": [{"title": "A", "hours": 3}, {"title": "B", "hours": 4.5}],
        },
        granted_permissions={"TRANSFORM"},
        human_approved=False,
    )
    assert json_res.output["sum"] == 7.5

    # 3. Unknown tool and invalid arguments rejected
    with pytest.raises(ToolNotFoundError):
        registry.execute(
            "bash_exec",
            {"cmd": "ls"},
            granted_permissions={"COMPUTE", "READ", "WRITE"},
            human_approved=True,
        )
    with pytest.raises(ToolArgumentError):
        registry.execute(
            "python_calculate",
            {"expression": "1 + 1", "unexpected_arg": True},
            granted_permissions={"COMPUTE"},
            human_approved=False,
        )

    # 4. Path traversal, sensitive filenames, absolute paths, and disallowed extensions blocked
    for bad_path in (
        "../secret.txt",
        "subdir/../../secret.txt",
        str(outside_secret),
        "/etc/passwd",
        ".env",
        "config/secrets.json",
        "script.py",
        "bad\x00path.txt",
    ):
        with pytest.raises(ToolSecurityError):
            registry.execute(
                "workspace_read_file",
                {"relative_path": bad_path},
                granted_permissions={"READ"},
                human_approved=False,
            )

    # 5. Permission & HITL approval enforcement for workspace_write_file
    with pytest.raises(ToolPermissionError):
        registry.execute(
            "workspace_write_file",
            {"relative_path": "notes/out.md", "content": "hello"},
            granted_permissions={"READ"},
            human_approved=True,
        )

    with pytest.raises(ToolApprovalRequiredError):
        registry.execute(
            "workspace_write_file",
            {"relative_path": "notes/out.md", "content": "hello"},
            granted_permissions={"WRITE"},
            human_approved=False,
        )

    # 6. Oversized write & read blocked
    with pytest.raises(ToolSecurityError):
        registry.execute(
            "workspace_write_file",
            {"relative_path": "notes/big.txt", "content": "A" * 100},
            granted_permissions={"WRITE"},
            human_approved=True,
        )

    # 7. Authorized write + read inside workspace succeed cleanly
    write_res = registry.execute(
        "workspace_write_file",
        {"relative_path": "notes/out.md", "content": "Verified output"},
        granted_permissions={"WRITE"},
        human_approved=True,
    )
    assert write_res.success is True
    read_res = registry.execute(
        "workspace_read_file",
        {"relative_path": "notes/out.md"},
        granted_permissions={"READ"},
        human_approved=False,
    )
    assert read_res.output["content"] == "Verified output"


def test_execution_engine_cooperative_cancellation_and_draft_plan_guard(
    tmp_path: Path,
) -> None:
    """ExecutionAgent blocks unapproved plans and stops cleanly on mid-run cancellation."""
    agent = ExecutionAgent(workspace_root=tmp_path / "exec_ws")
    tasks = [
        ExecutionTaskSpec(task_id=str(uuid.uuid4()), title="Step 1", execution_order=1),
        ExecutionTaskSpec(task_id=str(uuid.uuid4()), title="Step 2", execution_order=2),
    ]

    with pytest.raises(ValueError, match="APPROVED"):
        agent.execute(tasks, plan_status="DRAFT")
    with pytest.raises(ValueError, match="APPROVED"):
        agent.execute(tasks, plan_status="REJECTED")

    # Cancel right after task 1 runs
    ticks = {"count": 0}

    def _cancel_after_first() -> bool:
        ticks["count"] += 1
        return ticks["count"] >= 2

    res = agent.execute(tasks, plan_status="APPROVED", should_cancel=_cancel_after_first)
    assert res.status == "CANCELLED"
    assert res.completed_tasks == 1
    assert any(ev.event_type == "execution_cancelled" for ev in res.events)


# ---------------------------------------------------------------------------
# API Lifecycle, Security, Retry, Cancellation & Isolation Tests
# ---------------------------------------------------------------------------


def test_execution_api_approved_plan_lifecycle_hitl_and_retry(
    isolated_execution_db: Path,
) -> None:
    """Verify full API lifecycle: draft/rejected block, approved execute, HITL pause/approve, retry limits, and cancel."""
    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="Executor Alice", email="exec_alice@agentflow.dev"
    )

    # 1. Draft & Rejected plans must NOT execute
    draft_plan = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": SAMPLE_GOAL, "max_tasks": 3},
    ).json()
    rejected_source = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": "Build a reporting CLI with CSV summaries.", "max_tasks": 3},
    ).json()
    client.post(f"/api/planner/{rejected_source['id']}/reject", headers=headers)

    assert (
        client.post(
            "/api/executions/start",
            headers=headers,
            json={"planning_session_id": draft_plan["id"]},
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/executions/start",
            headers=headers,
            json={"planning_session_id": rejected_source["id"]},
        ).status_code
        == 409
    )

    # 2. Approve draft_plan and run successful execution
    approved = client.post(
        f"/api/planner/{draft_plan['id']}/approve",
        headers=headers,
        json={"project_name": "Authorized Orchestration Project"},
    ).json()
    project_id = approved["project_id"]

    start_resp = client.post(
        "/api/executions/start",
        headers=headers,
        json={
            "planning_session_id": draft_plan["id"],
            "granted_permissions": ["COMPUTE", "TRANSFORM", "READ"],
            "human_approved": True,
        },
    )
    assert start_resp.status_code == 201
    exec_data = start_resp.json()
    assert exec_data["status"] == "SUCCEEDED"
    assert exec_data["completed_tasks"] == exec_data["total_tasks"] == 3
    assert len(exec_data["attempts"]) == 3
    assert len(exec_data["tool_records"]) == 3
    assert exec_data["events"][0]["event_type"] == "execution_started"
    assert exec_data["events"][-1]["event_type"] == "execution_succeeded"

    # Ordered events endpoint works cleanly
    events_resp = client.get(f"/api/executions/{exec_data['id']}/events", headers=headers)
    assert events_resp.status_code == 200
    assert events_resp.json()["total"] == len(exec_data["events"])

    # Create a dedicated task for runtime failure + retry limits + HITL approval
    task_resp = client.post(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        json={
            "title": "Run guarded calculation and artifact write",
            "requires_human_approval": False,
        },
    ).json()
    task_id = task_resp["id"]

    # 3. Runtime division by zero fails cleanly and enforces retry limit (max_retries=1)
    fail_exec = client.post(
        "/api/executions/start",
        headers=headers,
        json={
            "task_id": task_id,
            "granted_permissions": ["COMPUTE"],
            "max_retries": 1,
            "task_overrides": [
                {
                    "task_id": task_id,
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "10 / 0"},
                }
            ],
        },
    )
    assert fail_exec.status_code == 201
    failed_payload = fail_exec.json()
    assert failed_payload["status"] == "FAILED"
    assert "zero" in failed_payload["error_message"].lower()

    # Retry #1 (still failing expression -> hits retry_count=1/1)
    retry1 = client.post(f"/api/executions/{failed_payload['id']}/retry", headers=headers)
    assert retry1.status_code == 200
    assert retry1.json()["status"] == "FAILED"
    assert retry1.json()["retry_count"] == 1
    assert len(retry1.json()["attempts"]) == 2

    # Retry #2 must be blocked with 409 Conflict (retry limit reached)
    retry2 = client.post(f"/api/executions/{failed_payload['id']}/retry", headers=headers)
    assert retry2.status_code == 409

    # 4. Write tool without human_approved pauses in AWAITING_APPROVAL, blocks duplicate start, then resumes on approval
    task2 = client.post(
        f"/api/projects/{project_id}/tasks",
        headers=headers,
        json={"title": "Write report file", "requires_human_approval": False},
    ).json()

    awaiting_resp = client.post(
        "/api/executions/start",
        headers=headers,
        json={
            "task_id": task2["id"],
            "granted_permissions": ["READ", "WRITE"],
            "human_approved": False,
            "task_overrides": [
                {
                    "task_id": task2["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "artifacts/result.txt",
                        "content": "Safe Phase 6B Output",
                        "overwrite": True,
                    },
                }
            ],
        },
    )
    assert awaiting_resp.status_code == 201
    awaiting_id = awaiting_resp.json()["id"]
    assert awaiting_resp.json()["status"] == "AWAITING_APPROVAL"

    # Duplicate active execution on same task is rejected with 409 Conflict
    dup_resp = client.post(
        "/api/executions/start",
        headers=headers,
        json={"task_id": task2["id"]},
    )
    assert dup_resp.status_code == 409

    # Approve & resume via retry endpoint
    resumed = client.post(
        f"/api/executions/{awaiting_id}/retry",
        headers=headers,
        json={"human_approved": True},
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "SUCCEEDED"

    # 5. Queued execution can be safely cancelled, and terminal execution cannot be cancelled twice
    queued_resp = client.post(
        "/api/executions/start",
        headers=headers,
        json={"task_id": task2["id"], "queue_only": True},
    )
    assert queued_resp.status_code == 201
    queued_id = queued_resp.json()["id"]
    assert queued_resp.json()["status"] == "QUEUED"

    cancel_resp = client.post(f"/api/executions/{queued_id}/cancel", headers=headers)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "CANCELLED"
    assert cancel_resp.json()["cancel_requested"] is True
    assert client.post(f"/api/executions/{queued_id}/cancel", headers=headers).status_code == 409


def test_execution_api_security_validation_and_user_isolation(
    isolated_execution_db: Path,
) -> None:
    """Verify auth, cross-user 403 isolation, traversal blocks, invalid tool args, and permission checks."""
    client_a = TestClient(app)
    client_b = TestClient(app)
    fake_id = str(uuid.uuid4())

    # Unauthenticated calls blocked
    assert client_a.post("/api/executions/start", json={"project_id": fake_id}).status_code == 401
    assert client_a.get("/api/executions").status_code == 401
    assert client_a.get(f"/api/executions/{fake_id}").status_code == 401
    assert client_a.get(f"/api/executions/{fake_id}/events").status_code == 401
    assert client_a.post(f"/api/executions/{fake_id}/cancel").status_code == 401
    assert client_a.post(f"/api/executions/{fake_id}/retry").status_code == 401

    headers_a = _register_and_login(
        client_a, full_name="Alice Owner", email="exec_iso_a@agentflow.dev"
    )
    headers_b = _register_and_login(
        client_b, full_name="Bob Outsider", email="exec_iso_b@agentflow.dev"
    )

    project_a = client_a.post(
        "/api/projects",
        headers=headers_a,
        json={"name": "Alice Secure Project"},
    ).json()
    task_a = client_a.post(
        f"/api/projects/{project_a['id']}/tasks",
        headers=headers_a,
        json={"title": "Authorized computation task"},
    ).json()

    # Path traversal via API is rejected with 403 Forbidden
    assert (
        client_a.post(
            "/api/executions/start",
            headers=headers_a,
            json={
                "task_id": task_a["id"],
                "granted_permissions": ["READ"],
                "task_overrides": [
                    {
                        "task_id": task_a["id"],
                        "tool_name": "workspace_read_file",
                        "tool_arguments": {"relative_path": "../../.env"},
                    }
                ],
            },
        ).status_code
        == 403
    )

    # Tool without permission is rejected with 403 Forbidden
    assert (
        client_a.post(
            "/api/executions/start",
            headers=headers_a,
            json={
                "task_id": task_a["id"],
                "granted_permissions": ["READ"],
                "task_overrides": [
                    {
                        "task_id": task_a["id"],
                        "tool_name": "workspace_write_file",
                        "tool_arguments": {
                            "relative_path": "out.txt",
                            "content": "blocked",
                        },
                    }
                ],
            },
        ).status_code
        == 403
    )

    # Invalid tool name / invalid arguments rejected with 422
    assert (
        client_a.post(
            "/api/executions/start",
            headers=headers_a,
            json={
                "task_id": task_a["id"],
                "task_overrides": [
                    {
                        "task_id": task_a["id"],
                        "tool_name": "shell_command",
                        "tool_arguments": {"command": "whoami"},
                    }
                ],
            },
        ).status_code
        == 422
    )

    # Alice starts a queued execution
    exec_a = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={"task_id": task_a["id"], "queue_only": True},
    )
    assert exec_a.status_code == 201
    exec_a_id = exec_a.json()["id"]

    # Bob cannot list, view, fetch events, cancel, retry, or execute Alice's task/project
    assert client_b.get("/api/executions", headers=headers_b).json()["total"] == 0
    assert client_b.get(f"/api/executions/{exec_a_id}", headers=headers_b).status_code == 403
    assert client_b.get(f"/api/executions/{exec_a_id}/events", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/executions/{exec_a_id}/cancel", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/executions/{exec_a_id}/retry", headers=headers_b).status_code == 403
    assert (
        client_b.post(
            "/api/executions/start",
            headers=headers_b,
            json={"task_id": task_a["id"]},
        ).status_code
        == 403
    )


def test_execution_database_transaction_rollback_on_commit_error(
    isolated_execution_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB commit errors during execution start roll back cleanly leaving zero partial records."""
    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="Rollback User", email="exec_rollback@agentflow.dev"
    )
    project = client.post(
        "/api/projects",
        headers=headers,
        json={"name": "Rollback Project"},
    ).json()
    task = client.post(
        f"/api/projects/{project['id']}/tasks",
        headers=headers,
        json={"title": "Verify transaction safety"},
    ).json()

    original_commit = OrmSession.commit

    def _failing_commit(self: OrmSession) -> None:
        raise OperationalError("Simulated commit failure", None, Exception("disk error"))

    monkeypatch.setattr(OrmSession, "commit", _failing_commit)
    try:
        resp = client.post(
            "/api/executions/start",
            headers=headers,
            json={"task_id": task["id"]},
        )
        assert resp.status_code == 500
    finally:
        monkeypatch.setattr(OrmSession, "commit", original_commit)

    with get_session_factory()() as db:
        assert db.scalars(select(ExecutionSession)).all() == []
        assert db.scalars(select(ExecutionTaskAttempt)).all() == []
        assert db.scalars(select(ExecutionEvent)).all() == []
        assert db.scalars(select(ToolExecutionRecord)).all() == []


def test_execution_individual_delete_statuses_security_and_data_preservation(
    isolated_execution_db: Path,
) -> None:
    """Verify individual execution delete for SUCCEEDED/FAILED/CANCELLED, RUNNING/403/404 blocks, and parent preservation."""
    from app.models.enums import ExecutionStatus
    from app.models.planner import PlanningSession
    from app.models.project import Project
    from app.models.research import ResearchReport
    from app.models.task import Task

    client_a = TestClient(app)
    client_b = TestClient(app)
    missing_id = str(uuid.uuid4())

    # Unauthenticated delete blocked
    assert client_a.delete(f"/api/executions/{missing_id}").status_code == 401
    assert client_a.delete("/api/executions").status_code == 401

    headers_a = _register_and_login(
        client_a, full_name="Delete Alice", email="exec_del_a@agentflow.dev"
    )
    headers_b = _register_and_login(
        client_b, full_name="Other Bob", email="exec_del_b@agentflow.dev"
    )

    # Create Research -> Plan -> Approved Project/Tasks for Alice
    research = client_a.post(
        "/api/research/generate",
        headers=headers_a,
        json={"goal": SAMPLE_GOAL},
    ).json()
    plan = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={
            "goal": SAMPLE_GOAL,
            "max_tasks": 3,
            "research_report_id": research["id"],
        },
    ).json()
    approved = client_a.post(
        f"/api/planner/{plan['id']}/approve",
        headers=headers_a,
        json={"project_name": "Preserve Everything Project"},
    ).json()
    project_id = approved["project_id"]
    tasks_list = client_a.get(
        f"/api/projects/{project_id}/tasks", headers=headers_a
    ).json()["items"]
    task1_id = tasks_list[0]["id"]
    task2_id = tasks_list[1]["id"]
    task3_id = tasks_list[2]["id"]

    # 1. SUCCEEDED execution
    succ_exec = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={"planning_session_id": plan["id"], "human_approved": True},
    ).json()
    assert succ_exec["status"] == "SUCCEEDED"

    # 2. FAILED execution
    fail_exec = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task1_id,
            "granted_permissions": ["COMPUTE"],
            "human_approved": True,
            "task_overrides": [
                {
                    "task_id": task1_id,
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "1 / 0"},
                }
            ],
        },
    ).json()
    assert fail_exec["status"] == "FAILED"

    # 3. CANCELLED execution
    queued_for_cancel = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={"task_id": task2_id, "queue_only": True},
    ).json()
    cancelled_exec = client_a.post(
        f"/api/executions/{queued_for_cancel['id']}/cancel", headers=headers_a
    ).json()
    assert cancelled_exec["status"] == "CANCELLED"

    # 4. RUNNING execution (also test RUNNING with cancel_requested=True)
    running_exec = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={"task_id": task3_id, "queue_only": True},
    ).json()
    with get_session_factory()() as db:
        row = db.get(ExecutionSession, uuid.UUID(running_exec["id"]))
        assert row is not None
        row.status = ExecutionStatus.RUNNING
        db.commit()

    # Running execution CANNOT be deleted
    assert (
        client_a.delete(f"/api/executions/{running_exec['id']}", headers=headers_a).status_code
        == 409
    )

    # Running execution with cancellation still in progress CANNOT be deleted
    with get_session_factory()() as db:
        row = db.get(ExecutionSession, uuid.UUID(running_exec["id"]))
        assert row is not None
        row.cancel_requested = True
        db.commit()
    assert (
        client_a.delete(f"/api/executions/{running_exec['id']}", headers=headers_a).status_code
        == 409
    )

    # Cross-user deletion blocked (403) & nonexistent returns 404
    assert (
        client_b.delete(f"/api/executions/{succ_exec['id']}", headers=headers_b).status_code
        == 403
    )
    assert client_a.delete(f"/api/executions/{missing_id}", headers=headers_a).status_code == 404

    # Delete SUCCEEDED, FAILED, CANCELLED executions
    for target_id in (succ_exec["id"], fail_exec["id"], cancelled_exec["id"]):
        del_resp = client_a.delete(f"/api/executions/{target_id}", headers=headers_a)
        assert del_resp.status_code == 204
        assert client_a.get(f"/api/executions/{target_id}", headers=headers_a).status_code == 404

    # Dependent attempts, events, and tool records for deleted sessions must be removed
    deleted_uuids = [
        uuid.UUID(succ_exec["id"]),
        uuid.UUID(fail_exec["id"]),
        uuid.UUID(cancelled_exec["id"]),
    ]
    with get_session_factory()() as db:
        assert (
            db.scalars(
                select(ExecutionTaskAttempt).where(
                    ExecutionTaskAttempt.execution_id.in_(deleted_uuids)
                )
            ).all()
            == []
        )
        assert (
            db.scalars(
                select(ExecutionEvent).where(
                    ExecutionEvent.execution_id.in_(deleted_uuids)
                )
            ).all()
            == []
        )
        assert (
            db.scalars(
                select(ToolExecutionRecord).where(
                    ToolExecutionRecord.execution_id.in_(deleted_uuids)
                )
            ).all()
            == []
        )

        # Core domain entities (Project, Tasks, PlanningSession, ResearchReport) remain intact!
        assert db.get(Project, uuid.UUID(project_id)) is not None
        assert len(db.scalars(select(Task).where(Task.project_id == uuid.UUID(project_id))).all()) == 3
        assert db.get(PlanningSession, uuid.UUID(plan["id"])) is not None
        assert db.get(ResearchReport, uuid.UUID(research["id"])) is not None


def test_clear_execution_history_preserves_active_other_users_and_domain_records(
    isolated_execution_db: Path,
) -> None:
    """Clear history deletes only owner's eligible terminal executions while preserving active runs, other users, and Projects/Tasks/Plans/Research."""
    from app.models.enums import ExecutionStatus

    client_a = TestClient(app)
    client_b = TestClient(app)
    headers_a = _register_and_login(
        client_a, full_name="Clear Alice", email="exec_clr_a@agentflow.dev"
    )
    headers_b = _register_and_login(
        client_b, full_name="Keep Bob", email="exec_clr_b@agentflow.dev"
    )

    # Empty history behavior returns deleted_count=0 cleanly
    empty_clear = client_a.delete("/api/executions", headers=headers_a)
    assert empty_clear.status_code == 200
    assert empty_clear.json()["deleted_count"] == 0
    assert empty_clear.json()["skipped_active_count"] == 0

    # Alice setup: Research -> Plan -> Approved Project + Tasks
    research_a = client_a.post(
        "/api/research/generate",
        headers=headers_a,
        json={"goal": SAMPLE_GOAL},
    ).json()
    plan_a = client_a.post(
        "/api/planner/generate",
        headers=headers_a,
        json={"goal": SAMPLE_GOAL, "max_tasks": 3, "research_report_id": research_a["id"]},
    ).json()
    approved_a = client_a.post(
        f"/api/planner/{plan_a['id']}/approve",
        headers=headers_a,
        json={"project_name": "Alice Preserved Project"},
    ).json()
    tasks_a = client_a.get(
        f"/api/projects/{approved_a['project_id']}/tasks", headers=headers_a
    ).json()["items"]

    # Create 2 terminal executions + 1 active RUNNING execution for Alice
    succ_a = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={"task_id": tasks_a[0]["id"], "human_approved": True},
    ).json()
    assert succ_a["status"] == "SUCCEEDED"
    fail_a = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": tasks_a[1]["id"],
            "granted_permissions": ["COMPUTE"],
            "human_approved": True,
            "task_overrides": [
                {
                    "task_id": tasks_a[1]["id"],
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "1 / 0"},
                }
            ],
        },
    ).json()
    assert fail_a["status"] == "FAILED"
    active_a = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={"task_id": tasks_a[2]["id"], "queue_only": True},
    ).json()
    with get_session_factory()() as db:
        row = db.get(ExecutionSession, uuid.UUID(active_a["id"]))
        assert row is not None
        row.status = ExecutionStatus.RUNNING
        db.commit()

    # Bob creates a terminal execution that must remain untouched
    proj_b = client_b.post(
        "/api/projects", headers=headers_b, json={"name": "Bob Project"}
    ).json()
    task_b = client_b.post(
        f"/api/projects/{proj_b['id']}/tasks",
        headers=headers_b,
        json={"title": "Bob Execution Task"},
    ).json()
    exec_b = client_b.post(
        "/api/executions/start",
        headers=headers_b,
        json={"task_id": task_b["id"]},
    ).json()
    assert exec_b["status"] == "SUCCEEDED"

    # Alice clears her execution history
    clr_resp = client_a.delete("/api/executions", headers=headers_a)
    assert clr_resp.status_code == 200
    assert clr_resp.json()["deleted_count"] == 2
    assert clr_resp.json()["skipped_active_count"] == 1

    # Alice's active RUNNING execution survived; terminal runs were removed
    hist_a = client_a.get("/api/executions", headers=headers_a).json()
    assert hist_a["total"] == 1
    assert hist_a["items"][0]["id"] == active_a["id"]
    assert hist_a["items"][0]["status"] == "RUNNING"

    # Bob's execution history is untouched
    hist_b = client_b.get("/api/executions", headers=headers_b).json()
    assert hist_b["total"] == 1
    assert hist_b["items"][0]["id"] == exec_b["id"]

    # Alice's Project, Tasks, Plan, and Research report are completely intact
    assert (
        client_a.get(f"/api/projects/{approved_a['project_id']}", headers=headers_a).status_code
        == 200
    )
    assert (
        client_a.get(
            f"/api/projects/{approved_a['project_id']}/tasks", headers=headers_a
        ).json()["total"]
        == 3
    )
    assert client_a.get(f"/api/planner/{plan_a['id']}", headers=headers_a).status_code == 200
    assert client_a.get(f"/api/research/{research_a['id']}", headers=headers_a).status_code == 200


def test_delete_execution_rolls_back_on_database_error(
    isolated_execution_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB commit failure during execution delete rolls back cleanly preserving session and child records."""
    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="Del Rollback", email="exec_del_rb@agentflow.dev"
    )
    project = client.post(
        "/api/projects", headers=headers, json={"name": "Rollback Delete Project"}
    ).json()
    task = client.post(
        f"/api/projects/{project['id']}/tasks",
        headers=headers,
        json={"title": "Keep on rollback"},
    ).json()
    exec_res = client.post(
        "/api/executions/start",
        headers=headers,
        json={"task_id": task["id"]},
    ).json()
    assert exec_res["status"] == "SUCCEEDED"
    exec_uuid = uuid.UUID(exec_res["id"])

    original_commit = OrmSession.commit

    def _failing_commit(self: OrmSession) -> None:
        raise OperationalError("Simulated commit failure", None, Exception("disk error"))

    monkeypatch.setattr(OrmSession, "commit", _failing_commit)
    try:
        err_resp = client.delete(f"/api/executions/{exec_res['id']}", headers=headers)
        assert err_resp.status_code == 500
    finally:
        monkeypatch.setattr(OrmSession, "commit", original_commit)

    with get_session_factory()() as db:
        assert db.get(ExecutionSession, exec_uuid) is not None
        assert (
            len(
                db.scalars(
                    select(ExecutionTaskAttempt).where(
                        ExecutionTaskAttempt.execution_id == exec_uuid
                    )
                ).all()
            )
            == 1
        )
        assert (
            len(
                db.scalars(
                    select(ExecutionEvent).where(ExecutionEvent.execution_id == exec_uuid)
                ).all()
            )
            >= 1
        )
        assert (
            len(
                db.scalars(
                    select(ToolExecutionRecord).where(
                        ToolExecutionRecord.execution_id == exec_uuid
                    )
                ).all()
            )
            == 1
        )
