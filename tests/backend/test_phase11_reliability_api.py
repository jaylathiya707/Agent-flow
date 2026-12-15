"""Phase 11 Step 4 tests: Reliability APIs, health readiness, auth/ownership isolation, and concurrency."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import threading
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.execution import ExecutionAgent, ExecutionTaskSpec  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalEntityType,
    ApprovalStatus,
    CircuitBreakerStatus,
    ExecutionStatus,
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
    TaskPriority,
    TaskStatus,
)
from app.models.execution import ExecutionSession, ExecutionTaskAttempt  # noqa: E402
from app.models.governance import ApprovalRequest  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.reliability import (  # noqa: E402
    CircuitBreakerState,
    ReliabilityAlert,
    ReliabilityMetricEvent,
)
from app.models.task import Task  # noqa: E402
from app.models.user import User  # noqa: E402
from app.services import execution_service  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _make_cfg(db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture
def phase11_api_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Isolated SQLite database upgraded through 0012_phase11_reliability."""
    db_file = tmp_path / "phase11_step4_api.db"
    ws_dir = tmp_path / "workspaces"
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase11-step4-jwt-secret-key-32bytes!")
    monkeypatch.setenv("WORKFLOW_SECRET_ENCRYPTION_KEY", "phase11-step4-workflow-aes-key-32b!")
    monkeypatch.setenv("EXECUTION_WORKSPACE_ROOT", str(ws_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fallback")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("AGENTFLOW_RELIABILITY_ADMIN_EMAILS", "rel_admin@agentflow.dev")
    get_settings.cache_clear()
    reset_db_state()

    cfg = _make_cfg(db_url)
    command.upgrade(cfg, "head")
    yield cfg
    get_settings.cache_clear()
    reset_db_state()


def _register_and_login(
    client: TestClient,
    *,
    email: str,
    full_name: str = "API User",
) -> tuple[dict[str, str], uuid.UUID]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201
    user_id = uuid.UUID(reg.json()["id"])
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, user_id


def _seed_project_and_tasks(
    owner_id: uuid.UUID,
    *,
    num_tasks: int = 2,
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    with get_session_factory()() as db:
        proj = Project(owner_id=owner_id, name="API Monitoring Project", description="Phase 11 Step 4")
        db.add(proj)
        db.flush()
        task_ids: list[uuid.UUID] = []
        for idx in range(num_tasks):
            t = Task(
                project_id=proj.id,
                title=f"Monitored Task {idx + 1}",
                description="Safe calculation task",
                status=TaskStatus.TODO,
                priority=TaskPriority.MEDIUM,
            )
            db.add(t)
            db.flush()
            task_ids.append(t.id)
        db.commit()
        return proj.id, task_ids


# ---------------------------------------------------------------------------
# 1. Overview & Metrics Tests
# ---------------------------------------------------------------------------


def test_reliability_overview_zero_state_aggregation_date_filter_and_isolation(
    phase11_api_db: Config,
) -> None:
    """Overview handles zero executions cleanly, filters dates, and isolates owners."""
    client = TestClient(app)
    assert client.get("/api/reliability/overview").status_code == 401

    headers_a, user_a = _register_and_login(client, email="ov_alice@agentflow.dev")
    headers_b, _user_b = _register_and_login(client, email="ov_bob@agentflow.dev")

    # Zero-execution clean response (no ZeroDivisionError)
    zero_resp = client.get("/api/reliability/overview", headers=headers_a)
    assert zero_resp.status_code == 200
    zero_data = zero_resp.json()
    assert zero_data["total_executions"] == 0
    assert zero_data["success_rate"] == 0.0
    assert zero_data["avg_execution_duration_ms"] == 0.0

    # Invalid date range -> 422
    now = datetime.now(timezone.utc)
    bad_range = client.get(
        "/api/reliability/overview",
        headers=headers_a,
        params={
            "start_date": (now + timedelta(days=1)).isoformat(),
            "end_date": now.isoformat(),
        },
    )
    assert bad_range.status_code == 422

    proj_a, _ = _seed_project_and_tasks(user_a, num_tasks=1)
    with get_session_factory()() as db:
        old_ts = now - timedelta(days=10)
        db.add_all(
            [
                ExecutionSession(
                    owner_id=user_a,
                    project_id=proj_a,
                    status=ExecutionStatus.SUCCEEDED,
                    total_tasks=1,
                    completed_tasks=1,
                    duration_ms=120.0,
                    task_specs_json=[],
                    structured_output_json={},
                    created_at=now - timedelta(hours=2),
                ),
                ExecutionSession(
                    owner_id=user_a,
                    project_id=proj_a,
                    status=ExecutionStatus.FAILED,
                    total_tasks=1,
                    completed_tasks=0,
                    duration_ms=80.0,
                    error_code="EXECUTION_TASK_FAILED",
                    task_specs_json=[],
                    structured_output_json={},
                    created_at=now - timedelta(hours=1),
                ),
                ExecutionSession(
                    owner_id=user_a,
                    project_id=proj_a,
                    status=ExecutionStatus.RUNNING,
                    total_tasks=1,
                    completed_tasks=0,
                    claim_id="stale-1",
                    claim_expires_at=now - timedelta(minutes=2),
                    task_specs_json=[],
                    structured_output_json={},
                    created_at=old_ts,
                ),
                ReliabilityMetricEvent(
                    owner_id=user_a,
                    component=ReliabilityComponent.LLM,
                    operation="llm_call:openai",
                    status="FAILED",
                    error_code="LLM_TIMEOUT",
                    failure_category=FailureCategory.TIMEOUT,
                    duration_ms=400.0,
                    created_at=now - timedelta(minutes=30),
                ),
                ReliabilityAlert(
                    owner_id=user_a,
                    alert_type="STALE_EXECUTION_REQUIRES_REVIEW",
                    severity=ReliabilityAlertSeverity.CRITICAL,
                    component=ReliabilityComponent.EXECUTION,
                    title="Stale alert",
                    message="Alert message",
                    is_acknowledged=False,
                ),
                CircuitBreakerState(
                    service_key="llm:openai",
                    state=CircuitBreakerStatus.OPEN,
                    failure_count=5,
                ),
            ]
        )
        db.commit()

    ov_a = client.get("/api/reliability/overview", headers=headers_a).json()
    assert ov_a["total_executions"] == 3
    assert ov_a["successful_executions"] == 1
    assert ov_a["failed_executions"] == 1
    assert ov_a["running_executions"] == 1
    assert ov_a["stale_executions"] == 1
    assert ov_a["success_rate"] == 50.0
    assert ov_a["avg_execution_duration_ms"] == 100.0
    assert ov_a["total_reliability_events"] == 1
    assert ov_a["open_circuit_breakers"] == 1
    assert ov_a["unacknowledged_alerts"] == 1
    assert ov_a["recent_failure_count"] == 1

    # Date filter excludes 10-day-old stale run
    ov_recent = client.get(
        "/api/reliability/overview",
        headers=headers_a,
        params={"start_date": (now - timedelta(days=1)).isoformat()},
    ).json()
    assert ov_recent["total_executions"] == 2
    assert ov_recent["stale_executions"] == 0

    # User B sees 0 of User A's executions, events, or alerts
    ov_b = client.get("/api/reliability/overview", headers=headers_b).json()
    assert ov_b["total_executions"] == 0
    assert ov_b["total_reliability_events"] == 0
    assert ov_b["unacknowledged_alerts"] == 0
    assert ov_b["recent_failure_count"] == 0


def test_reliability_metrics_percentiles_filters_bounds_and_buckets(
    phase11_api_db: Config,
) -> None:
    """Metrics endpoint computes accurate counts, P50/P95/P99 percentiles, and time buckets."""
    client = TestClient(app)
    headers_a, user_a = _register_and_login(client, email="met_alice@agentflow.dev")
    headers_b, _ = _register_and_login(client, email="met_bob@agentflow.dev")

    now = datetime(2026, 12, 15, 10, 30, 0, tzinfo=timezone.utc)
    durations = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]

    with get_session_factory()() as db:
        for idx, dur in enumerate(durations):
            db.add(
                ReliabilityMetricEvent(
                    owner_id=user_a,
                    component=ReliabilityComponent.LLM,
                    operation="llm_call:openai",
                    status="SUCCEEDED" if idx < 8 else "FAILED",
                    error_code=None if idx < 8 else "LLM_HTTP_503",
                    failure_category=FailureCategory.NONE if idx < 8 else FailureCategory.TRANSIENT,
                    duration_ms=dur,
                    created_at=now - timedelta(hours=1 if idx < 5 else 0),
                )
            )
        # Different component that must be filtered out when component=LLM
        db.add(
            ReliabilityMetricEvent(
                owner_id=user_a,
                component=ReliabilityComponent.EXECUTION,
                operation="start_execution",
                status="SUCCEEDED",
                failure_category=FailureCategory.NONE,
                duration_ms=999.0,
                created_at=now,
            )
        )
        db.commit()

    resp = client.get(
        "/api/reliability/metrics",
        headers=headers_a,
        params={
            "start_date": (now - timedelta(hours=3)).isoformat(),
            "end_date": (now + timedelta(hours=1)).isoformat(),
            "component": "LLM",
            "interval": "hour",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_requests"] == 10
    assert data["success_count"] == 8
    assert data["failure_count"] == 2
    assert data["success_rate"] == 80.0
    assert data["average_duration_ms"] == 55.0
    assert data["p50_duration_ms"] == 55.0
    assert data["p95_duration_ms"] == 95.5
    assert data["p99_duration_ms"] == 99.1
    assert len(data["buckets"]) == 2

    # Excessively large window (>90 days) rejected -> 422
    too_wide = client.get(
        "/api/reliability/metrics",
        headers=headers_a,
        params={
            "start_date": (now - timedelta(days=120)).isoformat(),
            "end_date": now.isoformat(),
        },
    )
    assert too_wide.status_code == 422
    assert (
        client.get(
            "/api/reliability/metrics",
            headers=headers_a,
            params={"component": "INVALID_COMP"},
        ).status_code
        == 422
    )

    # Bob sees empty metrics cleanly
    bob_metrics = client.get(
        "/api/reliability/metrics",
        headers=headers_b,
        params={
            "start_date": (now - timedelta(days=1)).isoformat(),
            "end_date": (now + timedelta(hours=1)).isoformat(),
        },
    ).json()
    assert bob_metrics["total_requests"] == 0
    assert bob_metrics["p99_duration_ms"] == 0.0


# ---------------------------------------------------------------------------
# 2. Failure Analytics & Secret Scrubbing Tests
# ---------------------------------------------------------------------------


def test_failure_analytics_grouping_pagination_and_secret_scrubbing(
    phase11_api_db: Config,
) -> None:
    """Failures endpoint groups cleanly, paginates, isolates owners, and never leaks secrets."""
    client = TestClient(app)
    headers_a, user_a = _register_and_login(client, email="fail_alice@agentflow.dev")
    headers_b, _ = _register_and_login(client, email="fail_bob@agentflow.dev")

    secret_token = "sk-live-secret-token-should-never-appear-12345"
    secret_dsn = "postgresql+psycopg://postgres:VerySecretPw@localhost:5432/agentflow"
    eid = uuid.uuid4()
    now = datetime.now(timezone.utc)

    with get_session_factory()() as db:
        for attempt in range(3):
            db.add(
                ReliabilityMetricEvent(
                    owner_id=user_a,
                    component=ReliabilityComponent.LLM,
                    operation=f"llm_call:Bearer {secret_token}",
                    entity_id=eid,
                    status="FAILED",
                    error_code=f"TIMEOUT {secret_dsn}",
                    failure_category=FailureCategory.TIMEOUT,
                    retry_attempt=attempt,
                    duration_ms=500.0,
                    metadata_json={"api_key": secret_token, "raw_prompt": "hidden"},
                    created_at=now - timedelta(minutes=10 - attempt),
                )
            )
        db.add(
            ReliabilityMetricEvent(
                owner_id=user_a,
                component=ReliabilityComponent.EXECUTION,
                operation="execute_session",
                entity_id=uuid.uuid4(),
                status="FAILED",
                error_code="EXECUTION_TASK_FAILED",
                failure_category=FailureCategory.INTERNAL,
                retry_attempt=1,
                duration_ms=100.0,
                created_at=now,
            )
        )
        db.commit()

    page1 = client.get(
        "/api/reliability/failures",
        headers=headers_a,
        params={"limit": 1, "offset": 0},
    )
    assert page1.status_code == 200
    body1 = page1.json()
    assert body1["total"] == 2
    assert len(body1["items"]) == 1
    assert secret_token not in page1.text
    assert "VerySecretPw" not in page1.text

    timeout_only = client.get(
        "/api/reliability/failures",
        headers=headers_a,
        params={"failure_category": "TIMEOUT"},
    )
    assert timeout_only.status_code == 200
    t_data = timeout_only.json()
    assert t_data["total"] == 1
    item = t_data["items"][0]
    assert item["occurrence_count"] == 3
    assert item["max_retry_attempt"] == 2
    assert item["avg_retry_attempt"] == 1.0
    assert item["related_entity_id"] == str(eid)
    assert secret_token not in timeout_only.text
    assert "VerySecretPw" not in timeout_only.text

    assert client.get("/api/reliability/failures", headers=headers_b).json()["total"] == 0


# ---------------------------------------------------------------------------
# 3. Circuit Breaker Listing, Authorization & Concurrent Reset Tests
# ---------------------------------------------------------------------------


def test_circuit_breaker_list_authorization_validation_and_concurrent_reset(
    phase11_api_db: Config,
) -> None:
    """Only authorized admins can reset system breakers; resets are atomic and concurrent-safe."""
    client = TestClient(app)
    headers_admin, admin_id = _register_and_login(
        client, email="rel_admin@agentflow.dev", full_name="Rel Admin"
    )
    headers_user, user_id = _register_and_login(
        client, email="regular_user@agentflow.dev", full_name="Regular User"
    )

    now = datetime.now(timezone.utc)
    user_key = f"user:{user_id}:custom_tool"
    other_user_key = f"user:{admin_id}:private_tool"
    with get_session_factory()() as db:
        db.add_all(
            [
                CircuitBreakerState(
                    service_key="llm:openai_compatible",
                    state=CircuitBreakerStatus.OPEN,
                    failure_count=5,
                    last_error_code="LLM_TIMEOUT",
                    opened_at=now - timedelta(seconds=10),
                    next_retry_at=now + timedelta(seconds=20),
                ),
                CircuitBreakerState(
                    service_key=user_key,
                    state=CircuitBreakerStatus.OPEN,
                    failure_count=3,
                    last_error_code="TOOL_TIMEOUT",
                    opened_at=now - timedelta(seconds=5),
                    next_retry_at=now + timedelta(seconds=25),
                ),
                CircuitBreakerState(
                    service_key=other_user_key,
                    state=CircuitBreakerStatus.OPEN,
                    failure_count=2,
                ),
            ]
        )
        db.commit()

    # Regular user sees system breaker + own user breaker, never admin's user-scoped breaker
    list_user = client.get("/api/reliability/circuit-breakers", headers=headers_user)
    assert list_user.status_code == 200
    keys_user = {item["service_key"] for item in list_user.json()["items"]}
    assert "llm:openai_compatible" in keys_user
    assert user_key in keys_user
    assert other_user_key not in keys_user

    # Regular user CANNOT reset system circuit breaker -> 403
    unauth_reset = client.post(
        "/api/reliability/circuit-breakers/llm:openai_compatible/reset",
        headers=headers_user,
        json={"reason": "Attempted override"},
    )
    assert unauth_reset.status_code == 403

    # Invalid / secret-like service keys rejected -> 422, missing valid key -> 404
    assert (
        client.post(
            "/api/reliability/circuit-breakers/sk-secret-key-999/reset",
            headers=headers_admin,
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/reliability/circuit-breakers/llm:nonexistent_provider/reset",
            headers=headers_admin,
        ).status_code
        == 404
    )

    # Regular user CAN reset their own user-scoped breaker
    own_reset = client.post(
        f"/api/reliability/circuit-breakers/{user_key}/reset",
        headers=headers_user,
    )
    assert own_reset.status_code == 200
    assert own_reset.json()["circuit_breaker"]["state"] == "CLOSED"

    # Admin concurrent reset safety on OPEN system breaker
    barrier = threading.Barrier(4)
    results: list[int] = []
    lock = threading.Lock()

    def _concurrent_reset() -> None:
        local_client = TestClient(app)
        barrier.wait(timeout=5.0)
        res = local_client.post(
            "/api/reliability/circuit-breakers/llm:openai_compatible/reset",
            headers=headers_admin,
            json={"reason": "Operator verified upstream health"},
        )
        with lock:
            results.append(res.status_code)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_concurrent_reset) for _ in range(4)]
        for f in futs:
            f.result()

    assert all(code == 200 for code in results)
    with get_session_factory()() as db:
        cb = db.scalar(
            select(CircuitBreakerState).where(
                CircuitBreakerState.service_key == "llm:openai_compatible"
            )
        )
        assert cb is not None
        assert cb.state == CircuitBreakerStatus.CLOSED
        assert cb.failure_count == 0
        assert cb.next_retry_at is None
        reset_evs = list(
            db.scalars(
                select(ReliabilityMetricEvent).where(
                    ReliabilityMetricEvent.operation == "circuit:llm:openai_compatible",
                    ReliabilityMetricEvent.status == "RESET",
                )
            ).all()
        )
        assert len(reset_evs) >= 1


# ---------------------------------------------------------------------------
# 4. Stale Execution Listing & Recovery API Tests
# ---------------------------------------------------------------------------


def test_stale_execution_api_listing_eligibility_recovery_and_security_guards(
    phase11_api_db: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stale execution API protects completed tasks, HITL approvals, uncertain runs, and ownership."""
    client = TestClient(app)
    headers_a, user_a = _register_and_login(client, email="stale_a@agentflow.dev")
    headers_b, _ = _register_and_login(client, email="stale_b@agentflow.dev")
    proj_a, task_ids = _seed_project_and_tasks(user_a, num_tasks=2)

    specs_safe = [
        ExecutionTaskSpec(
            task_id=str(task_ids[0]),
            title="Step 1 Done",
            description="Already finished before crash",
            tool_name="python_calculate",
            tool_arguments={"expression": "2 + 2"},
        ),
        ExecutionTaskSpec(
            task_id=str(task_ids[1]),
            title="Step 2 Pending",
            description="Safe calculation to resume",
            tool_name="python_calculate",
            tool_arguments={"expression": "8 * 3"},
        ),
    ]
    specs_write = [
        ExecutionTaskSpec(
            task_id=str(task_ids[0]),
            title="Restricted Write",
            description="Write output artifact",
            tool_name="workspace_write_file",
            tool_arguments={"relative_path": "out.txt", "content": "secret-token-xyz"},
        )
    ]

    now = datetime.now(timezone.utc)
    eligible_id = uuid.uuid4()
    uncertain_id = uuid.uuid4()
    restricted_id = uuid.uuid4()

    with get_session_factory()() as db:
        db.add(
            ExecutionSession(
                id=eligible_id,
                owner_id=user_a,
                project_id=proj_a,
                status=ExecutionStatus.RUNNING,
                granted_permissions_json=["COMPUTE", "READ"],
                human_approved=False,
                total_tasks=2,
                completed_tasks=1,
                claim_id="worker-e",
                claim_expires_at=now - timedelta(minutes=5),
                task_specs_json=[s.model_dump() for s in specs_safe],
                encrypted_task_specs=execution_service._encrypt_execution_task_specs(
                    eligible_id, user_a, specs_safe
                ),
                structured_output_json={},
            )
        )
        db.flush()
        db.add(
            ExecutionTaskAttempt(
                execution_id=eligible_id,
                task_id=task_ids[0],
                task_title="Step 1 Done",
                attempt_number=1,
                execution_order=1,
                status=ExecutionStatus.SUCCEEDED,
                tool_name="python_calculate",
                tool_input_json={"expression": "2 + 2"},
                tool_output_json={"result": 4},
                structured_output_json={"result": 4},
            )
        )

        db.add(
            ExecutionSession(
                id=uncertain_id,
                owner_id=user_a,
                project_id=proj_a,
                status=ExecutionStatus.RUNNING,
                granted_permissions_json=["COMPUTE", "READ"],
                human_approved=False,
                total_tasks=1,
                completed_tasks=0,
                claim_id="worker-u",
                claim_expires_at=now - timedelta(minutes=5),
                task_specs_json=[specs_safe[0].model_dump()],
                encrypted_task_specs=execution_service._encrypt_execution_task_specs(
                    uncertain_id, user_a, specs_safe[:1]
                ),
                structured_output_json={},
            )
        )
        db.flush()
        db.add(
            ExecutionTaskAttempt(
                execution_id=uncertain_id,
                task_id=task_ids[0],
                task_title="Uncertain Step",
                attempt_number=1,
                execution_order=1,
                status=ExecutionStatus.RUNNING,
                tool_name="python_calculate",
                tool_input_json={"expression": "1 + 1"},
                tool_output_json={},
                structured_output_json={},
            )
        )

        r_hash = execution_service._compute_execution_spec_hash(specs_write, ["WRITE", "READ"])
        db.add(
            ExecutionSession(
                id=restricted_id,
                owner_id=user_a,
                project_id=proj_a,
                status=ExecutionStatus.RUNNING,
                granted_permissions_json=["WRITE", "READ"],
                human_approved=True,
                approved_spec_hash=r_hash,
                total_tasks=1,
                completed_tasks=0,
                claim_id="worker-r",
                claim_expires_at=now - timedelta(minutes=5),
                task_specs_json=[
                    {**s.model_dump(), "tool_arguments": {"relative_path": "out.txt", "content": "[REDACTED]"}}
                    for s in specs_write
                ],
                encrypted_task_specs=execution_service._encrypt_execution_task_specs(
                    restricted_id, user_a, specs_write
                ),
                structured_output_json={},
            )
        )
        db.add(
            ApprovalRequest(
                owner_id=user_a,
                entity_type=ApprovalEntityType.EXECUTION_SESSION,
                entity_id=restricted_id,
                status=ApprovalStatus.APPROVED,
                risk_level="HIGH",
                risk_score=75,
                risk_factors_json=[],
                policy_snapshot_json={"policy_version": 1},
                requested_by_agent="execution_agent",
                action_spec_hash=r_hash,
                redacted_payload_json={},
                consumed_at=now - timedelta(minutes=4),
            )
        )
        db.commit()

    # Cross-user isolation
    assert client.get("/api/reliability/stale-executions", headers=headers_b).json()["total"] == 0
    assert (
        client.post(
            f"/api/reliability/stale-executions/{eligible_id}/recover",
            headers=headers_b,
            json={"resume": True},
        ).status_code
        == 403
    )

    list_a = client.get("/api/reliability/stale-executions", headers=headers_a)
    assert list_a.status_code == 200
    assert "secret-token-xyz" not in list_a.text
    items_by_id = {item["execution_id"]: item for item in list_a.json()["items"]}
    assert items_by_id[str(eligible_id)]["recovery_eligible"] is True
    assert items_by_id[str(uncertain_id)]["recovery_eligible"] is False
    assert items_by_id[str(restricted_id)]["recovery_eligible"] is False

    # Spy ExecutionAgent so completed task 1 is verified skipped
    executed_exprs: list[str] = []
    orig_execute = ExecutionAgent.execute

    def _spy(self, task_specs, **kwargs):
        prior = kwargs.get("prior_completed_tasks") or {}
        for idx, sp in enumerate(task_specs, start=1):
            if idx not in prior:
                executed_exprs.append(str(sp.tool_arguments.get("expression")))
        return orig_execute(self, task_specs, **kwargs)

    monkeypatch.setattr(ExecutionAgent, "execute", _spy)

    rec_ok = client.post(
        f"/api/reliability/stale-executions/{eligible_id}/recover",
        headers=headers_a,
        json={"resume": True},
    )
    assert rec_ok.status_code == 200
    assert rec_ok.json()["recovered"] is True
    assert rec_ok.json()["recovered_status"] == "SUCCEEDED"
    assert executed_exprs == ["8 * 3"]

    # Duplicate recovery prevented cleanly (409)
    dup_rec = client.post(
        f"/api/reliability/stale-executions/{eligible_id}/recover",
        headers=headers_a,
        json={"resume": True},
    )
    assert dup_rec.status_code == 409

    # Uncertain & restricted consumed runs fail closed (never replay!)
    rec_uncertain = client.post(
        f"/api/reliability/stale-executions/{uncertain_id}/recover",
        headers=headers_a,
        json={"resume": True},
    )
    assert rec_uncertain.status_code == 200
    assert rec_uncertain.json()["recovered"] is False
    assert rec_uncertain.json()["error_code"] == "UNCERTAIN_IN_FLIGHT_REQUIRES_REVIEW"

    rec_restricted = client.post(
        f"/api/reliability/stale-executions/{restricted_id}/recover",
        headers=headers_a,
        json={"resume": True},
    )
    assert rec_restricted.status_code == 200
    assert rec_restricted.json()["recovered"] is False
    assert rec_restricted.json()["error_code"] == "APPROVAL_REPLAY_BLOCKED"


# ---------------------------------------------------------------------------
# 5. Reliability Alerts API Tests
# ---------------------------------------------------------------------------


def test_reliability_alerts_list_filter_acknowledge_and_anti_enumeration(
    phase11_api_db: Config,
) -> None:
    """Alerts support filters, atomic idempotent ack, and non-disclosing 404 across users."""
    client = TestClient(app)
    headers_a, user_a = _register_and_login(client, email="alert_a@agentflow.dev")
    headers_b, _ = _register_and_login(client, email="alert_b@agentflow.dev")

    with get_session_factory()() as db:
        a1 = ReliabilityAlert(
            owner_id=user_a,
            alert_type="STALE_RUN_DETECTED",
            severity=ReliabilityAlertSeverity.CRITICAL,
            component=ReliabilityComponent.WORKFLOW,
            title="Critical workflow alert",
            message="Workflow stalled before checkpoint.",
            is_acknowledged=False,
        )
        a2 = ReliabilityAlert(
            owner_id=user_a,
            alert_type="PROVIDER_WARN",
            severity=ReliabilityAlertSeverity.WARNING,
            component=ReliabilityComponent.LLM,
            title="LLM latency warning",
            message="Latency elevated.",
            is_acknowledged=True,
            acknowledged_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        db.add_all([a1, a2])
        db.commit()
        db.refresh(a1)
        a1_id = a1.id

    filtered = client.get(
        "/api/reliability/alerts",
        headers=headers_a,
        params={"severity": "CRITICAL", "is_acknowledged": False},
    )
    assert filtered.status_code == 200
    f_body = filtered.json()
    assert f_body["total"] == 1
    assert f_body["unacknowledged_count"] == 1
    assert f_body["items"][0]["id"] == str(a1_id)

    # Cross-user and missing IDs return identical 404
    missing_id = uuid.uuid4()
    cross_ack = client.post(f"/api/reliability/alerts/{a1_id}/acknowledge", headers=headers_b)
    miss_ack = client.post(f"/api/reliability/alerts/{missing_id}/acknowledge", headers=headers_a)
    assert cross_ack.status_code == 404
    assert miss_ack.status_code == 404

    # Owner atomic ack succeeds and repeats idempotently
    ack1 = client.post(f"/api/reliability/alerts/{a1_id}/acknowledge", headers=headers_a)
    assert ack1.status_code == 200
    ts1 = ack1.json()["alert"]["acknowledged_at"]
    assert ack1.json()["alert"]["is_acknowledged"] is True
    ack2 = client.post(f"/api/reliability/alerts/{a1_id}/acknowledge", headers=headers_a)
    assert ack2.status_code == 200
    assert ack2.json()["alert"]["acknowledged_at"] == ts1


# ---------------------------------------------------------------------------
# 6. Health Readiness Tests
# ---------------------------------------------------------------------------


def test_health_readiness_healthy_stalled_warning_migration_and_db_failure(
    phase11_api_db: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Readiness reports ready on migrated DB, preserves legacy health routes, and fails closed safely."""
    client = TestClient(app)

    # Existing /api/health and /api/health/db remain compatible
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/health/db").status_code == 200

    # Healthy readiness
    ready = client.get("/api/health/readiness")
    assert ready.status_code == 200
    r_data = ready.json()
    assert r_data["status"] == "ready"
    assert r_data["ready"] is True
    checks = {c["name"]: c for c in r_data["checks"]}
    assert checks["database"]["status"] == "ok"
    assert checks["migrations"]["status"] == "ok"
    assert checks["reliability_tables"]["status"] == "ok"
    assert checks["stalled_executions"]["status"] == "ok"

    # Stalled execution raises warn status cleanly without leaking secrets
    headers, owner_id = _register_and_login(client, email="ready_u@agentflow.dev")
    assert headers
    proj_id, _ = _seed_project_and_tasks(owner_id, num_tasks=1)
    with get_session_factory()() as db:
        db.add(
            ExecutionSession(
                owner_id=owner_id,
                project_id=proj_id,
                status=ExecutionStatus.RUNNING,
                total_tasks=1,
                completed_tasks=0,
                claim_id="stalled-ready",
                claim_expires_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                task_specs_json=[],
                structured_output_json={},
            )
        )
        db.commit()

    ready_warn = client.get("/api/health/readiness")
    assert ready_warn.status_code == 200
    checks_w = {c["name"]: c for c in ready_warn.json()["checks"]}
    assert checks_w["stalled_executions"]["status"] == "warn"
    assert checks_w["stalled_executions"]["metadata"]["stalled_execution_count"] == 1

    # Downgrade to 0011 -> migration mismatch 503
    command.downgrade(phase11_api_db, "0011_phase10_hitl_governance")
    mismatch = client.get("/api/health/readiness")
    assert mismatch.status_code == 503
    assert mismatch.json()["ready"] is False
    mig_check = {c["name"]: c for c in mismatch.json()["checks"]}["migrations"]
    assert mig_check["status"] == "error"

    # Re-upgrade to head, then simulate missing reliability table -> 503 not_ready
    command.upgrade(phase11_api_db, "head")
    with get_session_factory()() as db:
        db.execute(text("DROP TABLE reliability_alerts"))
        db.commit()
    missing_tbl = client.get("/api/health/readiness")
    assert missing_tbl.status_code == 503
    assert missing_tbl.json()["ready"] is False
    tbl_check = {c["name"]: c for c in missing_tbl.json()["checks"]}["reliability_tables"]
    assert tbl_check["status"] == "error"
    assert "reliability_alerts" in tbl_check["metadata"]["missing_tables"]

    # Unreachable DB -> 503 without leaking DSN/password
    secret_pw = "SuperSecretReadinessPass!"
    monkeypatch.setenv(
        "DATABASE_URL",
        f"postgresql+psycopg://postgres:{secret_pw}@127.0.0.1:59999/agentflow_down",
    )
    get_settings.cache_clear()
    reset_db_state()
    down = client.get("/api/health/readiness")
    assert down.status_code == 503
    assert down.json()["ready"] is False
    assert secret_pw not in down.text
    assert "127.0.0.1:59999" not in down.text
