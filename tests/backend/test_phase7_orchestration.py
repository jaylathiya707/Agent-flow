"""Phase 7 tests for LangGraph Multi-Agent Orchestration, checkpoints, HITL approval, retries, and isolation."""

from pathlib import Path
import sys
from typing import Any
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.orchestration import MultiAgentOrchestrator, OrchestrationState  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.planner import PlanningSession  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.task import Task  # noqa: E402
from app.models.workflow import WorkflowCheckpoint, WorkflowRun  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
WORKFLOW_GOAL = (
    "Build an e-commerce website with user authentication, product management, "
    "shopping cart and admin dashboard."
)


@pytest.fixture
def isolated_orchestration_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Apply all Alembic migrations through 0007 on an isolated temp SQLite DB."""
    db_file = tmp_path / "phase7_orchestration.db"
    ws_dir = tmp_path / "exec_ws"
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase7-test-secret-key-at-least-32-chars")
    monkeypatch.setenv(
        "AGENTFLOW_WORKFLOW_ENCRYPTION_KEY",
        "phase7-test-workflow-encryption-key-32ch",
    )
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.delenv("AGENTFLOW_LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(ws_dir))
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
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


# ---------------------------------------------------------------------------
# Engine / Graph Unit Tests (Controlled Retry & Validation Failure Routing)
# ---------------------------------------------------------------------------


def test_orchestrator_handles_invalid_input_research_retry_and_plan_validation_failure() -> None:
    """Verify LangGraph conditional routing for invalid input, research retry recovery, and bounded planner failure."""

    class _StubAdapter:
        def __init__(self, *, fail_research_once: bool, fail_plan_val: bool) -> None:
            self.research_calls = 0
            self.planner_calls = 0
            self.fail_research_once = fail_research_once
            self.fail_plan_val = fail_plan_val
            self.exec_called = False

        def run_research(self, **kwargs: Any) -> dict[str, Any]:
            self.research_calls += 1
            if self.fail_research_once and self.research_calls == 1:
                raise RuntimeError("Transient research glitch")
            return {
                "id": str(uuid.uuid4()),
                "report_title": "Stub Research",
                "domain": "E-Commerce",
                "executive_summary": "Deterministic summary",
                "is_fallback": True,
                "validation_status": "VALID",
                "technology_recommendations": [],
                "technical_risks": [],
            }

        def run_planner(self, **kwargs: Any) -> dict[str, Any]:
            self.planner_calls += 1
            return {
                "id": str(uuid.uuid4()),
                "plan_title": "Stub Draft Plan",
                "plan_summary": "Summary",
                "status": "DRAFT",
                "validation_status": "VALID",
                "tasks": [{"temp_id": "T1", "title": "Init"}],
                "total_estimated_hours": 4.0,
                "is_fallback": True,
            }

        def validate_plan(self, **kwargs: Any) -> dict[str, Any]:
            if self.fail_plan_val:
                return {"is_valid": False, "status": "INVALID", "errors": ["Circular dependency detected."]}
            return {"is_valid": True, "status": "VALID", "errors": []}

        def get_plan_state(self, **kwargs: Any) -> dict[str, Any]:
            return {"status": "DRAFT", "approved_project_id": None, "plan_payload": {}}

        def run_execution(self, **kwargs: Any) -> dict[str, Any]:
            self.exec_called = True
            return {}

        def retry_execution(self, **kwargs: Any) -> dict[str, Any]:
            return {}

        def get_execution_details(self, **kwargs: Any) -> dict[str, Any]:
            return {}

    # 1. Invalid short input routes directly to FINAL_RESPONSE with FAILED status
    bad_adapter = _StubAdapter(fail_research_once=False, fail_plan_val=False)
    orch_bad = MultiAgentOrchestrator(bad_adapter)
    bad_state: OrchestrationState = {
        "workflow_id": str(uuid.uuid4()),
        "user_id": str(uuid.uuid4()),
        "original_goal": "short",
        "max_tasks": 5,
        "granted_permissions": ["COMPUTE"],
    }
    res_bad = orch_bad.start(bad_state)
    assert res_bad["workflow_status"] == "FAILED"
    assert res_bad["current_stage"] == "FINAL_RESPONSE"
    assert bad_adapter.research_calls == 0

    # 2. Transient research error recovers cleanly + plan validation failure retries boundedly without executing
    val_adapter = _StubAdapter(fail_research_once=True, fail_plan_val=True)
    orch_val = MultiAgentOrchestrator(val_adapter)
    res_val = orch_val.start(
        {
            "workflow_id": str(uuid.uuid4()),
            "user_id": str(uuid.uuid4()),
            "original_goal": WORKFLOW_GOAL,
            "max_tasks": 5,
            "max_retries": 1,
            "retry_count": 0,
            "granted_permissions": ["COMPUTE"],
        }
    )
    assert val_adapter.research_calls == 2
    assert val_adapter.planner_calls == 2  # initial + 1 bounded retry
    assert val_adapter.exec_called is False
    assert res_val["workflow_status"] == "FAILED"
    assert "Circular dependency" in " ".join(res_val["errors"])


# ---------------------------------------------------------------------------
# End-to-End FastAPI + SQLAlchemy Checkpoint Integration Tests
# ---------------------------------------------------------------------------


def test_complete_workflow_pause_approve_resume_and_persistence(
    isolated_orchestration_db: str,
) -> None:
    """Full happy path: Start -> Pause AWAITING_APPROVAL -> Approve -> Resume -> COMPLETED with checkpoints persisted."""
    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="Orchestrator Alice", email="orch_happy@agentflow.dev"
    )

    # Duplicate/invalid checks & start
    start_resp = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={
            "goal": WORKFLOW_GOAL,
            "constraints": "4 weeks MVP",
            "preferred_tech_stack": "React, FastAPI, PostgreSQL",
            "max_tasks": 4,
            "max_retries": 2,
        },
    )
    assert start_resp.status_code == 201
    wf = start_resp.json()
    wf_id = wf["id"]

    assert wf["workflow_status"] == "AWAITING_APPROVAL"
    assert wf["current_stage"] == "HUMAN_APPROVAL"
    assert wf["human_approval_required"] is True
    assert wf["research_report_id"] is not None
    assert wf["planning_session_id"] is not None
    assert wf["execution_session_id"] is None
    assert wf["research_summary"]["is_fallback"] is True
    assert wf["plan_summary"]["status"] == "DRAFT"

    # Zero Project or Task records exist yet before approval
    assert client.get("/api/projects", headers=headers).json()["total"] == 0
    assert client.get("/api/tasks", headers=headers).json()["total"] == 0

    # Duplicate active workflow for the exact same goal must be rejected (409 Conflict)
    dup_resp = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={"goal": WORKFLOW_GOAL, "max_tasks": 4},
    )
    assert dup_resp.status_code == 409

    # Cannot resume before approval (must block DRAFT plan execution)
    premature_resume = client.post(f"/api/orchestration/{wf_id}/resume", headers=headers)
    assert premature_resume.status_code == 409

    # Approve workflow -> creates Project + Tasks, sets workflow APPROVED
    approve_resp = client.post(
        f"/api/orchestration/{wf_id}/approve",
        headers=headers,
        json={"project_name": "Orchestrated Commerce Platform"},
    )
    assert approve_resp.status_code == 200
    approved_wf = approve_resp.json()
    assert approved_wf["workflow_status"] == "APPROVED"
    assert approved_wf["approval_decision"] == "APPROVED"
    assert approved_wf["approved_project_id"] is not None
    assert approved_wf["execution_session_id"] is None

    # Resume workflow -> runs Execution Agent -> Result Verification -> COMPLETED
    resume_resp = client.post(f"/api/orchestration/{wf_id}/resume", headers=headers)
    assert resume_resp.status_code == 200
    completed = resume_resp.json()
    assert completed["workflow_status"] == "COMPLETED"
    assert completed["current_stage"] == "FINAL_RESPONSE"
    assert completed["execution_session_id"] is not None
    assert completed["execution_summary"]["status"] == "SUCCEEDED"
    assert completed["execution_summary"]["completed_tasks"] == 4
    assert completed["final_result"]["status"] == "COMPLETED"
    assert completed["final_result"]["verification"]["passed"] is True

    # Ensure zero secrets or credentials appear anywhere in persisted workflow or checkpoints
    serialized_text = str(completed).lower()
    assert "phase7-test-secret-key" not in serialized_text
    assert "strongpass!2026" not in serialized_text

    # Verify DB persistence for WorkflowRun & WorkflowCheckpoint
    with get_session_factory()() as db:
        db_wf = db.get(WorkflowRun, uuid.UUID(wf_id))
        assert db_wf is not None
        assert db_wf.workflow_status.value == "COMPLETED"
        checkpoints = list(
            db.scalars(
                select(WorkflowCheckpoint).where(WorkflowCheckpoint.workflow_id == uuid.UUID(wf_id))
            ).all()
        )
        assert len(checkpoints) >= 2
        assert db.get(Project, uuid.UUID(completed["approved_project_id"])) is not None
        assert len(db.scalars(select(Task)).all()) == 4


def test_workflow_rejection_and_cancellation_prevent_execution(
    isolated_orchestration_db: str,
) -> None:
    """Rejecting or cancelling an awaiting workflow cleanly prevents execution and blocks resume."""
    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="HITL Guard", email="orch_reject_cancel@agentflow.dev"
    )

    # 1. Start & Reject workflow
    wf1 = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={"goal": "Build a CRM workspace with contact segmentation and tags.", "max_tasks": 3},
    ).json()
    rej = client.post(
        f"/api/orchestration/{wf1['id']}/reject",
        headers=headers,
        json={"reason": "Budget deferred"},
    )
    assert rej.status_code == 200
    rej_data = rej.json()
    assert rej_data["workflow_status"] == "REJECTED"
    assert rej_data["execution_session_id"] is None
    assert client.post(f"/api/orchestration/{wf1['id']}/resume", headers=headers).status_code == 409
    assert client.get("/api/projects", headers=headers).json()["total"] == 0

    with get_session_factory()() as db:
        plan_row = db.get(PlanningSession, uuid.UUID(wf1["planning_session_id"]))
        assert plan_row is not None
        assert plan_row.status.value == "REJECTED"

    # 2. Start & Cancel workflow
    wf2 = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={"goal": "Build an inventory service with warehouse alerts and logs.", "max_tasks": 3},
    ).json()
    canc = client.post(f"/api/orchestration/{wf2['id']}/cancel", headers=headers)
    assert canc.status_code == 200
    assert canc.json()["workflow_status"] == "CANCELLED"
    assert canc.json()["cancel_requested"] is True
    assert client.post(f"/api/orchestration/{wf2['id']}/approve", headers=headers).status_code == 409
    assert client.post(f"/api/orchestration/{wf2['id']}/resume", headers=headers).status_code == 409


def test_workflow_execution_failure_and_retry_recovery_with_limit_enforcement(
    isolated_orchestration_db: str,
) -> None:
    """Execution failure inside workflow can be retried within max_retries; exceeding limit returns 409."""
    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="Retry Orchestrator", email="orch_retry@agentflow.dev"
    )

    # Start workflow with a deterministic failing tool override (1 / 0) and max_retries=1
    wf = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={
            "goal": "Build a financial calculator API with audit reports and dashboards.",
            "max_tasks": 3,
            "max_retries": 1,
            "granted_permissions": ["COMPUTE", "TRANSFORM", "READ"],
            "task_overrides": [
                {
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "10 / 0"},
                }
            ],
        },
    ).json()
    wf_id = wf["id"]
    assert wf["workflow_status"] == "AWAITING_APPROVAL"

    client.post(f"/api/orchestration/{wf_id}/approve", headers=headers)
    failed_run = client.post(f"/api/orchestration/{wf_id}/resume", headers=headers)
    assert failed_run.status_code == 200
    failed_data = failed_run.json()
    assert failed_data["workflow_status"] == "FAILED"
    assert failed_data["execution_summary"]["status"] == "FAILED"
    assert failed_data["retry_count"] == 0

    # Retry #1 with fixed tool expression -> SUCCEEDED -> Verification -> COMPLETED
    recovered = client.post(
        f"/api/orchestration/{wf_id}/resume",
        headers=headers,
        json={
            "task_overrides": [
                {
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "6 * 7"},
                }
            ]
        },
    )
    assert recovered.status_code == 200
    rec_data = recovered.json()
    assert rec_data["workflow_status"] == "COMPLETED"
    assert rec_data["retry_count"] == 1
    assert rec_data["execution_summary"]["status"] == "SUCCEEDED"

    # Second workflow exceeding retry_count == max_retries (1/1) returns 409
    wf2 = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={
            "goal": "Build a KPI metrics calculator service with health reports.",
            "max_tasks": 2,
            "max_retries": 1,
            "task_overrides": [
                {"tool_name": "python_calculate", "tool_arguments": {"expression": "1 / 0"}}
            ],
        },
    ).json()
    client.post(f"/api/orchestration/{wf2['id']}/approve", headers=headers)
    assert client.post(f"/api/orchestration/{wf2['id']}/resume", headers=headers).json()["workflow_status"] == "FAILED"
    # Consume retry 1/1 still failing
    r1 = client.post(f"/api/orchestration/{wf2['id']}/resume", headers=headers)
    assert r1.status_code == 200
    assert r1.json()["workflow_status"] == "FAILED"
    assert r1.json()["retry_count"] == 1
    # Retry 2 exceeds max_retries -> 409 Conflict
    assert client.post(f"/api/orchestration/{wf2['id']}/resume", headers=headers).status_code == 409


def test_orchestration_auth_and_cross_user_isolation(
    isolated_orchestration_db: str,
) -> None:
    """Enforce authentication (401) and strict cross-user ownership (403) across all orchestration APIs."""
    client_a = TestClient(app)
    client_b = TestClient(app)
    fake_id = str(uuid.uuid4())

    assert client_a.post("/api/orchestration/start", json={"goal": WORKFLOW_GOAL}).status_code == 401
    assert client_a.get("/api/orchestration").status_code == 401
    assert client_a.get(f"/api/orchestration/{fake_id}").status_code == 401
    assert client_a.post(f"/api/orchestration/{fake_id}/approve").status_code == 401
    assert client_a.post(f"/api/orchestration/{fake_id}/reject").status_code == 401
    assert client_a.post(f"/api/orchestration/{fake_id}/resume").status_code == 401
    assert client_a.post(f"/api/orchestration/{fake_id}/cancel").status_code == 401

    headers_a = _register_and_login(
        client_a, full_name="Owner Alice", email="orch_iso_a@agentflow.dev"
    )
    headers_b = _register_and_login(
        client_b, full_name="Other Bob", email="orch_iso_b@agentflow.dev"
    )

    wf_a = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": WORKFLOW_GOAL, "max_tasks": 3},
    ).json()
    wf_a_id = wf_a["id"]

    # Bob cannot list, view, approve, reject, resume, or cancel Alice's workflow
    assert client_b.get("/api/orchestration", headers=headers_b).json()["total"] == 0
    assert client_b.get(f"/api/orchestration/{wf_a_id}", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/orchestration/{wf_a_id}/approve", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/orchestration/{wf_a_id}/reject", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/orchestration/{wf_a_id}/resume", headers=headers_b).status_code == 403
    assert client_b.post(f"/api/orchestration/{wf_a_id}/cancel", headers=headers_b).status_code == 403
    assert client_a.get(f"/api/orchestration/{fake_id}", headers=headers_a).status_code == 404


def test_workflow_individual_delete_checkpoints_security_and_data_preservation(
    isolated_orchestration_db: str,
) -> None:
    """Verify deleting COMPLETED/FAILED/REJECTED/CANCELLED workflows cleans checkpoints while blocking active/awaiting and preserving linked domain records."""
    from app.models.enums import WorkflowStatus
    from app.models.execution import (
        ExecutionEvent,
        ExecutionSession,
        ExecutionTaskAttempt,
        ToolExecutionRecord,
    )
    from app.models.planner import PlanningMilestone, PlanningTask
    from app.models.research import ResearchReport

    client_a = TestClient(app)
    client_b = TestClient(app)
    missing_id = str(uuid.uuid4())

    # Unauthenticated calls blocked
    assert client_a.delete(f"/api/orchestration/{missing_id}").status_code == 401
    assert client_a.delete("/api/orchestration").status_code == 401

    headers_a = _register_and_login(
        client_a, full_name="Del Alice", email="orch_del_a@agentflow.dev"
    )
    headers_b = _register_and_login(
        client_b, full_name="Other Bob", email="orch_del_b@agentflow.dev"
    )

    # 1. COMPLETED workflow (Research + Plan + Project/Tasks + Execution + Checkpoints/pending writes)
    wf_completed = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": WORKFLOW_GOAL, "max_tasks": 3},
    ).json()
    wf_comp_id = wf_completed["id"]
    client_a.post(
        f"/api/orchestration/{wf_comp_id}/approve",
        headers=headers_a,
        json={"project_name": "Surviving Orchestrated Project"},
    )
    wf_comp_done = client_a.post(
        f"/api/orchestration/{wf_comp_id}/resume", headers=headers_a
    ).json()
    assert wf_comp_done["workflow_status"] == "COMPLETED"

    # Confirm checkpoints + pending writes exist before deletion
    with get_session_factory()() as db:
        comp_cps = list(
            db.scalars(
                select(WorkflowCheckpoint).where(
                    WorkflowCheckpoint.thread_id == wf_comp_id
                )
            ).all()
        )
        assert len(comp_cps) >= 2
        assert any(len(cp.writes_json or []) > 0 for cp in comp_cps)

    # 2. FAILED workflow
    wf_failed = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": "Build a billing calculation service with audit trail logs.",
            "max_tasks": 2,
            "task_overrides": [
                {"tool_name": "python_calculate", "tool_arguments": {"expression": "1 / 0"}}
            ],
        },
    ).json()
    client_a.post(f"/api/orchestration/{wf_failed['id']}/approve", headers=headers_a)
    wf_fail_done = client_a.post(
        f"/api/orchestration/{wf_failed['id']}/resume", headers=headers_a
    ).json()
    assert wf_fail_done["workflow_status"] == "FAILED"

    # 3. REJECTED workflow
    wf_rejected_src = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": "Build an invoice notification app with webhooks.", "max_tasks": 2},
    ).json()
    wf_rej_done = client_a.post(
        f"/api/orchestration/{wf_rejected_src['id']}/reject",
        headers=headers_a,
        json={"reason": "Not prioritized"},
    ).json()
    assert wf_rej_done["workflow_status"] == "REJECTED"

    # 4. CANCELLED workflow
    wf_cancelled_src = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": "Build a team wiki workspace with markdown docs.", "max_tasks": 2},
    ).json()
    wf_canc_done = client_a.post(
        f"/api/orchestration/{wf_cancelled_src['id']}/cancel", headers=headers_a
    ).json()
    assert wf_canc_done["workflow_status"] == "CANCELLED"

    # 5. AWAITING_APPROVAL and RUNNING workflows CANNOT be deleted (409 Conflict)
    wf_awaiting = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": "Build a customer feedback portal with analytics.", "max_tasks": 2},
    ).json()
    assert wf_awaiting["workflow_status"] == "AWAITING_APPROVAL"
    assert (
        client_a.delete(f"/api/orchestration/{wf_awaiting['id']}", headers=headers_a).status_code
        == 409
    )

    wf_running = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": "Build a telemetry alerting backend with rules.", "max_tasks": 2},
    ).json()
    with get_session_factory()() as db:
        row = db.get(WorkflowRun, uuid.UUID(wf_running["id"]))
        assert row is not None
        row.workflow_status = WorkflowStatus.RUNNING
        db.commit()
    assert (
        client_a.delete(f"/api/orchestration/{wf_running['id']}", headers=headers_a).status_code
        == 409
    )

    # Cross-user deletion blocked (403) & nonexistent returns 404
    assert (
        client_b.delete(f"/api/orchestration/{wf_comp_id}", headers=headers_b).status_code
        == 403
    )
    assert client_a.delete(f"/api/orchestration/{missing_id}", headers=headers_a).status_code == 404

    # Delete COMPLETED, FAILED, REJECTED, CANCELLED workflows
    for wid in (
        wf_comp_id,
        wf_fail_done["id"],
        wf_rej_done["id"],
        wf_canc_done["id"],
    ):
        resp = client_a.delete(f"/api/orchestration/{wid}", headers=headers_a)
        assert resp.status_code == 204
        assert client_a.get(f"/api/orchestration/{wid}", headers=headers_a).status_code == 404

    # Verify checkpoints and pending writes removed ONLY for deleted workflows
    deleted_threads = [
        wf_comp_id,
        wf_fail_done["id"],
        wf_rej_done["id"],
        wf_canc_done["id"],
    ]
    with get_session_factory()() as db:
        assert (
            db.scalars(
                select(WorkflowCheckpoint).where(
                    WorkflowCheckpoint.thread_id.in_(deleted_threads)
                )
            ).all()
            == []
        )
        # Active awaiting/running workflow checkpoints remain untouched
        assert (
            len(
                db.scalars(
                    select(WorkflowCheckpoint).where(
                        WorkflowCheckpoint.thread_id == wf_awaiting["id"]
                    )
                ).all()
            )
            >= 1
        )

        # All linked domain records from COMPLETED workflow remain completely intact!
        proj_id = uuid.UUID(wf_comp_done["approved_project_id"])
        plan_id = uuid.UUID(wf_comp_done["planning_session_id"])
        res_id = uuid.UUID(wf_comp_done["research_report_id"])
        exec_id = uuid.UUID(wf_comp_done["execution_session_id"])

        assert db.get(Project, proj_id) is not None
        assert len(db.scalars(select(Task).where(Task.project_id == proj_id)).all()) == 3
        assert db.get(ResearchReport, res_id) is not None
        assert db.get(PlanningSession, plan_id) is not None
        assert (
            len(
                db.scalars(
                    select(PlanningMilestone).where(PlanningMilestone.session_id == plan_id)
                ).all()
            )
            >= 1
        )
        assert (
            len(
                db.scalars(
                    select(PlanningTask).where(PlanningTask.session_id == plan_id)
                ).all()
            )
            == 3
        )
        assert db.get(ExecutionSession, exec_id) is not None
        assert (
            len(
                db.scalars(
                    select(ExecutionTaskAttempt).where(
                        ExecutionTaskAttempt.execution_id == exec_id
                    )
                ).all()
            )
            == 3
        )
        assert (
            len(
                db.scalars(
                    select(ExecutionEvent).where(ExecutionEvent.execution_id == exec_id)
                ).all()
            )
            >= 1
        )
        assert (
            len(
                db.scalars(
                    select(ToolExecutionRecord).where(
                        ToolExecutionRecord.execution_id == exec_id
                    )
                ).all()
            )
            == 3
        )


def test_clear_workflow_history_preserves_active_other_users_and_domain_records(
    isolated_orchestration_db: str,
) -> None:
    """Bulk clear deletes only current user's terminal workflows & checkpoints while preserving active/awaiting runs, other users, and domain records."""
    from app.models.execution import ExecutionSession
    from app.models.research import ResearchReport

    client_a = TestClient(app)
    client_b = TestClient(app)
    headers_a = _register_and_login(
        client_a, full_name="Bulk Alice", email="orch_bulk_a@agentflow.dev"
    )
    headers_b = _register_and_login(
        client_b, full_name="Keep Bob", email="orch_bulk_b@agentflow.dev"
    )

    # Empty history behavior
    empty_clr = client_a.delete("/api/orchestration", headers=headers_a)
    assert empty_clr.status_code == 200
    assert empty_clr.json()["deleted_count"] == 0
    assert empty_clr.json()["skipped_active_count"] == 0

    # Alice creates 1 COMPLETED + 1 CANCELLED + 1 AWAITING_APPROVAL workflow
    wf1 = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": WORKFLOW_GOAL, "max_tasks": 3},
    ).json()
    client_a.post(
        f"/api/orchestration/{wf1['id']}/approve",
        headers=headers_a,
        json={"project_name": "Bulk Preserved Project"},
    )
    wf1_done = client_a.post(f"/api/orchestration/{wf1['id']}/resume", headers=headers_a).json()
    assert wf1_done["workflow_status"] == "COMPLETED"

    wf2 = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": "Build a markdown wiki platform with tagging.", "max_tasks": 2},
    ).json()
    wf2_canc = client_a.post(f"/api/orchestration/{wf2['id']}/cancel", headers=headers_a).json()
    assert wf2_canc["workflow_status"] == "CANCELLED"

    wf3_await = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={"goal": "Build a bug triage tracker with priority queues.", "max_tasks": 2},
    ).json()
    assert wf3_await["workflow_status"] == "AWAITING_APPROVAL"

    # Bob creates a COMPLETED workflow whose checkpoints & row must stay untouched
    bob_wf = client_b.post(
        "/api/orchestration/start",
        headers=headers_b,
        json={"goal": "Build a Bob-only microservice with metrics.", "max_tasks": 2},
    ).json()
    client_b.post(f"/api/orchestration/{bob_wf['id']}/approve", headers=headers_b)
    bob_done = client_b.post(
        f"/api/orchestration/{bob_wf['id']}/resume", headers=headers_b
    ).json()
    assert bob_done["workflow_status"] == "COMPLETED"

    # Alice clears her workflow history
    clr_resp = client_a.delete("/api/orchestration", headers=headers_a)
    assert clr_resp.status_code == 200
    clr_body = clr_resp.json()
    assert clr_body["deleted_count"] == 2
    assert clr_body["skipped_active_count"] == 1

    # Alice retains only her AWAITING_APPROVAL workflow
    hist_a = client_a.get("/api/orchestration", headers=headers_a).json()
    assert hist_a["total"] == 1
    assert hist_a["items"][0]["id"] == wf3_await["id"]

    # Bob's workflow and checkpoints remain completely intact
    hist_b = client_b.get("/api/orchestration", headers=headers_b).json()
    assert hist_b["total"] == 1
    assert hist_b["items"][0]["id"] == bob_wf["id"]

    with get_session_factory()() as db:
        assert (
            db.scalars(
                select(WorkflowCheckpoint).where(
                    WorkflowCheckpoint.thread_id.in_([wf1["id"], wf2["id"]])
                )
            ).all()
            == []
        )
        assert (
            len(
                db.scalars(
                    select(WorkflowCheckpoint).where(
                        WorkflowCheckpoint.thread_id == bob_wf["id"]
                    )
                ).all()
            )
            >= 2
        )
        # Linked domain records from wf1 remain intact
        assert db.get(Project, uuid.UUID(wf1_done["approved_project_id"])) is not None
        assert db.get(ResearchReport, uuid.UUID(wf1_done["research_report_id"])) is not None
        assert db.get(PlanningSession, uuid.UUID(wf1_done["planning_session_id"])) is not None
        assert db.get(ExecutionSession, uuid.UUID(wf1_done["execution_session_id"])) is not None


def test_delete_workflow_rolls_back_on_database_error(
    isolated_orchestration_db: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulated DB commit failure rolls back cleanly keeping both WorkflowRun and WorkflowCheckpoint rows intact."""
    from sqlalchemy.exc import OperationalError
    from sqlalchemy.orm import Session as OrmSession

    client = TestClient(app)
    headers = _register_and_login(
        client, full_name="RB Alice", email="orch_del_rb@agentflow.dev"
    )
    wf = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={"goal": WORKFLOW_GOAL, "max_tasks": 2},
    ).json()
    wf_done = client.post(f"/api/orchestration/{wf['id']}/cancel", headers=headers).json()
    assert wf_done["workflow_status"] == "CANCELLED"

    original_commit = OrmSession.commit

    def _failing_commit(self: OrmSession) -> None:
        raise OperationalError("Simulated commit failure", None, Exception("disk error"))

    monkeypatch.setattr(OrmSession, "commit", _failing_commit)
    try:
        err_resp = client.delete(f"/api/orchestration/{wf['id']}", headers=headers)
        assert err_resp.status_code == 500
    finally:
        monkeypatch.setattr(OrmSession, "commit", original_commit)

    with get_session_factory()() as db:
        assert db.get(WorkflowRun, uuid.UUID(wf["id"])) is not None
        assert (
            len(
                db.scalars(
                    select(WorkflowCheckpoint).where(WorkflowCheckpoint.thread_id == wf["id"])
                ).all()
            )
            >= 1
        )
