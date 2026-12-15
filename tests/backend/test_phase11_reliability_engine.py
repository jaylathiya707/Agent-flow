"""Phase 11 Step 3 tests: Durable circuit breakers, LLM retry engine, execution & workflow recovery, telemetry security."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import threading
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.execution import ExecutionAgent, ExecutionTaskSpec  # noqa: E402
from ai_engine.planner import (  # noqa: E402
    LLMAuthenticationError,
    LLMCircuitOpenError,
    LLMMalformedOutputError,
    LLMProviderError,
    LLMRateLimitError,
    LLMRetryPolicy,
    LLMTimeoutError,
    LLMValidationError,
    OpenAICompatibleLLMProvider,
)
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalEntityType,
    ApprovalStatus,
    CircuitBreakerStatus,
    ExecutionStatus,
    FailureCategory,
    PlanStatus,
    ReliabilityComponent,
    TaskPriority,
    TaskStatus,
    WorkflowStatus,
)
from app.models.execution import (  # noqa: E402
    ExecutionEvent,
    ExecutionSession,
    ExecutionTaskAttempt,
)
from app.models.governance import ApprovalRequest  # noqa: E402
from app.models.planner import PlanningSession  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.reliability import (  # noqa: E402
    CircuitBreakerState,
    ReliabilityAlert,
    ReliabilityMetricEvent,
)
from app.models.task import Task  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.workflow import WorkflowRun  # noqa: E402
from app.schemas.execution import ExecutionStartRequest  # noqa: E402
from app.services import execution_service, orchestration_service  # noqa: E402
from app.services.circuit_breaker_service import (  # noqa: E402
    CircuitBreakerConfig,
    CircuitBreakerOpenError,
    CircuitBreakerService,
)
from app.services.exceptions import ConflictError, ForbiddenError, ResourceNotFoundError  # noqa: E402
from app.services.reliability_telemetry import (  # noqa: E402
    record_reliability_alert,
    record_reliability_event,
)

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _make_cfg(db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture
def phase11_engine_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated SQLite database upgraded through 0012_phase11_reliability."""
    db_file = tmp_path / "phase11_step3.db"
    ws_dir = tmp_path / "workspaces"
    ws_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase11-step3-jwt-secret-key-32bytes!")
    monkeypatch.setenv("WORKFLOW_SECRET_ENCRYPTION_KEY", "phase11-step3-workflow-aes-key-32b!")
    monkeypatch.setenv("EXECUTION_WORKSPACE_ROOT", str(ws_dir))
    monkeypatch.setenv("LLM_PROVIDER", "fallback")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    get_settings.cache_clear()
    reset_db_state()

    command.upgrade(_make_cfg(db_url), "head")
    yield ws_dir
    reset_db_state()


def _seed_owner(email: str = "rel_owner@agentflow.dev") -> User:
    with get_session_factory()() as db:
        user = User(
            full_name="Reliability Owner",
            email=email,
            password_hash="not-a-real-hash",
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user


def _register_and_login(
    client: TestClient,
    *,
    email: str,
    full_name: str = "Test User",
) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": "StrongPassword123!"},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword123!"},
    )
    assert login.status_code == 200
    token = login.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. Durable Circuit Breaker Tests
# ---------------------------------------------------------------------------


def test_circuit_breaker_lifecycle_persistence_and_probe_transitions(
    phase11_engine_db: Path,
) -> None:
    """Verify CLOSED->OPEN->HALF_OPEN->CLOSED, HALF_OPEN failure->OPEN, restart persistence, and non-transient filtering."""
    now_box = [datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)]
    cfg = CircuitBreakerConfig(
        failure_threshold=2,
        recovery_timeout_seconds=15.0,
        half_open_probe_timeout_seconds=10.0,
        success_threshold=1,
    )
    factory = get_session_factory()
    breaker = CircuitBreakerService(
        factory,
        config=cfg,
        now_fn=lambda: now_box[0],
        component=ReliabilityComponent.LLM,
    )

    # Non-transient failures must NOT open the circuit
    st0 = breaker.record_failure("llm:openai", error_code="LLM_AUTH_HTTP_401", transient=False)
    assert st0.state == CircuitBreakerStatus.CLOSED
    assert st0.failure_count == 0

    # Transient failures 1 and 2 trip CLOSED -> OPEN
    st1 = breaker.record_failure("llm:openai", error_code="LLM_TIMEOUT", transient=True)
    assert st1.state == CircuitBreakerStatus.CLOSED
    assert st1.failure_count == 1

    st2 = breaker.record_failure("llm:openai", error_code="LLM_HTTP_503", transient=True)
    assert st2.state == CircuitBreakerStatus.OPEN
    assert st2.failure_count == 2
    assert st2.next_retry_at is not None

    # Persisted across a fresh CircuitBreakerService instance ("service restart")
    restarted = CircuitBreakerService(
        factory,
        config=cfg,
        now_fn=lambda: now_box[0],
        component=ReliabilityComponent.LLM,
    )
    with pytest.raises(CircuitBreakerOpenError) as open_exc:
        restarted.before_call("llm:openai")
    assert open_exc.value.error_code == "CIRCUIT_OPEN"

    # Advance clock past cooldown -> single HALF_OPEN probe allowed, then probe fails -> back to OPEN
    now_box[0] = now_box[0] + timedelta(seconds=16)
    mode = restarted.before_call("llm:openai")
    assert mode == "HALF_OPEN_PROBE"

    st_reopened = restarted.record_failure("llm:openai", error_code="LLM_HTTP_502", transient=True)
    assert st_reopened.state == CircuitBreakerStatus.OPEN
    with pytest.raises(CircuitBreakerOpenError):
        restarted.before_call("llm:openai")

    # Wait second cooldown -> HALF_OPEN probe succeeds -> CLOSED and counters reset
    now_box[0] = now_box[0] + timedelta(seconds=16)
    assert restarted.before_call("llm:openai") == "HALF_OPEN_PROBE"
    st_closed = restarted.record_success("llm:openai")
    assert st_closed.state == CircuitBreakerStatus.CLOSED
    assert st_closed.failure_count == 0
    assert st_closed.last_error_code is None

    with factory() as db:
        events = list(
            db.scalars(
                select(ReliabilityMetricEvent).where(
                    ReliabilityMetricEvent.operation == "circuit:llm:openai"
                )
            ).all()
        )
        statuses = {ev.status for ev in events}
        assert {"OPEN", "HALF_OPEN", "CLOSED"}.issubset(statuses)


def test_circuit_breaker_concurrent_half_open_probe_prevention(
    phase11_engine_db: Path,
) -> None:
    """Only one worker may hold the HALF_OPEN recovery probe at a time."""
    now_box = [datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)]
    cfg = CircuitBreakerConfig(
        failure_threshold=1,
        recovery_timeout_seconds=10.0,
        half_open_probe_timeout_seconds=20.0,
    )
    factory = get_session_factory()
    breaker = CircuitBreakerService(factory, config=cfg, now_fn=lambda: now_box[0])
    breaker.record_failure("tool:web_search", error_code="TOOL_TIMEOUT", transient=True)
    now_box[0] = now_box[0] + timedelta(seconds=11)

    barrier = threading.Barrier(4)
    allowed: list[str] = []
    rejected: list[str] = []
    lock = threading.Lock()

    def _worker() -> None:
        local_cb = CircuitBreakerService(factory, config=cfg, now_fn=lambda: now_box[0])
        barrier.wait(timeout=5.0)
        try:
            mode = local_cb.before_call("tool:web_search")
            with lock:
                allowed.append(mode)
        except CircuitBreakerOpenError as exc:
            with lock:
                rejected.append(exc.error_code)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_worker) for _ in range(4)]
        for f in futures:
            f.result()

    assert allowed == ["HALF_OPEN_PROBE"]
    assert len(rejected) == 3


def test_circuit_breaker_fails_closed_on_invalid_state_or_db_error(
    phase11_engine_db: Path,
) -> None:
    """Corrupted DB state or storage errors fail closed with CircuitBreakerOpenError."""
    factory = get_session_factory()
    with factory() as db:
        db.execute(
            text(
                "INSERT INTO circuit_breaker_states (service_key, state, failure_count, success_count, updated_at) "
                "VALUES (:sk, :st, 99, 0, CURRENT_TIMESTAMP)"
            ),
            {"sk": "llm:corrupt", "st": "UNKNOWN_CORRUPT_STATE"},
        )
        db.commit()

    breaker = CircuitBreakerService(factory)
    with pytest.raises(CircuitBreakerOpenError):
        breaker.before_call("llm:corrupt")

    def _broken_session_factory():
        raise OperationalError("SELECT 1", None, Exception("db down"))

    broken_breaker = CircuitBreakerService(_broken_session_factory)
    with pytest.raises(CircuitBreakerOpenError):
        broken_breaker.before_call("llm:any")


# ---------------------------------------------------------------------------
# 2. LLM Retry, Backoff, Jitter, Retry-After & Circuit Integration Tests
# ---------------------------------------------------------------------------


def test_llm_retry_transient_success_exponential_backoff_and_jitter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transient 503 and timeout recover on attempt 3 with jittered exponential backoff and zero secret leakage."""
    sleeps: list[float] = []
    now = [0.0]

    def _fake_sleep(sec: float) -> None:
        sleeps.append(round(sec, 4))
        now[0] += sec

    telemetry: list[dict] = []
    attempts = {"count": 0}

    class _FakeResp:
        def __init__(self, status_code: int, payload: dict, headers: dict | None = None):
            self.status_code = status_code
            self._payload = payload
            self.headers = headers or {}

        def json(self) -> dict:
            return self._payload

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, endpoint: str, *, headers: dict, json: dict):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise httpx.ReadTimeout("timeout")
            if attempts["count"] == 2:
                return _FakeResp(503, {"error": "unavailable"})
            return _FakeResp(
                200,
                {"choices": [{"message": {"content": '{"summary":"ok","tasks":[]}'}}]},
            )

    monkeypatch.setattr(httpx, "Client", _FakeClient)

    provider = OpenAICompatibleLLMProvider(
        api_key="sk-secret-unit-test-token-9999",
        retry_policy=LLMRetryPolicy(
            max_attempts=3,
            base_delay_seconds=1.0,
            backoff_multiplier=2.0,
            max_delay_seconds=8.0,
            jitter_ratio=0.25,
            total_deadline_seconds=30.0,
        ),
        telemetry_hook=telemetry.append,
        sleep_fn=_fake_sleep,
        clock_fn=lambda: now[0],
        random_fn=lambda: 1.0,  # +25% deterministic upper jitter
    )
    out = provider.generate_structured_json(
        system_prompt="sys", user_prompt="usr", timeout_seconds=5.0
    )
    assert out == {"summary": "ok", "tasks": []}
    assert attempts["count"] == 3
    # Attempt 1 delay = 1.0 * 1.25 = 1.25s; Attempt 2 delay = 2.0 * 1.25 = 2.5s
    assert sleeps == [1.25, 2.5]
    assert len(telemetry) == 3
    assert [ev["status"] for ev in telemetry] == ["RETRYING", "RETRYING", "SUCCEEDED"]
    assert "sk-secret-unit-test-token-9999" not in str(telemetry)


def test_llm_retry_respects_retry_after_and_deadline_and_stops_on_exhaustion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """429 Retry-After delays retries cleanly up to cap, and deadline stops excessive waits."""
    sleeps: list[float] = []
    now = [0.0]
    calls = {"count": 0}

    class _Resp429:
        status_code = 429
        headers = {"Retry-After": "1.5"}

        def json(self):
            return {}

    class _Client429:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            calls["count"] += 1
            return _Resp429()

    monkeypatch.setattr(httpx, "Client", _Client429)

    provider = OpenAICompatibleLLMProvider(
        api_key="sk-test",
        retry_policy=LLMRetryPolicy(
            max_attempts=3,
            base_delay_seconds=0.1,
            max_retry_after_seconds=5.0,
            jitter_ratio=0.0,
            total_deadline_seconds=2.5,
        ),
        sleep_fn=lambda sec: (sleeps.append(round(sec, 3)), now.__setitem__(0, now[0] + sec)),
        clock_fn=lambda: now[0],
        random_fn=lambda: 0.5,
    )
    with pytest.raises(LLMRateLimitError):
        provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=5.0)
    # 1st fail waits 1.5s (now=1.5); 2nd fail needs 1.5s which would exceed deadline 2.5s -> stops immediately!
    assert calls["count"] == 2
    assert sleeps == [1.5]


@pytest.mark.parametrize(
    ("status_code", "content", "exc_cls"),
    [
        (401, "", LLMAuthenticationError),
        (403, "", LLMAuthenticationError),
        (400, "", LLMValidationError),
        (422, "", LLMValidationError),
        (200, "not-valid-json{{{", LLMMalformedOutputError),
    ],
)
def test_llm_does_not_retry_non_retryable_errors(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    content: str,
    exc_cls: type[LLMProviderError],
) -> None:
    """Auth (401/403), validation (400/422), and malformed JSON output fail immediately on attempt 1."""
    calls = {"count": 0}

    class _FakeResp:
        headers: dict = {}

        def __init__(self):
            self.status_code = status_code

        def json(self):
            return {"choices": [{"message": {"content": content}}]}

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            calls["count"] += 1
            return _FakeResp()

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    provider = OpenAICompatibleLLMProvider(
        api_key="sk-secret-bad",
        retry_policy=LLMRetryPolicy(max_attempts=4, base_delay_seconds=0.01),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(exc_cls):
        provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=5.0)
    assert calls["count"] == 1


def test_llm_provider_circuit_breaker_integration(
    phase11_engine_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exhausted transient failures open persistent LLM circuit; subsequent calls skip HTTP completely."""
    calls = {"count": 0}

    class _TimeoutClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            calls["count"] += 1
            raise httpx.ReadTimeout("provider slow")

    monkeypatch.setattr(httpx, "Client", _TimeoutClient)
    now_box = [datetime(2026, 12, 14, 12, 0, 0, tzinfo=timezone.utc)]
    breaker = CircuitBreakerService(
        get_session_factory(),
        config=CircuitBreakerConfig(failure_threshold=2, recovery_timeout_seconds=20.0),
        now_fn=lambda: now_box[0],
        component=ReliabilityComponent.LLM,
    )
    provider = OpenAICompatibleLLMProvider(
        api_key="sk-secret-cb-test",
        provider_name="openai_test",
        retry_policy=LLMRetryPolicy(max_attempts=2, base_delay_seconds=0.0, jitter_ratio=0.0),
        circuit_breaker=breaker,
        sleep_fn=lambda _s: None,
    )

    # First call: 2 attempts fail -> failure_count=2 -> circuit OPEN
    with pytest.raises(LLMTimeoutError):
        provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=2.0)
    assert calls["count"] == 2

    # Second call: circuit OPEN -> skipped without touching httpx!
    with pytest.raises(LLMCircuitOpenError):
        provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=2.0)
    assert calls["count"] == 2


# ---------------------------------------------------------------------------
# 3. Standalone Execution Leases, Heartbeat, Stale Detection & Safe Recovery
# ---------------------------------------------------------------------------


def _seed_project_and_tasks(
    owner_id: uuid.UUID,
    *,
    num_tasks: int = 2,
) -> tuple[uuid.UUID, list[uuid.UUID]]:
    with get_session_factory()() as db:
        proj = Project(owner_id=owner_id, name="Recovery Test Project", description="Phase 11")
        db.add(proj)
        db.flush()
        task_ids: list[uuid.UUID] = []
        for idx in range(num_tasks):
            t = Task(
                project_id=proj.id,
                title=f"Compute Task {idx + 1}",
                description=f"Task {idx + 1} safe calculation",
                status=TaskStatus.TODO,
                priority=TaskPriority.MEDIUM,
            )
            db.add(t)
            db.flush()
            task_ids.append(t.id)
        db.commit()
        return proj.id, task_ids


def test_execution_claim_heartbeat_release_and_concurrent_lock(
    phase11_engine_db: Path,
) -> None:
    """Verify atomic execution claim acquisition, concurrent denial, heartbeat renewal, and ownership."""
    owner = _seed_owner("lease_owner@agentflow.dev")
    other = _seed_owner("lease_other@agentflow.dev")
    project_id, task_ids = _seed_project_and_tasks(owner.id, num_tasks=1)

    with get_session_factory()() as db:
        started = execution_service.start_execution(
            db,
            owner_id=owner.id,
            payload=ExecutionStartRequest(
                project_id=project_id,
                task_id=task_ids[0],
                queue_only=True,
                task_overrides=[
                    {"tool_name": "python_calculate", "tool_arguments": {"expression": "2 + 3"}}
                ],
            ),
        )
        exec_id = started.id

    with get_session_factory()() as db1:
        claim = execution_service.acquire_execution_claim(
            db1,
            execution_id=exec_id,
            owner_id=owner.id,
            allowed_statuses=(ExecutionStatus.QUEUED,),
            lease_seconds=30,
        )
        assert isinstance(claim, str) and len(claim) >= 16

    # Second concurrent caller must fail closed
    with get_session_factory()() as db2:
        with pytest.raises(ConflictError):
            execution_service.acquire_execution_claim(
                db2,
                execution_id=exec_id,
                owner_id=owner.id,
                allowed_statuses=(ExecutionStatus.QUEUED, ExecutionStatus.RUNNING),
            )
        # Other user cannot renew owner's lease (CAS returns 0 rows -> ConflictError without disclosing state)
        with pytest.raises(ConflictError):
            execution_service.renew_execution_claim(
                db2, execution_id=exec_id, owner_id=other.id, claim_id=claim
            )
        # Wrong claim_id rejected
        with pytest.raises(ConflictError):
            execution_service.renew_execution_claim(
                db2, execution_id=exec_id, owner_id=owner.id, claim_id="wrong-claim"
            )
        # Valid heartbeat extends expiration
        new_exp = execution_service.renew_execution_claim(
            db2, execution_id=exec_id, owner_id=owner.id, claim_id=claim, lease_seconds=120
        )
        assert new_exp > datetime.now(timezone.utc) + timedelta(seconds=60)
        # Release succeeds only for holder
        assert not execution_service.release_execution_claim(
            db2, execution_id=exec_id, owner_id=owner.id, claim_id="wrong-claim"
        )
        assert execution_service.release_execution_claim(
            db2, execution_id=exec_id, owner_id=owner.id, claim_id=claim
        )


def test_stale_execution_recovery_skips_succeeded_tasks_and_blocks_uncertain_or_consumed(
    phase11_engine_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify safe recovery never repeats SUCCEEDED tasks, fails uncertain in-flight attempts, and blocks consumed restricted approvals."""
    owner = _seed_owner("recovery_owner@agentflow.dev")
    other = _seed_owner("recovery_other@agentflow.dev")
    project_id, task_ids = _seed_project_and_tasks(owner.id, num_tasks=2)

    specs = [
        ExecutionTaskSpec(
            task_id=str(task_ids[0]),
            title="Step 1 Completed Before Crash",
            description="Already finished step",
            tool_name="python_calculate",
            tool_arguments={"expression": "3 * 7"},
        ),
        ExecutionTaskSpec(
            task_id=str(task_ids[1]),
            title="Step 2 Never Started",
            description="Pending step after crash",
            tool_name="python_calculate",
            tool_arguments={"expression": "5 + 5"},
        ),
    ]

    with get_session_factory()() as db:
        exec_id = uuid.uuid4()
        enc = execution_service._encrypt_execution_task_specs(exec_id, owner.id, specs)
        stale_exec = ExecutionSession(
            id=exec_id,
            owner_id=owner.id,
            project_id=project_id,
            status=ExecutionStatus.RUNNING,
            granted_permissions_json=["COMPUTE", "READ"],
            human_approved=False,
            total_tasks=2,
            completed_tasks=1,
            claim_id="crashed-worker-claim",
            claim_expires_at=datetime.now(timezone.utc) - timedelta(minutes=5),
            task_specs_json=[s.model_dump() for s in specs],
            encrypted_task_specs=enc,
            structured_output_json={},
        )
        db.add(stale_exec)
        db.flush()
        db.add(
            ExecutionTaskAttempt(
                execution_id=exec_id,
                task_id=task_ids[0],
                task_title="Step 1 Completed Before Crash",
                attempt_number=1,
                execution_order=1,
                status=ExecutionStatus.SUCCEEDED,
                tool_name="python_calculate",
                tool_input_json={"expression": "3 * 7"},
                tool_output_json={"result": 21},
                structured_output_json={"result": 21},
            )
        )
        db.commit()

    # Track actual python_calculate invocations during recovery
    executed_expressions: list[str] = []
    orig_exec_task = ExecutionAgent.execute

    def _spy_execute(self, task_specs, **kwargs):
        prior = kwargs.get("prior_completed_tasks") or {}
        for idx, spec in enumerate(task_specs, start=1):
            if idx not in prior:
                executed_expressions.append(str(spec.tool_arguments.get("expression")))
        return orig_exec_task(self, task_specs, **kwargs)

    monkeypatch.setattr(ExecutionAgent, "execute", _spy_execute)

    with get_session_factory()() as db:
        # Cross-user visibility isolated
        assert execution_service.detect_stale_executions(db, owner_id=other.id) == []
        stale_rows = execution_service.detect_stale_executions(db, owner_id=owner.id)
        assert [r.id for r in stale_rows] == [exec_id]

        with pytest.raises(ForbiddenError):
            execution_service.recover_stale_execution(
                db, exec_id, owner_id=other.id, resume=True
            )

        recovered = execution_service.recover_stale_execution(
            db, exec_id, owner_id=owner.id, resume=True
        )
        assert recovered.status == ExecutionStatus.SUCCEEDED
        assert recovered.completed_tasks == 2
        db_exec = db.get(ExecutionSession, exec_id)
        assert db_exec is not None and db_exec.duration_ms is not None and db_exec.duration_ms >= 0.0
        assert db_exec.error_code is None
        # Step 1 (3 * 7) MUST NOT re-execute! Only Step 2 (5 + 5) runs.
        assert executed_expressions == ["5 + 5"]

    # Case B: Uncertain in-flight RUNNING attempt must fail closed instead of blindly replaying
    with get_session_factory()() as db:
        uncertain_id = uuid.uuid4()
        enc_u = execution_service._encrypt_execution_task_specs(uncertain_id, owner.id, specs[:1])
        u_row = ExecutionSession(
            id=uncertain_id,
            owner_id=owner.id,
            project_id=project_id,
            status=ExecutionStatus.RUNNING,
            granted_permissions_json=["COMPUTE", "READ"],
            human_approved=False,
            total_tasks=1,
            completed_tasks=0,
            claim_id="worker-u",
            claim_expires_at=datetime.now(timezone.utc) - timedelta(minutes=2),
            task_specs_json=[specs[0].model_dump()],
            encrypted_task_specs=enc_u,
            structured_output_json={},
        )
        db.add(u_row)
        db.flush()
        db.add(
            ExecutionTaskAttempt(
                execution_id=uncertain_id,
                task_id=task_ids[0],
                task_title="In-flight Ambiguous Task",
                attempt_number=1,
                execution_order=1,
                status=ExecutionStatus.RUNNING,
                tool_name="python_calculate",
                tool_input_json={"expression": "1 + 1"},
                tool_output_json={},
                structured_output_json={},
            )
        )
        db.commit()

        failed_rec = execution_service.recover_stale_execution(
            db, uncertain_id, owner_id=owner.id, resume=True
        )
        assert failed_rec.status == ExecutionStatus.FAILED
        db.expire_all()
        u_db = db.get(ExecutionSession, uncertain_id)
        assert u_db is not None and u_db.error_code == "UNCERTAIN_IN_FLIGHT_REQUIRES_REVIEW"
        alerts = list(
            db.scalars(select(ReliabilityAlert).where(ReliabilityAlert.owner_id == owner.id)).all()
        )
        assert any(a.alert_type == "STALE_EXECUTION_REQUIRES_REVIEW" and "review" in a.title.lower() for a in alerts)

    # Case C: Restricted execution with consumed Phase 10 approval -> APPROVAL_REPLAY_BLOCKED
    with get_session_factory()() as db:
        r_id = uuid.uuid4()
        r_specs = [
            ExecutionTaskSpec(
                task_id=str(task_ids[0]),
                title="Write Report File",
                description="Restricted workspace file write",
                tool_name="workspace_write_file",
                tool_arguments={"relative_path": "report.txt", "content": "hi"},
            )
        ]
        r_enc = execution_service._encrypt_execution_task_specs(r_id, owner.id, r_specs)
        r_hash = execution_service._compute_execution_spec_hash(r_specs, ["WRITE", "READ"])
        db.add(
            ExecutionSession(
                id=r_id,
                owner_id=owner.id,
                project_id=project_id,
                status=ExecutionStatus.RUNNING,
                granted_permissions_json=["WRITE", "READ"],
                human_approved=True,
                approved_spec_hash=r_hash,
                total_tasks=1,
                completed_tasks=0,
                claim_id="worker-r",
                claim_expires_at=datetime.now(timezone.utc) - timedelta(minutes=2),
                task_specs_json=[s.model_dump() for s in r_specs],
                encrypted_task_specs=r_enc,
                structured_output_json={},
            )
        )
        db.add(
            ApprovalRequest(
                owner_id=owner.id,
                entity_type=ApprovalEntityType.EXECUTION_SESSION,
                entity_id=r_id,
                status=ApprovalStatus.APPROVED,
                risk_level="HIGH",
                risk_score=75,
                risk_factors_json=[],
                policy_snapshot_json={"policy_version": 1},
                requested_by_agent="execution_agent",
                action_spec_hash=r_hash,
                redacted_payload_json={},
                consumed_at=datetime.now(timezone.utc) - timedelta(minutes=3),
            )
        )
        db.commit()

        rec_r = execution_service.recover_stale_execution(db, r_id, owner_id=owner.id, resume=True)
        assert rec_r.status == ExecutionStatus.FAILED
        db.expire_all()
        row_r = db.get(ExecutionSession, r_id)
        assert row_r is not None and row_r.status == ExecutionStatus.FAILED
        assert row_r.error_code == "APPROVAL_REPLAY_BLOCKED"


# ---------------------------------------------------------------------------
# 4. Workflow Retry Concurrency Hardening & Telemetry Security
# ---------------------------------------------------------------------------


def test_workflow_failed_retry_concurrent_cas_protection_and_telemetry(
    phase11_engine_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent resume retries against FAILED workflow permit only one caller and log WORKFLOW_RETRY_CONFLICT."""
    with TestClient(app) as client:
        headers = _register_and_login(
            client, email="wf_cas_retry@agentflow.dev", full_name="WF CAS"
        )
        wf = client.post(
            "/api/orchestration/start",
            headers=headers,
            json={
                "goal": "Build a financial calculator API with audit reports and dashboards.",
                "max_tasks": 2,
                "max_retries": 2,
                "granted_permissions": ["COMPUTE", "TRANSFORM", "READ"],
                "task_overrides": [
                    {"tool_name": "python_calculate", "tool_arguments": {"expression": "10 / 0"}}
                ],
            },
        ).json()
        wf_id = uuid.UUID(wf["id"])
        assert client.post(f"/api/orchestration/{wf_id}/approve", headers=headers).status_code == 200
        failed_res = client.post(f"/api/orchestration/{wf_id}/resume", headers=headers)
        assert failed_res.status_code == 200
        assert failed_res.json()["workflow_status"] == "FAILED"

        # Inject a concurrency race: inside orchestrator.retry_execution, attempt a second concurrent retry_workflow!
        orig_retry_exec = orchestration_service.MultiAgentOrchestrator.retry_execution
        race_results: list[int] = []

        def _racy_retry_exec(self, thread_id: str, **kwargs):
            if thread_id == str(wf_id) and not race_results:
                with get_session_factory()() as db2:
                    wf_row = db2.get(WorkflowRun, wf_id)
                    assert wf_row is not None
                    # First caller ALREADY flipped status to RUNNING + claim_id durably in DB!
                    assert wf_row.workflow_status == WorkflowStatus.RUNNING
                    assert wf_row.claim_id is not None
                    try:
                        orchestration_service.resume_workflow(
                            db2, wf_id, owner_id=wf_row.owner_id
                        )
                        race_results.append(200)
                    except ConflictError:
                        race_results.append(409)
            return orig_retry_exec(self, thread_id, **kwargs)

        monkeypatch.setattr(
            orchestration_service.MultiAgentOrchestrator, "retry_execution", _racy_retry_exec
        )

        fixed_res = client.post(
            f"/api/orchestration/{wf_id}/resume",
            headers=headers,
            json={
                "task_overrides": [
                    {"tool_name": "python_calculate", "tool_arguments": {"expression": "6 * 7"}}
                ]
            },
        )
        assert fixed_res.status_code == 200
        assert fixed_res.json()["workflow_status"] == "COMPLETED"
        assert fixed_res.json()["retry_count"] == 1
        assert race_results == [409]

        with get_session_factory()() as db:
            row = db.get(WorkflowRun, wf_id)
            assert row is not None and row.claim_id is None
            wf_events = list(
                db.scalars(
                    select(ReliabilityMetricEvent).where(
                        ReliabilityMetricEvent.entity_id == wf_id
                    )
                ).all()
            )
            assert any(ev.operation == "retry_workflow" and ev.status == "COMPLETED" for ev in wf_events)


def test_workflow_retry_cas_zero_rowcount_records_conflict_metric(
    phase11_engine_db: Path,
) -> None:
    """If WorkflowRun is no longer FAILED or holds an active claim when CAS executes, retry raises ConflictError and logs WORKFLOW_RETRY_CONFLICT."""
    with TestClient(app) as client:
        headers = _register_and_login(
            client, email="wf_cas_conflict@agentflow.dev", full_name="WF Conflict"
        )
        wf = client.post(
            "/api/orchestration/start",
            headers=headers,
            json={
                "goal": "Build a reliable metrics report API service.",
                "max_tasks": 2,
                "max_retries": 2,
                "task_overrides": [
                    {"tool_name": "python_calculate", "tool_arguments": {"expression": "1 / 0"}}
                ],
            },
        ).json()
        wf_id = uuid.UUID(wf["id"])
        client.post(f"/api/orchestration/{wf_id}/approve", headers=headers)
        client.post(f"/api/orchestration/{wf_id}/resume", headers=headers)

        with get_session_factory()() as db:
            row = db.get(WorkflowRun, wf_id)
            assert row is not None and row.workflow_status == WorkflowStatus.FAILED
            owner_id = row.owner_id
            # Simulate another worker holding an active unexpired claim while row reads FAILED
            row.claim_id = "other-worker-claim"
            row.claim_expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
            db.commit()

            with pytest.raises(ConflictError):
                orchestration_service.resume_workflow(db, wf_id, owner_id=owner_id)

            conflict_evs = list(
                db.scalars(
                    select(ReliabilityMetricEvent).where(
                        ReliabilityMetricEvent.entity_id == wf_id,
                        ReliabilityMetricEvent.error_code == "WORKFLOW_RETRY_CONFLICT",
                    )
                ).all()
            )
            assert len(conflict_evs) >= 1


def test_reliability_telemetry_and_alerts_scrub_all_secrets(
    phase11_engine_db: Path,
) -> None:
    """Reliability events and alerts never persist raw secrets, DSNs, Bearer tokens, or ciphertext."""
    owner = _seed_owner("sec_tel@agentflow.dev")
    secret_tok = "sk-live-supersecret-987654321"
    secret_dsn = "postgresql+psycopg://postgres:SecretPass@localhost:5432/agentflow"
    secret_cipher = "AES256GCM:v1:abc123cipherenvelope=="

    with get_session_factory()() as db:
        ev = record_reliability_event(
            db,
            owner_id=owner.id,
            component=ReliabilityComponent.LLM,
            operation="llm_call:openai",
            status="FAILED",
            error_code="LLM_ERROR",
            failure_category=FailureCategory.TRANSIENT,
            metadata={
                "api_key": secret_tok,
                "encrypted_arguments": secret_cipher,
                "note": f"Bearer {secret_tok} {secret_dsn}",
            },
            commit=True,
        )
        alert = record_reliability_alert(
            db,
            owner_id=owner.id,
            alert_type="PROVIDER_ERROR",
            severity="CRITICAL",
            component=ReliabilityComponent.LLM,
            title=f"Failure for {secret_tok}",
            message=f"Connection failed: {secret_dsn} cipher={secret_cipher}",
            commit=True,
        )
        assert ev is not None and alert is not None
        serialized_ev = str(ev.metadata_json)
        assert secret_tok not in serialized_ev
        assert "SecretPass" not in serialized_ev
        assert secret_cipher not in serialized_ev
        assert secret_tok not in alert.title
        assert "SecretPass" not in alert.message
        assert secret_cipher not in alert.message
