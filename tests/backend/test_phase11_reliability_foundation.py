"""Phase 11 Step 2 tests: Reliability models, migration 0012, correlation ID, secret-safe logging, cleanup."""

import ast
from datetime import datetime, timedelta, timezone
from io import StringIO
import logging
from pathlib import Path
import sqlite3
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.observability import (  # noqa: E402
    CORRELATION_HEADER,
    SecretRedactingFilter,
    StructuredJsonFormatter,
    correlation_scope,
    get_correlation_id,
    install_secret_redacting_filter,
    normalize_correlation_id,
)
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app, create_app  # noqa: E402
from app.models.enums import (  # noqa: E402
    CircuitBreakerStatus,
    ExecutionStatus,
    ExternalToolExecutionStatus,
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
)
from app.models.execution import ExecutionSession  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.reliability import (  # noqa: E402
    CircuitBreakerState,
    ReliabilityAlert,
    ReliabilityMetricEvent,
)
from app.models.task import Task  # noqa: E402
from app.models.tools import ExternalToolExecution  # noqa: E402
from app.models.user import User  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _make_cfg(db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture
def phase11_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Isolated SQLite database upgraded through Phase 11 migration 0012."""
    db_file = tmp_path / "phase11_step2.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase11-step2-jwt-secret-key-32bytes!")
    get_settings.cache_clear()
    reset_db_state()

    cfg = _make_cfg(db_url)
    command.upgrade(cfg, "head")
    yield cfg
    reset_db_state()


def test_migration_0012_upgrade_downgrade_and_postgres_sql_generation(
    phase11_db: Config,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify 0012 tables, columns, indexes, downgrade reversibility, and PostgreSQL offline DDL."""
    with get_session_factory()() as db:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        assert {
            "reliability_metric_events",
            "circuit_breaker_states",
            "reliability_alerts",
        }.issubset(tables)

        exec_cols = {c["name"] for c in inspector.get_columns("execution_sessions")}
        assert {"error_code", "duration_ms", "claim_id", "claim_expires_at"}.issubset(exec_cols)

        exec_idx = {i["name"] for i in inspector.get_indexes("execution_sessions")}
        assert {
            "ix_execution_sessions_claim_expires_at",
            "ix_execution_sessions_active_plan_unique",
            "ix_execution_sessions_active_task_unique",
        }.issubset(exec_idx)

        tool_idx = {i["name"] for i in inspector.get_indexes("external_tool_executions")}
        assert "uq_external_tool_executions_owner_tool_idempotency" in tool_idx

        metric_idx = {i["name"] for i in inspector.get_indexes("reliability_metric_events")}
        assert {
            "ix_reliability_metric_events_owner_component_created",
            "ix_reliability_metric_events_owner_status_created",
            "ix_reliability_metric_events_error_created",
        }.issubset(metric_idx)

    # Downgrade cleanly back to 0011 without losing pre-existing data/tables
    reset_db_state()
    command.downgrade(phase11_db, "0011_phase10_hitl_governance")
    reset_db_state()

    with get_session_factory()() as db:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        assert "reliability_metric_events" not in tables
        assert "circuit_breaker_states" not in tables
        assert "reliability_alerts" not in tables
        assert "approval_requests" in tables
        exec_cols = {c["name"] for c in inspector.get_columns("execution_sessions")}
        assert "claim_expires_at" not in exec_cols

    # Re-upgrade back to 0012
    reset_db_state()
    command.upgrade(phase11_db, "head")

    # Verify PostgreSQL offline SQL renders cleanly without errors
    pg_cfg = _make_cfg("postgresql+psycopg://postgres:dummy@localhost:5432/agentflow")
    capsys.readouterr()
    command.upgrade(pg_cfg, "0011_phase10_hitl_governance:0012_phase11_reliability", sql=True)
    sql_out = capsys.readouterr().out
    assert "CREATE TABLE reliability_metric_events" in sql_out
    assert "CREATE TABLE circuit_breaker_states" in sql_out
    assert "CREATE TABLE reliability_alerts" in sql_out
    assert "uq_external_tool_executions_owner_tool_idempotency" in sql_out


def test_migration_0012_fails_safely_without_modifying_existing_duplicates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-flight duplicate detection must raise clearly and leave conflicting rows intact."""
    db_file = tmp_path / "phase11_dup_conflict.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase11-step2-jwt-secret-key-32bytes!")
    get_settings.cache_clear()
    reset_db_state()

    cfg = _make_cfg(db_url)
    command.upgrade(cfg, "0011_phase10_hitl_governance")

    uid = str(uuid.uuid4()).replace("-", "")
    con = sqlite3.connect(db_file)
    try:
        con.execute(
            "INSERT INTO users (id, email, full_name, is_active, created_at, updated_at) "
            "VALUES (?, 'dup@example.com', 'Dup User', 1, '2026-12-09', '2026-12-09')",
            (uid,),
        )
        for idx in range(2):
            eid = str(uuid.uuid4()).replace("-", "")
            con.execute(
                "INSERT INTO external_tool_executions "
                "(id, owner_id, tool_id, tool_name, category, permission_level, requires_approval, "
                "status, idempotency_key, requested_by_agent, granted_permissions_json, arguments_json, "
                "output_json, is_live_data, attempts_made, max_attempts, duration_ms, cancel_requested, "
                "created_at, updated_at) VALUES (?, ?, 'web_search', 'Web Search', 'web_search', "
                "'READ', 0, 'SUCCEEDED', 'same-key-001', 'user', '[]', '{}', '{}', 0, 1, 3, 10.0, 0, "
                "'2026-12-09', '2026-12-09')",
                (eid, uid),
            )
        con.commit()
    finally:
        con.close()

    reset_db_state()
    with pytest.raises(RuntimeError, match="uq_external_tool_executions_owner_tool_idempotency"):
        command.upgrade(cfg, "head")

    # Verify conflicting rows were neither deleted nor silently altered
    con = sqlite3.connect(db_file)
    try:
        count = con.execute(
            "SELECT COUNT(*) FROM external_tool_executions WHERE idempotency_key = 'same-key-001'"
        ).fetchone()[0]
        assert count == 2
    finally:
        con.close()


def test_reliability_models_sanitization_constraints_and_cascades(phase11_db: Config) -> None:
    """Verify ORM models, owner/system scoping, sanitization, partial unique indexes, and cascade."""
    with get_session_factory()() as db:
        owner = User(email="rel-owner@example.com", full_name="Reliability Owner")
        db.add(owner)
        db.flush()

        project = Project(owner_id=owner.id, name="Rel Project")
        db.add(project)
        db.flush()

        task = Task(project_id=project.id, created_by_id=owner.id, title="T1")
        db.add(task)
        db.flush()

        # 1. ReliabilityMetricEvent (owner-scoped + system nullable owner + secret redaction)
        metric = ReliabilityMetricEvent(
            owner_id=owner.id,
            correlation_id="req-trace-123",
            component=ReliabilityComponent.TOOL,
            operation="execute_web_search",
            entity_id=uuid.uuid4(),
            status="FAILED",
            error_code="TIMEOUT: postgresql://postgres:SuperSecret99@localhost:5432/agentflow",
            failure_category=FailureCategory.TIMEOUT,
            retry_attempt=2,
            duration_ms=425.5,
            metadata_json={
                "api_key": "sk-verysecret123456789",
                "encrypted_arguments": "AES256GCM:v1:payload==",
                "note": "Authorization: Bearer secret-bearer-val-111",
                "tool_id": "web_search",
            },
        )
        system_metric = ReliabilityMetricEvent(
            owner_id=None,
            component=ReliabilityComponent.SYSTEM,
            operation="readiness_probe",
            status="OK",
            duration_ms=3.2,
        )
        cb = CircuitBreakerState(
            service_key="tool:web_search",
            state=CircuitBreakerStatus.OPEN,
            failure_count=5,
            last_error_code="UPSTREAM_TRANSIENT",
            opened_at=datetime.now(timezone.utc),
            next_retry_at=datetime.now(timezone.utc) + timedelta(seconds=60),
        )
        alert = ReliabilityAlert(
            owner_id=owner.id,
            alert_type="CIRCUIT_OPEN",
            severity=ReliabilityAlertSeverity.CRITICAL,
            component=ReliabilityComponent.TOOL,
            title="Circuit open token=secret-title-999",
            message="Upstream failure with https://x.example/?api_key=leakval and AES256GCM:v1:abc==",
        )
        db.add_all([metric, system_metric, cb, alert])
        db.commit()

        db.refresh(metric)
        db.refresh(alert)
        assert metric.error_code is not None and "SuperSecret99" not in metric.error_code
        assert metric.metadata_json["api_key"] == "[REDACTED]"
        assert metric.metadata_json["encrypted_arguments"] == "[REDACTED]"
        assert "secret-bearer-val-111" not in str(metric.metadata_json["note"])
        assert metric.metadata_json["tool_id"] == "web_search"
        assert "secret-title-999" not in alert.title
        assert "leakval" not in alert.message
        assert "AES256GCM:v1:" not in alert.message

        # 2. Partial unique index blocks duplicate active ExecutionSession on same task
        exec1 = ExecutionSession(
            owner_id=owner.id,
            project_id=project.id,
            task_id=task.id,
            status=ExecutionStatus.RUNNING,
            claim_id="claim-1",
        )
        db.add(exec1)
        db.commit()

        exec_dup = ExecutionSession(
            owner_id=owner.id,
            project_id=project.id,
            task_id=task.id,
            status=ExecutionStatus.QUEUED,
        )
        db.add(exec_dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Multiple terminal executions for same task are permitted
        exec1.status = ExecutionStatus.FAILED
        exec_retry_new = ExecutionSession(
            owner_id=owner.id,
            project_id=project.id,
            task_id=task.id,
            status=ExecutionStatus.SUCCEEDED,
        )
        db.add(exec_retry_new)
        db.commit()

        # 3. Partial unique index blocks duplicate (owner_id, tool_id, idempotency_key)
        t1 = ExternalToolExecution(
            owner_id=owner.id,
            tool_id="web_search",
            tool_name="Live Web Search",
            category="web_search",
            permission_level="READ",
            idempotency_key="idem-unique-1",
        )
        db.add(t1)
        db.commit()

        t_dup = ExternalToolExecution(
            owner_id=owner.id,
            tool_id="web_search",
            tool_name="Live Web Search",
            category="web_search",
            permission_level="READ",
            idempotency_key="idem-unique-1",
        )
        db.add(t_dup)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Null idempotency_key allows multiple rows cleanly
        t_null_1 = ExternalToolExecution(
            owner_id=owner.id,
            tool_id="web_search",
            tool_name="Live Web Search",
            category="web_search",
            permission_level="READ",
            idempotency_key=None,
        )
        t_null_2 = ExternalToolExecution(
            owner_id=owner.id,
            tool_id="web_search",
            tool_name="Live Web Search",
            category="web_search",
            permission_level="READ",
            idempotency_key=None,
        )
        db.add_all([t_null_1, t_null_2])
        db.commit()

        # Deleting owner cascades user-owned telemetry/alerts while keeping system metric
        db.delete(owner)
        db.commit()
        assert db.scalar(select(ReliabilityMetricEvent).where(ReliabilityMetricEvent.id == system_metric.id)) is not None
        assert db.scalar(select(ReliabilityMetricEvent).where(ReliabilityMetricEvent.id == metric.id)) is None
        assert db.scalar(select(ReliabilityAlert).where(ReliabilityAlert.id == alert.id)) is None


def test_correlation_id_propagation_validation_and_cleanup(phase11_db: Config) -> None:
    """Validate X-Request-ID generation, validation, ContextVar propagation, and cleanup."""
    assert get_correlation_id() is None

    # Valid client ID is preserved
    valid_id = "req-phase11_01:abc.def"
    assert normalize_correlation_id(valid_id) == valid_id

    # Oversized, malformed, or injection payloads are rejected & replaced safely
    for bad in ("", "   ", "a" * 65, "bad\r\nX-Inject: 1", "<script>alert(1)</script>", "id with spaces"):
        generated = normalize_correlation_id(bad)
        assert generated != bad
        assert len(generated) == 32

    seen_inside: list[str | None] = []
    test_app = create_app()

    @test_app.get("/_test/corr-ok")
    def _corr_ok() -> dict[str, str | None]:
        seen_inside.append(get_correlation_id())
        return {"correlation_id": get_correlation_id()}

    @test_app.get("/_test/corr-err")
    def _corr_err() -> None:
        seen_inside.append(get_correlation_id())
        raise RuntimeError("Simulated internal boom")

    assert isinstance(test_app, FastAPI)
    with TestClient(test_app, raise_server_exceptions=False) as client:
        # 1. Generated when absent
        r1 = client.get("/_test/corr-ok")
        assert r1.status_code == 200
        hdr1 = r1.headers.get(CORRELATION_HEADER)
        assert hdr1 and len(hdr1) == 32
        assert r1.json()["correlation_id"] == hdr1
        assert get_correlation_id() is None

        # 2. Propagated when valid
        r2 = client.get("/_test/corr-ok", headers={CORRELATION_HEADER: "trace-abc-999"})
        assert r2.status_code == 200
        assert r2.headers.get(CORRELATION_HEADER) == "trace-abc-999"
        assert r2.json()["correlation_id"] == "trace-abc-999"
        assert get_correlation_id() is None

        # 3. Replaced when malformed / oversized
        r3 = client.get("/_test/corr-ok", headers={CORRELATION_HEADER: "x" * 100})
        assert r3.status_code == 200
        assert r3.headers.get(CORRELATION_HEADER) != "x" * 100
        assert len(r3.headers[CORRELATION_HEADER]) == 32
        assert get_correlation_id() is None

        # 4. Cleaned up and includes X-Request-ID even when endpoint raises an unhandled exception
        r4 = client.get("/_test/corr-err", headers={CORRELATION_HEADER: "trace-err-1"})
        assert r4.status_code == 500
        assert r4.headers.get(CORRELATION_HEADER) == "trace-err-1"
        assert "Simulated internal boom" not in r4.text
        assert seen_inside[-1] == "trace-err-1"
        assert get_correlation_id() is None

        # 5. Uncaught 500 without incoming header still generates valid X-Request-ID
        r5 = client.get("/_test/corr-err")
        assert r5.status_code == 500
        hdr5 = r5.headers.get(CORRELATION_HEADER)
        assert hdr5 and len(hdr5) == 32
        assert "Simulated internal boom" not in r5.text
        assert get_correlation_id() is None

    # Exception propagation must still raise when raise_server_exceptions=True, with ContextVar cleanup
    with TestClient(test_app, raise_server_exceptions=True) as strict_client:
        with pytest.raises(RuntimeError, match="Simulated internal boom"):
            strict_client.get("/_test/corr-err", headers={CORRELATION_HEADER: "trace-strict-1"})
        assert get_correlation_id() is None

    # Primary app /api/health carries X-Request-ID and cleans up cleanly
    with TestClient(app) as main_client:
        health_res = main_client.get("/api/health", headers={CORRELATION_HEADER: "health-cid-1"})
        assert health_res.status_code == 200
        assert health_res.headers.get(CORRELATION_HEADER) == "health-cid-1"
        assert get_correlation_id() is None


def test_secret_redacting_log_filter_and_structured_formatter() -> None:
    """Sensitive credentials, DSNs, Bearer tokens, and AES256GCM ciphertext must never reach logs."""
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(StructuredJsonFormatter())

    test_logger = logging.getLogger("tests.phase11.secret_logging")
    test_logger.handlers.clear()
    test_logger.propagate = False
    test_logger.setLevel(logging.INFO)
    test_logger.addHandler(handler)

    # Idempotent filter installation must never add duplicates
    install_secret_redacting_filter(test_logger)
    install_secret_redacting_filter(test_logger)
    assert len(test_logger.filters) == 1
    assert len(handler.filters) == 1
    assert isinstance(test_logger.filters[0], SecretRedactingFilter)

    with correlation_scope("log-cid-42"):
        test_logger.error(
            "Failure calling provider with Authorization: Bearer super-secret-jwt-999 and db %s",
            "postgresql+psycopg://postgres:Pass@7077@localhost:5432/agentflow",
            extra={
                "api_key": "sk-proj-abc1234567890",
                "payload": {
                    "encrypted_arguments": "AES256GCM:v1:cipherpayload==",
                    "safe_tool": "web_search",
                },
            },
        )

    output = stream.getvalue()
    assert "log-cid-42" in output
    assert "super-secret-jwt-999" not in output
    assert "Pass@7077" not in output
    assert "sk-proj-abc1234567890" not in output
    assert "AES256GCM:v1:cipherpayload==" not in output
    assert "web_search" in output
    assert "[REDACTED]" in output


def test_standard_formatter_redacts_split_format_args_mappings_and_tracebacks() -> None:
    """Standard non-JSON handlers must redact split %s secrets, mapping args, and tracebacks."""
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s [%(correlation_id)s] %(message)s"))

    std_logger = logging.getLogger("tests.phase11.standard_handler")
    std_logger.handlers.clear()
    std_logger.propagate = False
    std_logger.setLevel(logging.INFO)
    std_logger.addHandler(handler)
    install_secret_redacting_filter(std_logger)

    with correlation_scope("std-cid-77"):
        std_logger.info("Bearer %s", "split-bearer-secret-111")
        std_logger.warning("password=%s and token=%s", "SplitPass99!", "SplitTok88!")
        std_logger.info(
            "auth password=%(password)s user=%(user)s",
            {"password": "dict-pw-secret-777", "user": "alice"},
        )
        # Safe formatting checks: literal % and {} without crashing or corrupting diagnostics
        std_logger.info("Progress 100%% complete for %s", "task-alpha")
        std_logger.info("Structured literal {} diagnostic ok")
        try:
            raise RuntimeError("Upstream boom with api_key=tb-secret-555")
        except RuntimeError:
            std_logger.exception("Step %s failed", "step-zero")

    output = stream.getvalue()
    assert "[std-cid-77]" in output
    assert "split-bearer-secret-111" not in output
    assert "SplitPass99!" not in output
    assert "SplitTok88!" not in output
    assert "dict-pw-secret-777" not in output
    assert "tb-secret-555" not in output
    assert "INFO [std-cid-77] [REDACTED]" in output
    assert "WARNING [std-cid-77] password=[REDACTED] and token=[REDACTED]" in output
    assert "auth password=[REDACTED] user=alice" in output
    assert "Progress 100% complete for task-alpha" in output
    assert "Structured literal {} diagnostic ok" in output
    assert "RuntimeError" in output
    assert "Step step-zero failed" in output


def test_dynamically_attached_handlers_after_create_app_redact_secrets() -> None:
    """Handlers attached dynamically after create_app() must automatically enforce secret redaction."""
    _ = create_app()

    dyn_stream = StringIO()
    dyn_handler = logging.StreamHandler(dyn_stream)
    dyn_handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))

    dyn_logger = logging.getLogger("app.dynamic.late_attached")
    dyn_logger.handlers.clear()
    dyn_logger.propagate = True
    dyn_logger.setLevel(logging.INFO)
    dyn_logger.addHandler(dyn_handler)

    # Filter should already be attached automatically without duplicates
    assert len(dyn_handler.filters) == 1
    install_secret_redacting_filter(dyn_logger)
    assert len(dyn_handler.filters) == 1

    dyn_logger.warning("Bearer %s password=%s", "dyn-bearer-secret", "dyn-pw-secret")
    out = dyn_stream.getvalue()
    assert "dyn-bearer-secret" not in out
    assert "dyn-pw-secret" not in out
    assert "[REDACTED] password=[REDACTED]" in out


def test_execution_service_has_no_duplicate_deletion_helpers() -> None:
    """Confirm Task 5 cleanup removed duplicate helper definitions in execution_service.py."""
    source = (BACKEND_DIR / "app" / "services" / "execution_service.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    func_names = [node.name for node in tree.body if isinstance(node, ast.FunctionDef)]

    for name in (
        "_ensure_execution_deletable",
        "_delete_executions_in_transaction",
        "delete_execution_session",
        "clear_execution_history",
    ):
        assert func_names.count(name) == 1, f"Expected single definition of {name}, found {func_names.count(name)}"
