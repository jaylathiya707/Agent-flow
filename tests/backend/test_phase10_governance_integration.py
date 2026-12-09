"""Phase 10 Step 3 integration tests: Governance across Planner, Execution, Orchestration, and External Tools."""

import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.orchestration.secret_crypto import (  # noqa: E402
    WorkflowEncryptionKeyError,
    canonical_hmac_sha256,
    canonical_sha256,
)
from ai_engine.tools.http_client import ControlledHttpClient  # noqa: E402
from app.core.config import Settings, get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    ExternalToolExecutionStatus,
    PlanStatus,
    RiskLevel,
    WorkflowStatus,
)
from app.models.execution import ExecutionSession  # noqa: E402
from app.models.governance import (  # noqa: E402
    ApprovalAuditLog,
    ApprovalRequest,
    GovernanceNotification,
)
from app.models.planner import PlanningSession  # noqa: E402
from app.models.task import Task  # noqa: E402
from app.models.workflow import WorkflowRun  # noqa: E402
from app.schemas.execution import ExecutionRetryRequest  # noqa: E402
from app.schemas.tools import ExternalToolExecuteRequest  # noqa: E402
from app.services import (  # noqa: E402
    execution_service,
    orchestration_service,
    planner_service,
    tool_service,
)
from app.services.approval_policy_service import ensure_system_default_policy  # noqa: E402
from app.services.approval_service import ApprovalService  # noqa: E402
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ServiceDatabaseError,
    WorkflowIntegrityError,
    WorkflowSecurityConfigurationError,
)

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
SAMPLE_GOAL = "Build a secure analytics microservice with billing webhooks and reports."


@pytest.fixture
def integrated_governance_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated SQLite database at Alembic head (0011) with encryption and system policy."""
    db_file = tmp_path / "phase10_step3_integration.db"
    exec_ws = tmp_path / "exec_ws"
    rag_ws = tmp_path / "rag_ws"
    exec_ws.mkdir(parents=True, exist_ok=True)
    rag_ws.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    enc_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase10-step3-jwt-secret-key-at-least-32")
    monkeypatch.setenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", enc_key)
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.setenv("AGENTFLOW_EMBEDDING_PROVIDER", "none")
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_PROVIDER", "none")
    monkeypatch.setenv("AGENTFLOW_HTTP_TOOL_ALLOWED_HOSTS", "api.example.com")
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(exec_ws))
    monkeypatch.setenv("AGENTFLOW_RAG_STORAGE_DIR", str(rag_ws))
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    with get_session_factory()() as db:
        ensure_system_default_policy(db)
        db.commit()

    yield exec_ws
    reset_db_state()


def _register_and_login(
    client: TestClient,
    *,
    email: str,
    full_name: str,
    password: str = "StrongPassword123!",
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
# 1-2. Planning integration: request creation, sync, modification invalidation
# ---------------------------------------------------------------------------


def test_planning_governance_creation_sync_and_modification_invalidation(
    integrated_governance_db: Path,
) -> None:
    client = TestClient(app)
    headers = _register_and_login(client, email="plan-gov@example.com", full_name="Plan Gov")

    plan1 = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": SAMPLE_GOAL, "max_tasks": 3},
    )
    assert plan1.status_code == 201
    plan1_id = uuid.UUID(plan1.json()["id"])

    with get_session_factory()() as db:
        req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=uuid.UUID(plan1.json()["owner_id"]),
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=plan1_id,
        )
        assert req is not None
        assert req.status == ApprovalStatus.PENDING
        assert req.risk_level in {RiskLevel.MEDIUM, RiskLevel.HIGH}
        assert req.action_spec_hash is not None

    # Approve via legacy route -> synchronizes canonical ApprovalRequest + sets compat cols
    app_resp = client.post(f"/api/planner/{plan1_id}/approve", headers=headers)
    assert app_resp.status_code == 200
    assert app_resp.json()["plan"]["status"] == "APPROVED"

    with get_session_factory()() as db:
        plan_row = db.get(PlanningSession, plan1_id)
        assert plan_row is not None
        assert plan_row.approved_at is not None
        assert plan_row.approved_by_user_id == plan_row.owner_id
        req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=plan_row.owner_id,
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=plan1_id,
        )
        assert req is not None
        assert req.status == ApprovalStatus.APPROVED
        assert req.consumed_at is not None

    # Plan 2: Pre-approved via ApprovalService, then modified -> invalidates & blocks approval
    plan2 = client.post(
        "/api/planner/generate",
        headers=headers,
        json={"goal": "Build another plan to test tampering.", "max_tasks": 3},
    ).json()
    plan2_id = uuid.UUID(plan2["id"])
    owner_id = uuid.UUID(plan2["owner_id"])

    with get_session_factory()() as db:
        req2 = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=plan2_id,
        )
        assert req2 is not None
        ApprovalService.approve_request(
            db,
            request_id=req2.id,
            owner_id=owner_id,
            comment="Pre-approved in Approval Center.",
        )
        # Mutate plan title in DB -> invalidates approved request on materialization!
        p2_row = db.get(PlanningSession, plan2_id)
        assert p2_row is not None
        p2_row.plan_title = "Tampered Plan Title"
        db.commit()

        with pytest.raises(WorkflowIntegrityError, match="modified after approval"):
            planner_service.approve_planning_session(db, plan2_id, owner_id=owner_id)

        db.expire_all()
        reloaded = db.get(ApprovalRequest, req2.id)
        assert reloaded is not None
        assert reloaded.status == ApprovalStatus.CANCELLED
        # Cannot execute or materialize project from tampered plan
        assert db.get(PlanningSession, plan2_id).status == PlanStatus.DRAFT


# ---------------------------------------------------------------------------
# 3-5, 9-12. Execution integration: one-time consume, expiry/reject, retry block, creds & rollback
# ---------------------------------------------------------------------------


def test_execution_governance_consumption_expiry_rejection_and_retry_guards(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)
    headers_a = _register_and_login(client, email="exec-gov-a@example.com", full_name="Exec A")
    headers_b = _register_and_login(client, email="exec-gov-b@example.com", full_name="Exec B")

    proj = client.post("/api/projects", headers=headers_a, json={"name": "Gov Exec Project"}).json()
    task = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Restricted workspace write", "requires_human_approval": False},
    ).json()

    # 3. Start restricted execution -> creates PENDING ApprovalRequest
    started = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task["id"],
            "granted_permissions": ["READ", "WRITE"],
            "human_approved": True,  # Server refuses self/initial bypass for WRITE
            "task_overrides": [
                {
                    "task_id": task["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "notes/gov.md",
                        "content": "Authorized content",
                        "overwrite": True,
                    },
                }
            ],
        },
    )
    assert started.status_code == 201
    exec_id = uuid.UUID(started.json()["id"])
    owner_id = uuid.UUID(started.json()["owner_id"])
    assert started.json()["status"] == "AWAITING_APPROVAL"

    # 10. Cross-user approval blocked with 403
    assert client.post(f"/api/executions/{exec_id}/approve", headers=headers_b).status_code == 403
    with get_session_factory()() as db:
        req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.EXECUTION_SESSION,
            entity_id=exec_id,
        )
        assert req is not None
        assert req.risk_level == RiskLevel.HIGH
        with pytest.raises(ForbiddenError):
            ApprovalService.approve_request(
                db,
                request_id=req.id,
                owner_id=uuid.uuid4(),
                comment="Cross user",
            )

    # 5. Retry WITHOUT human approval cannot bypass AWAITING_APPROVAL
    retry_bypass = client.post(f"/api/executions/{exec_id}/retry", headers=headers_a)
    assert retry_bypass.status_code == 409

    # 12. Rollback test: if ExecutionSession outcome persistence fails, approval stays UNCONSUMED!
    def _boom_outcome(*_args, **_kwargs):
        raise SQLAlchemyError("Simulated DB crash inside _persist_engine_outcome")

    with monkeypatch.context() as mp:
        mp.setattr(execution_service, "_persist_engine_outcome", _boom_outcome)
        with get_session_factory()() as db:
            with pytest.raises(ServiceDatabaseError):
                execution_service.approve_execution(db, exec_id, owner_id=owner_id)
            db.expire_all()
            rolled_req = db.get(ApprovalRequest, req.id)
            rolled_exec = db.get(ExecutionSession, exec_id)
            assert rolled_req is not None and rolled_req.status == ApprovalStatus.PENDING
            assert rolled_req.consumed_at is None
            assert rolled_exec is not None and rolled_exec.status.value == "AWAITING_APPROVAL"

    # Approve properly -> SUCCEEDED + one-time consumed
    app_ok = client.post(f"/api/executions/{exec_id}/approve", headers=headers_a)
    assert app_ok.status_code == 200
    assert app_ok.json()["status"] == "SUCCEEDED"

    with get_session_factory()() as db:
        consumed_req = db.get(ApprovalRequest, req.id)
        exec_row = db.get(ExecutionSession, exec_id)
        assert consumed_req is not None
        assert consumed_req.status == ApprovalStatus.APPROVED
        assert consumed_req.consumed_at is not None
        assert exec_row is not None
        assert exec_row.approved_at is not None
        assert exec_row.approved_by_user_id == owner_id

        # 9. Consumed approval cannot be replayed
        with pytest.raises(ConflictError, match="already been consumed"):
            ApprovalService.consume_approved_request(
                db,
                request_id=consumed_req.id,
                owner_id=owner_id,
                expected_action_spec_hash=consumed_req.action_spec_hash,
            )

    # 4. Expired & Rejected approvals block execution
    t_exp = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Expired write task"},
    ).json()
    exec_exp = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": t_exp["id"],
            "granted_permissions": ["READ", "WRITE"],
            "task_overrides": [
                {
                    "task_id": t_exp["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {"relative_path": "notes/exp.md", "content": "x", "overwrite": True},
                }
            ],
        },
    ).json()
    exp_id = uuid.UUID(exec_exp["id"])
    with get_session_factory()() as db:
        exp_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.EXECUTION_SESSION,
            entity_id=exp_id,
        )
        assert exp_req is not None
        exp_req.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        db.commit()

    assert client.post(f"/api/executions/{exp_id}/approve", headers=headers_a).status_code == 409
    with get_session_factory()() as db:
        assert ApprovalService.find_latest_request_for_entity(
            db, owner_id=owner_id, entity_type=ApprovalEntityType.EXECUTION_SESSION, entity_id=exp_id
        ).status == ApprovalStatus.EXPIRED


def test_execution_retry_of_failed_restricted_task_cannot_reuse_consumed_approval(
    integrated_governance_db: Path,
) -> None:
    """Failing WRITE execution consumes its single-use approval; retrying without new approval re-gates in AWAITING_APPROVAL."""
    client = TestClient(app)
    headers = _register_and_login(client, email="exec-replay@example.com", full_name="Replay Guard")
    proj = client.post("/api/projects", headers=headers, json={"name": "Replay Project"}).json()
    task = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers,
        json={"title": "Existing file overwrite block"},
    ).json()

    user_ws = integrated_governance_db / str(proj["owner_id"])
    user_ws.mkdir(parents=True, exist_ok=True)
    (user_ws / "locked.txt").write_text("do-not-overwrite", encoding="utf-8")

    started = client.post(
        "/api/executions/start",
        headers=headers,
        json={
            "task_id": task["id"],
            "granted_permissions": ["READ", "WRITE"],
            "max_retries": 2,
            "task_overrides": [
                {
                    "task_id": task["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "locked.txt",
                        "content": "attempt 1",
                        "overwrite": False,
                    },
                }
            ],
        },
    ).json()
    exec_id = uuid.UUID(started["id"])
    assert started["status"] == "AWAITING_APPROVAL"

    # First approve executes & fails (file exists, overwrite=False), consuming the one-time approval
    first_run = client.post(f"/api/executions/{exec_id}/approve", headers=headers)
    assert first_run.status_code == 200
    assert first_run.json()["status"] == "FAILED"

    # Retrying the FAILED restricted execution MUST NOT reuse the consumed approval!
    re_retry = client.post(f"/api/executions/{exec_id}/retry", headers=headers)
    assert re_retry.status_code == 200
    assert re_retry.json()["status"] == "AWAITING_APPROVAL"
    assert re_retry.json()["human_approved"] is False


# ---------------------------------------------------------------------------
# 6-7, 11. Orchestration integration: interrupt/resume + modified spec blocking
# ---------------------------------------------------------------------------


def test_workflow_interrupt_resume_with_central_approval_and_tamper_block(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)
    headers = _register_and_login(client, email="wf-gov@example.com", full_name="WF Gov")

    # Mock ControlledHttpClient inside tool registry for http_api_post TOOL_APPROVAL
    secret_tok = "wf-secret-token-xyz"
    live_posts: list[str] = []

    def _mock_http(request: httpx.Request) -> httpx.Response:
        live_posts.append(str(request.url))
        return httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})

    orig_builder = tool_service.build_external_tool_registry_for_user

    def _patched_registry(owner_id, **kwargs):
        if kwargs.get("http_client") is None:
            kwargs["http_client"] = ControlledHttpClient(
                allowed_hosts=["api.example.com"],
                dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
                transport=httpx.MockTransport(_mock_http),
            )
        return orig_builder(owner_id, **kwargs)

    monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", _patched_registry)

    # Start workflow requiring both TOOL_APPROVAL (http_api_post) and HUMAN_APPROVAL (plan)
    wf_start = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={
            "goal": SAMPLE_GOAL,
            "max_tasks": 3,
            "granted_permissions": ["COMPUTE", "TRANSFORM", "READ", "WRITE"],
            "tool_requests": [
                {
                    "tool_id": "http_api_post",
                    "arguments": {
                        "url": "https://api.example.com/wf-init",
                        "headers": {"Authorization": f"Bearer {secret_tok}"},
                        "json_body": {"phase": "init"},
                    },
                }
            ],
        },
    )
    assert wf_start.status_code == 201
    wf_data = wf_start.json()
    wf_id = uuid.UUID(wf_data["id"])
    owner_id = uuid.UUID(wf_data["owner_id"])
    assert wf_data["current_stage"] == "TOOL_APPROVAL"
    assert wf_data["workflow_status"] == "AWAITING_APPROVAL"

    # Central ApprovalRequest exists for WORKFLOW_TOOL
    with get_session_factory()() as db:
        tool_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_TOOL,
            entity_id=wf_id,
        )
        assert tool_req is not None
        assert tool_req.status == ApprovalStatus.PENDING
        assert tool_req.risk_level == RiskLevel.CRITICAL  # Credentialed http_api_post!

    # Approve TOOL_APPROVAL -> executes http_api_post -> pauses at HUMAN_APPROVAL
    after_tool = client.post(f"/api/orchestration/{wf_id}/approve", headers=headers)
    assert after_tool.status_code == 200
    assert after_tool.json()["current_stage"] == "HUMAN_APPROVAL"
    assert after_tool.json()["workflow_status"] == "AWAITING_APPROVAL"
    assert live_posts == ["https://api.example.com/wf-init"]

    with get_session_factory()() as db:
        consumed_tool_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_TOOL,
            entity_id=wf_id,
        )
        assert consumed_tool_req is not None and consumed_tool_req.consumed_at is not None

        plan_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_PLAN,
            entity_id=wf_id,
        )
        assert plan_req is not None and plan_req.status == ApprovalStatus.PENDING

    # Approve HUMAN_APPROVAL plan
    after_plan = client.post(f"/api/orchestration/{wf_id}/approve", headers=headers)
    assert after_plan.status_code == 200
    assert after_plan.json()["workflow_status"] == "APPROVED"

    # 7. Modified workflow overrides invalidate WORKFLOW_PLAN approval & return workflow to AWAITING_APPROVAL
    tamper_resume = client.post(
        f"/api/orchestration/{wf_id}/resume",
        headers=headers,
        json={
            "task_overrides": [
                {
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "notes/injected.md",
                        "content": "Modified",
                        "overwrite": True,
                    },
                }
            ]
        },
    )
    assert tamper_resume.status_code == 200
    assert tamper_resume.json()["workflow_status"] == "AWAITING_APPROVAL"

    with get_session_factory()() as db:
        old_plan_req = db.get(ApprovalRequest, plan_req.id)
        assert old_plan_req is not None and old_plan_req.status == ApprovalStatus.CANCELLED
        new_plan_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_PLAN,
            entity_id=wf_id,
            statuses=(ApprovalStatus.PENDING,),
        )
        assert new_plan_req is not None and new_plan_req.id != plan_req.id

    # Re-approve & resume cleanly -> COMPLETED + WORKFLOW_PLAN consumed + zero secret leaks
    assert client.post(f"/api/orchestration/{wf_id}/approve", headers=headers).status_code == 200
    resumed = client.post(f"/api/orchestration/{wf_id}/resume", headers=headers)
    assert resumed.status_code == 200
    assert resumed.json()["workflow_status"] == "COMPLETED"

    with get_session_factory()() as db:
        final_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_PLAN,
            entity_id=wf_id,
        )
        assert final_req is not None and final_req.consumed_at is not None
        logs = db.scalars(select(ApprovalAuditLog).where(ApprovalAuditLog.owner_id == owner_id)).all()
        notifs = db.scalars(
            select(GovernanceNotification).where(GovernanceNotification.owner_id == owner_id)
        ).all()
        assert secret_tok not in f"{logs}{notifs}"


# ---------------------------------------------------------------------------
# 8, 9, 12, 13. External tool governance, tamper hash, rollback & deduplication
# ---------------------------------------------------------------------------


def test_external_tool_governance_hash_tamper_replay_and_dedup(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = TestClient(app)
    headers = _register_and_login(client, email="tool-gov@example.com", full_name="Tool Gov")
    calls: list[str] = []

    def _mock_http(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"delivered": True}, headers={"content-type": "application/json"})

    orig_builder = tool_service.build_external_tool_registry_for_user

    def _patched_registry(owner_id, **kwargs):
        if kwargs.get("http_client") is None:
            kwargs["http_client"] = ControlledHttpClient(
                allowed_hosts=["api.example.com"],
                dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
                transport=httpx.MockTransport(_mock_http),
            )
        return orig_builder(owner_id, **kwargs)

    monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", _patched_registry)

    queued = client.post(
        "/api/tools/execute",
        headers=headers,
        json={
            "tool_id": "http_api_post",
            "idempotency_key": "gov-tool-once-001",
            "granted_permissions": ["READ", "WRITE"],
            "arguments": {
                "url": "https://api.example.com/webhook",
                "headers": {"X-Api-Key": "tool-secret-999"},
                "json_body": {"ok": True},
            },
        },
    )
    assert queued.status_code == 201
    assert queued.json()["status"] == "AWAITING_APPROVAL"
    tool_exec_id = uuid.UUID(queued.json()["id"])
    owner_id = uuid.UUID(queued.json()["owner_id"])

    # 13. Re-posting same idempotency_key with matching arguments/credentials reuses execution
    queued_dup = client.post(
        "/api/tools/execute",
        headers=headers,
        json={
            "tool_id": "http_api_post",
            "idempotency_key": "gov-tool-once-001",
            "granted_permissions": ["READ", "WRITE"],
            "arguments": {
                "url": "https://api.example.com/webhook",
                "headers": {"X-Api-Key": "tool-secret-999"},
                "json_body": {"ok": True},
            },
        },
    )
    assert queued_dup.status_code == 201
    assert queued_dup.json()["id"] == str(tool_exec_id)

    with get_session_factory()() as db:
        reqs = db.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.owner_id == owner_id,
                ApprovalRequest.entity_type == ApprovalEntityType.EXTERNAL_TOOL,
                ApprovalRequest.entity_id == tool_exec_id,
            )
        ).all()
        assert len(reqs) == 1
        req_id = reqs[0].id
        assert reqs[0].risk_level == RiskLevel.CRITICAL

        # 8. Tampering stored arguments_json blocks approval with WorkflowIntegrityError before execution
        from app.models.tools import ExternalToolExecution

        ext_row = db.get(ExternalToolExecution, tool_exec_id)
        assert ext_row is not None
        orig_args = dict(ext_row.arguments_json)
        ext_row.arguments_json = {"url": "https://api.example.com/evil", "json_body": {"hack": True}}
        db.commit()

        with pytest.raises(WorkflowIntegrityError, match="mismatch"):
            tool_service.approve_and_execute_tool(
                db, execution_id=tool_exec_id, owner_id=owner_id
            )
        assert calls == []

        # Restore original args cleanly, then inject DB flush failure on commit -> approval stays PENDING
        ext_row = db.get(ExternalToolExecution, tool_exec_id)
        ext_row.arguments_json = orig_args
        db.commit()

        orig_commit = db.commit

        def _fail_commit():
            raise SQLAlchemyError("Simulated commit failure after tool approve")

        monkeypatch.setattr(db, "commit", _fail_commit)
        with pytest.raises(ServiceDatabaseError):
            tool_service.approve_and_execute_tool(
                db, execution_id=tool_exec_id, owner_id=owner_id
            )
        monkeypatch.setattr(db, "commit", orig_commit)
        db.expire_all()
        assert db.get(ApprovalRequest, req_id).status == ApprovalStatus.PENDING
        assert db.get(ApprovalRequest, req_id).consumed_at is None

    # Now approve cleanly via API -> succeeds once, second approve blocked with 409
    calls.clear()
    approved = client.post(f"/api/tools/executions/{tool_exec_id}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "SUCCEEDED"
    assert calls == ["https://api.example.com/webhook"]

    replay = client.post(f"/api/tools/executions/{tool_exec_id}/approve", headers=headers)
    assert replay.status_code == 409
    assert len(calls) == 1


def test_external_tool_credential_change_invalidates_approval_and_blocks_replay(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Credential changes must invalidate pending/approved tool requests and leave zero plaintext secrets."""
    calls: list[str] = []

    def _mock_http(request: httpx.Request) -> httpx.Response:
        calls.append(f"{request.method}:{request.url}")
        return httpx.Response(
            200, json={"ok": True}, headers={"content-type": "application/json"}
        )

    orig_builder = tool_service.build_external_tool_registry_for_user

    def _patched_registry(owner_id, **kwargs):
        if kwargs.get("http_client") is None:
            kwargs["http_client"] = ControlledHttpClient(
                allowed_hosts=["api.example.com"],
                dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
                transport=httpx.MockTransport(_mock_http),
            )
        return orig_builder(owner_id, **kwargs)

    monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", _patched_registry)

    with TestClient(app) as client:
        headers = _register_and_login(
            client, email="phase10_tool_cred@example.com", full_name="Tool Cred Owner"
        )
        secret_v1 = "super-secret-bearer-v1-xyz"
        query_v1 = "query-token-v1-abc"
        queued = client.post(
            "/api/tools/execute",
            headers=headers,
            json={
                "tool_id": "http_api_post",
                "idempotency_key": "cred-rot-idemp-1",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": f"https://api.example.com/hook?api_key={query_v1}",
                    "headers": {"Authorization": f"Bearer {secret_v1}"},
                    "json_body": {"event": "billing"},
                },
            },
        )
        assert queued.status_code == 201
        exec_id = uuid.UUID(queued.json()["id"])
        owner_id = uuid.UUID(queued.json()["owner_id"])

        # Same idempotency_key with changed credential must fail closed and invalidate the pending request
        secret_v2 = "super-secret-bearer-v2-uvw"
        changed_cred = client.post(
            "/api/tools/execute",
            headers=headers,
            json={
                "tool_id": "http_api_post",
                "idempotency_key": "cred-rot-idemp-1",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": f"https://api.example.com/hook?api_key={query_v1}",
                    "headers": {"Authorization": f"Bearer {secret_v2}"},
                    "json_body": {"event": "billing"},
                },
            },
        )
        assert changed_cred.status_code == 409
        assert calls == []

        with get_session_factory()() as db:
            req = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                entity_id=exec_id,
            )
            assert req is not None
            assert req.status == ApprovalStatus.CANCELLED
            # Zero plaintext secret leakage in governance persistence
            req_dump = str(req.redacted_payload_json)
            assert secret_v1 not in req_dump and secret_v2 not in req_dump and query_v1 not in req_dump
            assert "raw_args_digest" in req.redacted_payload_json
            assert len(req.redacted_payload_json["raw_args_digest"]) == 64
            logs = db.scalars(
                select(ApprovalAuditLog).where(ApprovalAuditLog.approval_request_id == req.id)
            ).all()
            notifs = db.scalars(
                select(GovernanceNotification).where(
                    GovernanceNotification.approval_request_id == req.id
                )
            ).all()
            assert secret_v1 not in str([l.details_json for l in logs])
            assert secret_v2 not in str([n.message for n in notifs])

        # Stage a second execution, pre-approve the ApprovalRequest, then verify raw-arg/credential change invalidates APPROVED request
        secret_v3 = "super-secret-bearer-v3-qrs"
        queued2 = client.post(
            "/api/tools/execute",
            headers=headers,
            json={
                "tool_id": "http_api_post",
                "idempotency_key": "cred-rot-idemp-2",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": f"https://api.example.com/hook2?api_key={query_v1}",
                    "headers": {"Authorization": f"Bearer {secret_v3}"},
                    "json_body": {"event": "invoice"},
                },
            },
        )
        assert queued2.status_code == 201
        exec_id_2 = uuid.UUID(queued2.json()["id"])

        with get_session_factory()() as db:
            req2 = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                entity_id=exec_id_2,
            )
            assert req2 is not None
            ApprovalService.approve_request(
                db,
                request_id=req2.id,
                owner_id=owner_id,
                comment="Pre-approve for credential rotation verification",
                mark_consumed=False,
                commit=True,
            )
            with pytest.raises(WorkflowIntegrityError, match="invalidated"):
                tool_service.verify_or_invalidate_tool_credentials(
                    db,
                    execution_id=exec_id_2,
                    owner_id=owner_id,
                    current_arguments={
                        "url": f"https://api.example.com/hook2?api_key={query_v1}",
                        "headers": {"Authorization": f"Bearer rotated-{secret_v3}"},
                        "json_body": {"event": "invoice"},
                    },
                )
            db.expire_all()
            assert db.get(ApprovalRequest, req2.id).status == ApprovalStatus.CANCELLED
            with pytest.raises(ConflictError):
                tool_service.approve_and_execute_tool(
                    db, execution_id=exec_id_2, owner_id=owner_id
                )
            assert calls == []

        # Also test environment credential rotation on web_search invalidating an active request
        monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_PROVIDER", "serpapi")
        monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_API_KEY", "websearch-secret-key-v1")
        get_settings.cache_clear()
        with get_session_factory()() as db:
            from app.models.tools import ExternalToolExecution

            ws_exec_id = uuid.uuid4()
            ws_args = {"query": "security hardening", "max_results": 2}
            ws_raw_digest = tool_service._compute_tool_raw_args_digest(ws_args)
            ws_cred_v1 = tool_service._get_tool_credential_version_digest("web_search")
            ws_hash_v1 = tool_service._compute_tool_spec_hash(
                tool_id="web_search",
                permission_level="READ",
                granted_permissions=["READ"],
                arguments=ws_args,
                raw_args_digest=ws_raw_digest,
                credential_version_digest=ws_cred_v1,
            )
            db.add(
                ExternalToolExecution(
                    id=ws_exec_id,
                    owner_id=owner_id,
                    tool_id="web_search",
                    tool_name="Live Web Search",
                    category="web_search",
                    permission_level="READ",
                    requires_approval=True,
                    status=ExternalToolExecutionStatus.AWAITING_APPROVAL,
                    requested_by_agent="test",
                    granted_permissions_json=["READ"],
                    arguments_json=ws_args,
                    output_json={},
                    is_live_data=True,
                    max_attempts=1,
                )
            )
            db.flush()
            ApprovalService.ensure_pending_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                entity_id=ws_exec_id,
                requested_by_agent="test",
                action_spec_hash=ws_hash_v1,
                redacted_payload={
                    "tool_id": "web_search",
                    "arguments": ws_args,
                    "raw_args_digest": ws_raw_digest,
                    "credential_version_digest": ws_cred_v1,
                },
                commit=True,
            )
            monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_API_KEY", "websearch-secret-key-v2")
            get_settings.cache_clear()
            with pytest.raises(WorkflowIntegrityError, match="invalidated"):
                tool_service.verify_or_invalidate_tool_credentials(
                    db,
                    execution_id=ws_exec_id,
                    owner_id=owner_id,
                    current_arguments=ws_args,
                )


def _create_approved_restricted_workflow(
    client: TestClient,
    *,
    headers: dict[str, str],
    token_label: str,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    start = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={
            "goal": SAMPLE_GOAL,
            "max_tasks": 3,
            "granted_permissions": ["COMPUTE", "TRANSFORM", "READ", "WRITE"],
        },
    )
    assert start.status_code == 201
    wf_id = uuid.UUID(start.json()["id"])
    owner_id = uuid.UUID(start.json()["owner_id"])

    approved = client.post(
        f"/api/orchestration/{wf_id}/approve",
        headers=headers,
    )
    assert approved.status_code == 200
    assert approved.json()["workflow_status"] == "APPROVED"

    with get_session_factory()() as db:
        req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_PLAN,
            entity_id=wf_id,
        )
        assert req is not None
        assert req.status == ApprovalStatus.APPROVED
        assert req.consumed_at is None
        req_id = req.id
    return wf_id, owner_id, req_id


def test_workflow_resume_durable_claim_crash_before_and_after_checkpoint_and_replay_protection(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify pre-execution claim, crash-before/after-checkpoint recovery, consumption failure, and duplicate-resume blocking."""
    from ai_engine.orchestration.orchestrator import MultiAgentOrchestrator

    with TestClient(app) as client:
        headers = _register_and_login(
            client, email="phase10_wf_claim@example.com", full_name="Claim Tester"
        )

        # Scenario 1: Resume failure BEFORE checkpoint persistence
        # -> approval marked consumed, workflow transitions to FAILED (never stays APPROVED), subsequent resume blocked
        wf1, owner_id, req1 = _create_approved_restricted_workflow(
            client, headers=headers, token_label="crash-before"
        )
        orig_resume_from_approval = MultiAgentOrchestrator.resume_from_approval

        def _crash_before_checkpoint(self, thread_id: str, *args, **kwargs):
            if thread_id == str(wf1):
                raise RuntimeError("Simulated crash before LangGraph checkpoint persistence")
            return orig_resume_from_approval(self, thread_id, *args, **kwargs)

        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", _crash_before_checkpoint
        )
        with get_session_factory()() as db:
            with pytest.raises(RuntimeError, match="Simulated crash before"):
                orchestration_service.resume_workflow(db, wf1, owner_id=owner_id)

        with get_session_factory()() as db:
            row1 = db.get(WorkflowRun, wf1)
            r1 = db.get(ApprovalRequest, req1)
            assert row1 is not None and row1.workflow_status == WorkflowStatus.FAILED
            assert r1 is not None and r1.consumed_at is not None
        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", orig_resume_from_approval
        )
        blocked_after_fail = client.post(
            f"/api/orchestration/{wf1}/resume", headers=headers, json={}
        )
        assert blocked_after_fail.status_code == 409

        # Scenario 2: Resume failure AFTER checkpoint persistence
        # -> approval marked consumed, post-checkpoint recovery reconciles to COMPLETED without duplicate side effects!
        wf2, _, req2 = _create_approved_restricted_workflow(
            client, headers=headers, token_label="crash-after"
        )
        run_exec_calls = 0
        orig_run_exec = orchestration_service._BackendOrchestrationServiceAdapter.run_execution

        def _counting_run_exec(self, *args, **kwargs):
            nonlocal run_exec_calls
            if kwargs.get("workflow_id") == str(wf2):
                run_exec_calls += 1
            return orig_run_exec(self, *args, **kwargs)

        monkeypatch.setattr(
            orchestration_service._BackendOrchestrationServiceAdapter,
            "run_execution",
            _counting_run_exec,
        )

        def _crash_after_checkpoint(self, thread_id: str, *args, **kwargs):
            state = orig_resume_from_approval(self, thread_id, *args, **kwargs)
            if thread_id == str(wf2):
                raise RuntimeError("Simulated crash after LangGraph checkpoint persistence")
            return state

        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", _crash_after_checkpoint
        )
        with get_session_factory()() as db:
            with pytest.raises(RuntimeError, match="Simulated crash after"):
                orchestration_service.resume_workflow(db, wf2, owner_id=owner_id)

        assert run_exec_calls == 1
        with get_session_factory()() as db:
            row2 = db.get(WorkflowRun, wf2)
            r2 = db.get(ApprovalRequest, req2)
            assert row2 is not None and row2.workflow_status == WorkflowStatus.RUNNING
            assert r2 is not None and r2.consumed_at is not None

        # Restore normal orchestrator and invoke recovery resume -> reconciles COMPLETED cleanly with ZERO duplicate execution!
        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", orig_resume_from_approval
        )
        recovered = client.post(f"/api/orchestration/{wf2}/resume", headers=headers, json={})
        assert recovered.status_code == 200
        assert recovered.json()["workflow_status"] == "COMPLETED"
        assert run_exec_calls == 1

        # Replaying a completed workflow is blocked
        replay_done = client.post(f"/api/orchestration/{wf2}/resume", headers=headers, json={})
        assert replay_done.status_code == 409

        # Scenario 3: Approval consumption failure -> protected node never runs, workflow stays APPROVED unconsumed
        wf3, _, req3 = _create_approved_restricted_workflow(
            client, headers=headers, token_label="consume-fail"
        )
        wf3_calls = 0
        orig_start_execution = execution_service.start_execution

        def _counting_start_execution(db_sess, *args, **kwargs):
            nonlocal wf3_calls
            wf3_calls += 1
            return orig_start_execution(db_sess, *args, **kwargs)

        monkeypatch.setattr(execution_service, "start_execution", _counting_start_execution)
        orig_consume = ApprovalService.consume_approved_request

        def _fail_consume(db_sess, *, request_id, owner_id, **kwargs):
            if request_id == req3:
                raise ServiceDatabaseError("Simulated consumption DB failure")
            return orig_consume(db_sess, request_id=request_id, owner_id=owner_id, **kwargs)

        monkeypatch.setattr(ApprovalService, "consume_approved_request", _fail_consume)
        with get_session_factory()() as db:
            with pytest.raises(ServiceDatabaseError, match="consumption DB failure"):
                orchestration_service.resume_workflow(db, wf3, owner_id=owner_id)
        assert wf3_calls == 0
        with get_session_factory()() as db:
            row3 = db.get(WorkflowRun, wf3)
            r3 = db.get(ApprovalRequest, req3)
            assert row3 is not None and row3.workflow_status == WorkflowStatus.APPROVED
            assert r3 is not None and r3.consumed_at is None
            wf3_plan_id = row3.planning_session_id
        monkeypatch.setattr(ApprovalService, "consume_approved_request", orig_consume)

        # Scenario 4: Attempted direct graph/adapter execution without durable RUNNING claim fails closed
        with get_session_factory()() as db:
            adapter = orchestration_service._BackendOrchestrationServiceAdapter(db)
            with pytest.raises(WorkflowIntegrityError, match="RUNNING"):
                adapter.run_execution(
                    owner_id=str(owner_id),
                    planning_session_id=str(wf3_plan_id),
                    granted_permissions=["READ", "WRITE"],
                    max_retries=2,
                    task_overrides=[],
                    human_approved=True,
                    workflow_id=str(wf3),
                )
        assert wf3_calls == 0

        # Scenario 5: Duplicate/re-entrant resume attempt while RUNNING -> only one executes, second fails cleanly
        reentrant_result: dict[str, int] = {}

        def _reentrant_during_exec(self, thread_id: str, *args, **kwargs):
            if thread_id == str(wf3):
                # Re-entrant duplicate resume from another session must see RUNNING + incomplete checkpoint and fail 409/ConflictError
                dup_resp = client.post(f"/api/orchestration/{wf3}/resume", headers=headers, json={})
                reentrant_result["status_code"] = dup_resp.status_code
            return orig_resume_from_approval(self, thread_id, *args, **kwargs)

        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", _reentrant_during_exec
        )
        ok_wf3 = client.post(f"/api/orchestration/{wf3}/resume", headers=headers, json={})
        assert ok_wf3.status_code == 200
        assert ok_wf3.json()["workflow_status"] == "COMPLETED"
        assert reentrant_result.get("status_code") == 409
        assert wf3_calls == 1
        monkeypatch.setattr(execution_service, "start_execution", orig_start_execution)
        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", orig_resume_from_approval
        )

        # Scenario 6: TOOL_APPROVAL crash before checkpoint -> WORKFLOW_TOOL consumed, workflow FAILED, replay blocked
        tool_wf_start = client.post(
            "/api/orchestration/start",
            headers=headers,
            json={
                "goal": SAMPLE_GOAL,
                "max_tasks": 3,
                "granted_permissions": ["COMPUTE", "TRANSFORM", "READ", "WRITE"],
                "tool_requests": [
                    {
                        "tool_id": "http_api_post",
                        "arguments": {
                            "url": "https://api.example.com/tool-crash",
                            "headers": {"Authorization": "Bearer wf-tool-crash-secret"},
                            "json_body": {"step": "crash"},
                        },
                    }
                ],
            },
        )
        assert tool_wf_start.status_code == 201
        wf_tool_id = uuid.UUID(tool_wf_start.json()["id"])

        def _crash_tool_resume(self, thread_id: str, *args, **kwargs):
            if thread_id == str(wf_tool_id):
                raise RuntimeError("Simulated crash during TOOL_APPROVAL resume")
            return orig_resume_from_approval(self, thread_id, *args, **kwargs)

        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", _crash_tool_resume
        )
        with get_session_factory()() as db:
            with pytest.raises(RuntimeError, match="TOOL_APPROVAL resume"):
                orchestration_service.approve_workflow(db, wf_tool_id, owner_id=owner_id)

        with get_session_factory()() as db:
            wf_tool_row = db.get(WorkflowRun, wf_tool_id)
            tool_req_row = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.WORKFLOW_TOOL,
                entity_id=wf_tool_id,
            )
            assert wf_tool_row is not None and wf_tool_row.workflow_status == WorkflowStatus.FAILED
            assert tool_req_row is not None and tool_req_row.consumed_at is not None

        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", orig_resume_from_approval
        )
        replay_tool_approve = client.post(
            f"/api/orchestration/{wf_tool_id}/approve", headers=headers
        )
        assert replay_tool_approve.status_code == 409


def test_keyed_credential_fingerprint_stability_change_and_missing_key(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify HMAC-SHA256 credential fingerprints are keyed, stable, rotation-sensitive, and fail closed when key missing."""
    args_a = {
        "url": "https://api.example.com/hook?api_key=token-123",
        "headers": {"Authorization": "Bearer secret-alpha"},
        "json_body": {"action": "sync"},
    }
    args_b = {
        "url": "https://api.example.com/hook?api_key=token-123",
        "headers": {"Authorization": "Bearer secret-beta"},
        "json_body": {"action": "sync"},
    }

    # 1. Stability and non-equivalence with unkeyed SHA-256
    key_1 = get_settings().workflow_encryption_key
    fp_1 = tool_service._compute_tool_raw_args_digest(args_a)
    fp_2 = tool_service._compute_tool_raw_args_digest(dict(args_a))
    unkeyed = canonical_sha256({"arguments": args_a})
    assert len(fp_1) == 64
    assert fp_1 == fp_2
    assert fp_1 != unkeyed
    assert fp_1 == canonical_hmac_sha256(
        {"arguments": args_a},
        key_material=key_1,
        purpose="external_tool_raw_args_v1",
    )

    # 2. Credential material change alters raw_args_digest and web_search credential_version_digest
    assert tool_service._compute_tool_raw_args_digest(args_b) != fp_1
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_PROVIDER", "serpapi")
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_API_KEY", "key-v1-abc")
    get_settings.cache_clear()
    cred_v1 = tool_service._get_tool_credential_version_digest("web_search")
    cred_v1_repeat = tool_service._get_tool_credential_version_digest("web_search")
    assert cred_v1 == cred_v1_repeat
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_API_KEY", "key-v2-def")
    get_settings.cache_clear()
    assert tool_service._get_tool_credential_version_digest("web_search") != cred_v1

    # 3. Changing configured server fingerprint key changes the digest (not derivable without key)
    other_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    monkeypatch.setenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", other_key)
    get_settings.cache_clear()
    assert tool_service._compute_tool_raw_args_digest(args_a) != fp_1

    # 4. Placeholder or missing key fails closed across primitive, service, and API
    with pytest.raises(WorkflowEncryptionKeyError):
        canonical_hmac_sha256(
            {"arguments": args_a},
            key_material="<workflow-encryption-key>",
            purpose="external_tool_raw_args_v1",
        )

    with TestClient(app) as client:
        headers = _register_and_login(
            client, email="phase10_fp_key@example.com", full_name="FP Key Tester"
        )
        monkeypatch.delenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", raising=False)
        monkeypatch.delenv("WORKFLOW_ENCRYPTION_KEY", raising=False)
        monkeypatch.setitem(
            Settings.model_config, "env_file", integrated_governance_db / "missing.env"
        )
        get_settings.cache_clear()

        with pytest.raises(WorkflowSecurityConfigurationError):
            tool_service._compute_tool_raw_args_digest(args_a)
        with pytest.raises(WorkflowSecurityConfigurationError):
            tool_service._get_tool_credential_version_digest("http_api_post")

        resp = client.post(
            "/api/tools/execute",
            headers=headers,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": args_a,
            },
        )
        assert resp.status_code == 503


def test_workflow_stale_claim_lease_recovery_boundaries_and_concurrent_workers(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify hard process crashes, lease expiry recovery across unadvanced/advanced checkpoints, and concurrent worker CAS."""
    import threading
    from ai_engine.orchestration.orchestrator import MultiAgentOrchestrator

    with TestClient(app) as client:
        headers = _register_and_login(
            client, email="phase10_lease_rec@example.com", full_name="Lease Recovery"
        )
        orig_resume = MultiAgentOrchestrator.resume_from_approval
        orig_start_exec = execution_service.start_execution

        # Boundary 1/2: Hard process crash immediately after Phase 2 claim commit BEFORE checkpoint advances
        wf_unadv, owner_id, req_unadv = _create_approved_restricted_workflow(
            client, headers=headers, token_label="hard-kill-unadv"
        )
        unadv_exec_calls = 0

        def _count_unadv(db_sess, *args, **kwargs):
            nonlocal unadv_exec_calls
            unadv_exec_calls += 1
            return orig_start_exec(db_sess, *args, **kwargs)

        monkeypatch.setattr(execution_service, "start_execution", _count_unadv)

        def _hard_kill_before_checkpoint(self, thread_id: str, *args, **kwargs):
            if thread_id == str(wf_unadv):
                raise SystemExit(1)
            return orig_resume(self, thread_id, *args, **kwargs)

        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", _hard_kill_before_checkpoint
        )
        with get_session_factory()() as db:
            with pytest.raises(SystemExit):
                orchestration_service.resume_workflow(db, wf_unadv, owner_id=owner_id)

        monkeypatch.setattr(MultiAgentOrchestrator, "resume_from_approval", orig_resume)
        assert unadv_exec_calls == 0

        with get_session_factory()() as db:
            row_u = db.get(WorkflowRun, wf_unadv)
            req_u = db.get(ApprovalRequest, req_unadv)
            assert row_u is not None and row_u.workflow_status == WorkflowStatus.RUNNING
            assert row_u.claim_id is not None and row_u.claim_expires_at is not None
            assert req_u is not None and req_u.consumed_at is not None

        # Active unexpired lease blocks concurrent recovery/resume
        active_block = client.post(
            f"/api/orchestration/{wf_unadv}/resume", headers=headers, json={}
        )
        assert active_block.status_code == 409
        assert unadv_exec_calls == 0

        # Expire lease on unadvanced RUNNING claim
        with get_session_factory()() as db:
            row_u = db.get(WorkflowRun, wf_unadv)
            row_u.claim_expires_at = datetime.now(timezone.utc) - timedelta(seconds=30)
            wf_u_plan_id = row_u.planning_session_id
            db.commit()

            # Stale zombie worker holding expired lease is rejected if trying to invoke adapter
            adapter = orchestration_service._BackendOrchestrationServiceAdapter(db)
            with pytest.raises(WorkflowIntegrityError, match="lease"):
                adapter.run_execution(
                    owner_id=str(owner_id),
                    planning_session_id=str(wf_u_plan_id),
                    granted_permissions=["COMPUTE", "TRANSFORM", "READ", "WRITE"],
                    max_retries=2,
                    task_overrides=[],
                    human_approved=True,
                    workflow_id=str(wf_unadv),
                )

        # Recover expired unadvanced lease -> transitions FAILED (never stays RUNNING, never reruns protected node, no approval replay)
        rec_unadv = client.post(
            f"/api/orchestration/{wf_unadv}/resume", headers=headers, json={}
        )
        assert rec_unadv.status_code == 409
        assert unadv_exec_calls == 0

        with get_session_factory()() as db:
            row_u = db.get(WorkflowRun, wf_unadv)
            assert row_u is not None
            assert row_u.workflow_status == WorkflowStatus.FAILED
            assert row_u.claim_id is None
            assert row_u.claim_expires_at is None
            assert row_u.approved_spec_hash is None
            assert db.get(ApprovalRequest, req_unadv).consumed_at is not None

        assert client.post(
            f"/api/orchestration/{wf_unadv}/resume", headers=headers, json={}
        ).status_code == 409
        assert unadv_exec_calls == 0

        # Boundary 3, 4 & 5: Hard crash AFTER checkpoint persistence + two concurrent workers racing recovery lease
        wf_adv, _, req_adv = _create_approved_restricted_workflow(
            client, headers=headers, token_label="hard-kill-adv"
        )
        adv_exec_calls = 0

        def _count_adv(db_sess, *args, **kwargs):
            nonlocal adv_exec_calls
            adv_exec_calls += 1
            return orig_start_exec(db_sess, *args, **kwargs)

        monkeypatch.setattr(execution_service, "start_execution", _count_adv)

        def _hard_kill_after_checkpoint(self, thread_id: str, *args, **kwargs):
            state = orig_resume(self, thread_id, *args, **kwargs)
            if thread_id == str(wf_adv):
                raise SystemExit(1)
            return state

        monkeypatch.setattr(
            MultiAgentOrchestrator, "resume_from_approval", _hard_kill_after_checkpoint
        )
        with get_session_factory()() as db:
            with pytest.raises(SystemExit):
                orchestration_service.resume_workflow(db, wf_adv, owner_id=owner_id)

        monkeypatch.setattr(MultiAgentOrchestrator, "resume_from_approval", orig_resume)
        assert adv_exec_calls == 1

        with get_session_factory()() as db:
            row_a = db.get(WorkflowRun, wf_adv)
            assert row_a is not None and row_a.workflow_status == WorkflowStatus.RUNNING
            assert row_a.claim_id is not None
            row_a.claim_expires_at = datetime.now(timezone.utc) - timedelta(seconds=30)
            db.commit()

        # Two concurrent workers attempt recovery of the same expired RUNNING claim
        barrier = threading.Barrier(2)
        outcomes: list[tuple[str, str]] = []
        outcomes_lock = threading.Lock()

        def _recovery_worker() -> None:
            session_factory = get_session_factory()
            barrier.wait()
            with session_factory() as w_db:
                try:
                    res = orchestration_service.resume_workflow(w_db, wf_adv, owner_id=owner_id)
                    with outcomes_lock:
                        outcomes.append(("ok", res.workflow_status.value))
                except ConflictError as exc:
                    with outcomes_lock:
                        outcomes.append(("conflict", str(exc)))

        t1 = threading.Thread(target=_recovery_worker)
        t2 = threading.Thread(target=_recovery_worker)
        t1.start()
        t2.start()
        t1.join(timeout=15)
        t2.join(timeout=15)

        assert sorted(o[0] for o in outcomes) == ["conflict", "ok"]
        assert ("ok", "COMPLETED") in outcomes
        # Zero duplicate protected actions during recovery!
        assert adv_exec_calls == 1

        with get_session_factory()() as db:
            row_a = db.get(WorkflowRun, wf_adv)
            assert row_a is not None and row_a.workflow_status == WorkflowStatus.COMPLETED
            assert row_a.claim_id is None and row_a.claim_expires_at is None
            assert db.get(ApprovalRequest, req_adv).consumed_at is not None

        # Boundary 4: Retrying resume after DB reconciliation succeeded fails cleanly with zero re-execution
        retry_after = client.post(
            f"/api/orchestration/{wf_adv}/resume", headers=headers, json={}
        )
        assert retry_after.status_code == 409
        assert adv_exec_calls == 1


def test_external_tool_encrypted_arguments_lifecycle_security_and_cleanup(
    integrated_governance_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify AES-256-GCM encrypted_arguments persistence, separate-request recovery, AAD isolation, fail-closed guards, and cleanup."""
    from app.models.tools import ExternalToolExecution

    captured_requests: list[tuple[str, str, dict[str, str], str]] = []

    def _mock_http(request: httpx.Request) -> httpx.Response:
        captured_requests.append(
            (
                request.method,
                str(request.url),
                {k.lower(): v for k, v in request.headers.items()},
                request.content.decode("utf-8", errors="ignore"),
            )
        )
        return httpx.Response(
            200,
            json={"received": True, "echo_token": "Bearer resp-secret-leak"},
            headers={"content-type": "application/json"},
        )

    orig_builder = tool_service.build_external_tool_registry_for_user

    def _patched_registry(owner_id, **kwargs):
        if kwargs.get("http_client") is None:
            kwargs["http_client"] = ControlledHttpClient(
                allowed_hosts=["api.example.com"],
                dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
                transport=httpx.MockTransport(_mock_http),
            )
        return orig_builder(owner_id, **kwargs)

    monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", _patched_registry)

    live_bearer = "live-exec-bearer-token-7788"
    live_query = "live-query-api-key-9900"
    live_body_secret = "body-webhook-secret-5544"

    with TestClient(app) as client:
        headers_a = _register_and_login(
            client, email="phase10_enc_a@example.com", full_name="Owner A"
        )
        headers_b = _register_and_login(
            client, email="phase10_enc_b@example.com", full_name="Owner B"
        )

        # 1. Stage credentialed external tool execution (Request 1 -> AWAITING_APPROVAL)
        staged = client.post(
            "/api/tools/execute",
            headers=headers_a,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": f"https://api.example.com/webhooks?api_key={live_query}",
                    "headers": {"Authorization": f"Bearer {live_bearer}"},
                    "json_body": {"secret_token": live_body_secret, "action": "deploy"},
                },
            },
        )
        assert staged.status_code == 201
        staged_json = staged.json()
        exec_id = uuid.UUID(staged_json["id"])
        owner_a_id = uuid.UUID(staged_json["owner_id"])
        assert staged_json["status"] == "AWAITING_APPROVAL"
        assert "encrypted_arguments" not in staged_json

        # 3. Verify encrypted ciphertext stored, ordinary JSON fields redacted, zero plaintext leakage
        with get_session_factory()() as db:
            row = db.get(ExternalToolExecution, exec_id)
            assert row is not None
            assert isinstance(row.encrypted_arguments, str)
            assert row.encrypted_arguments.startswith("AES256GCM:v1:")
            req = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_a_id,
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                entity_id=exec_id,
            )
            assert req is not None
            logs = db.scalars(
                select(ApprovalAuditLog).where(ApprovalAuditLog.approval_request_id == req.id)
            ).all()
            notifs = db.scalars(
                select(GovernanceNotification).where(
                    GovernanceNotification.approval_request_id == req.id
                )
            ).all()
            persisted_blob = (
                f"{row.arguments_json}|{req.redacted_payload_json}|"
                f"{[l.details_json for l in logs]}|{[n.message for n in notifs]}|{staged.text}"
            )
            for secret_val in (live_bearer, live_query, live_body_secret):
                assert secret_val not in persisted_blob
                assert secret_val not in row.encrypted_arguments

        # 2 & 9. Approve in a separate HTTP request -> recovers REAL credentials, executes, and clears encrypted_arguments
        approved = client.post(f"/api/tools/executions/{exec_id}/approve", headers=headers_a)
        assert approved.status_code == 200
        approved_json = approved.json()
        assert approved_json["status"] == "SUCCEEDED"
        assert "encrypted_arguments" not in approved_json
        assert len(captured_requests) == 1
        method, url_sent, hdrs_sent, body_sent = captured_requests[0]
        assert method == "POST"
        assert f"api_key={live_query}" in url_sent
        assert hdrs_sent.get("authorization") == f"Bearer {live_bearer}"
        assert live_body_secret in body_sent

        with get_session_factory()() as db:
            done_row = db.get(ExternalToolExecution, exec_id)
            assert done_row is not None
            assert done_row.status == ExternalToolExecutionStatus.SUCCEEDED
            # Cleaned up after terminal execution!
            assert done_row.encrypted_arguments is None
            # Output secret redaction remains intact
            assert "resp-secret-leak" not in str(done_row.output_json)

        # 5. Wrong owner / wrong tool identity cannot decrypt another execution's encrypted_arguments (GCM AAD binding)
        staged_b = client.post(
            "/api/tools/execute",
            headers=headers_b,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": "https://api.example.com/owner-b",
                    "headers": {"Authorization": "Bearer owner-b-secret-111"},
                    "json_body": {"ok": True},
                },
            },
        )
        assert staged_b.status_code == 201
        exec_b_id = uuid.UUID(staged_b.json()["id"])

        staged_a2 = client.post(
            "/api/tools/execute",
            headers=headers_a,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": "https://api.example.com/owner-b",
                    "headers": {"Authorization": "Bearer owner-b-secret-111"},
                    "json_body": {"ok": True},
                },
            },
        )
        assert staged_a2.status_code == 201
        exec_a2_id = uuid.UUID(staged_a2.json()["id"])

        captured_requests.clear()
        with get_session_factory()() as db:
            row_b = db.get(ExternalToolExecution, exec_b_id)
            row_a2 = db.get(ExternalToolExecution, exec_a2_id)
            orig_a2_cipher = row_a2.encrypted_arguments
            # Swap ciphertext from owner A's execution onto owner B's execution (AAD mismatch)
            orig_b_cipher = row_b.encrypted_arguments
            row_b.encrypted_arguments = orig_a2_cipher
            db.commit()

        cross_swap = client.post(f"/api/tools/executions/{exec_b_id}/approve", headers=headers_b)
        assert cross_swap.status_code == 409
        assert captured_requests == []

        # Restore owner B ciphertext and test wrong tool_id AAD binding directly
        with get_session_factory()() as db:
            row_b = db.get(ExternalToolExecution, exec_b_id)
            row_b.encrypted_arguments = orig_b_cipher
            row_b.tool_id = "http_api_get"
            with pytest.raises(WorkflowIntegrityError):
                tool_service._decrypt_and_verify_tool_arguments(
                    row_b,
                    expected_raw_digest=tool_service._compute_tool_raw_args_digest(
                        {
                            "url": "https://api.example.com/owner-b",
                            "headers": {"Authorization": "Bearer owner-b-secret-111"},
                            "json_body": {"ok": True},
                        }
                    ),
                )
            row_b.tool_id = "http_api_post"
            db.commit()

        # 6. Tampered encrypted payload fails closed without executing
        with get_session_factory()() as db:
            row_a2 = db.get(ExternalToolExecution, exec_a2_id)
            assert row_a2.encrypted_arguments is not None
            row_a2.encrypted_arguments = row_a2.encrypted_arguments[:-4] + (
                "AAAA" if not row_a2.encrypted_arguments.endswith("AAAA") else "BBBB"
            )
            db.commit()

        tampered_resp = client.post(f"/api/tools/executions/{exec_a2_id}/approve", headers=headers_a)
        assert tampered_resp.status_code == 409
        assert captured_requests == []
        with get_session_factory()() as db:
            row_a2 = db.get(ExternalToolExecution, exec_a2_id)
            row_a2.encrypted_arguments = orig_a2_cipher
            db.commit()

        # 7. Missing encryption key prevents execution (503 fail-closed, approval untouched)
        orig_enc_key = get_settings().workflow_encryption_key
        orig_env_file = Settings.model_config.get("env_file")
        monkeypatch.delenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", raising=False)
        monkeypatch.delenv("WORKFLOW_ENCRYPTION_KEY", raising=False)
        monkeypatch.setitem(
            Settings.model_config, "env_file", integrated_governance_db / "missing.env"
        )
        get_settings.cache_clear()

        no_key_resp = client.post(f"/api/tools/executions/{exec_a2_id}/approve", headers=headers_a)
        assert no_key_resp.status_code == 503
        assert captured_requests == []

        # Restore key
        monkeypatch.setenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", orig_enc_key)
        monkeypatch.setitem(Settings.model_config, "env_file", orig_env_file)
        get_settings.cache_clear()

        # 8. Cancellation and Rejection clean up encrypted_arguments
        cancel_resp = client.post(f"/api/tools/executions/{exec_a2_id}/cancel", headers=headers_a)
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "CANCELLED"
        reject_resp = client.post(
            f"/api/tools/executions/{exec_b_id}/reject",
            headers=headers_b,
            json={"reason": "Not authorized"},
        )
        assert reject_resp.status_code == 200
        assert reject_resp.json()["status"] == "REJECTED"

        with get_session_factory()() as db:
            assert db.get(ExternalToolExecution, exec_a2_id).encrypted_arguments is None
            assert db.get(ExternalToolExecution, exec_b_id).encrypted_arguments is None

        # 9b. Terminal FAILED execution cleans up encrypted_arguments
        def _fail_http(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                500, json={"error": "upstream unavailable"}, headers={"content-type": "application/json"}
            )

        def _failing_registry(owner_id, **kwargs):
            kwargs["http_client"] = ControlledHttpClient(
                allowed_hosts=["api.example.com"],
                dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
                transport=httpx.MockTransport(_fail_http),
            )
            return orig_builder(owner_id, **kwargs)

        monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", _failing_registry)
        staged_fail = client.post(
            "/api/tools/execute",
            headers=headers_a,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": "https://api.example.com/will-fail",
                    "headers": {"Authorization": "Bearer fail-secret-321"},
                    "json_body": {"ok": False},
                },
            },
        )
        assert staged_fail.status_code == 201
        exec_fail_id = uuid.UUID(staged_fail.json()["id"])
        fail_approved = client.post(f"/api/tools/executions/{exec_fail_id}/approve", headers=headers_a)
        assert fail_approved.status_code == 200
        assert fail_approved.json()["status"] == "FAILED"
        with get_session_factory()() as db:
            assert db.get(ExternalToolExecution, exec_fail_id).encrypted_arguments is None

        # 10. SSRF protection remains enforced before outbound network call (real ControlledHttpClient)
        monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", orig_builder)
        ssrf_resp = client.post(
            "/api/tools/execute",
            headers=headers_a,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": "http://127.0.0.1:8080/internal-admin",
                    "headers": {"Authorization": "Bearer ssrf-secret"},
                    "json_body": {"cmd": "drop"},
                },
            },
        )
        assert ssrf_resp.status_code == 201
        ssrf_id = uuid.UUID(ssrf_resp.json()["id"])
        ssrf_exec = client.post(f"/api/tools/executions/{ssrf_id}/approve", headers=headers_a)
        assert ssrf_exec.status_code == 200
        assert ssrf_exec.json()["status"] == "FAILED"
        assert ssrf_exec.json()["error_code"] == "SECURITY_BLOCKED"
        assert "ssrf-secret" not in ssrf_exec.text
        with get_session_factory()() as db:
            assert db.get(ExternalToolExecution, ssrf_id).encrypted_arguments is None
