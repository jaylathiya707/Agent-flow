"""Database connectivity and readiness verification isolated from API route handlers."""

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from pathlib import Path
from time import perf_counter
from typing import Any

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import func, inspect, or_, select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.db.session import (
    DatabaseConfigurationError,
    DatabaseConnectionError,
    get_session_factory,
)
from app.models.enums import CircuitBreakerStatus, ExecutionStatus
from app.models.execution import ExecutionSession
from app.models.reliability import CircuitBreakerState
from app.schemas.health import ReadinessCheckItem, ReadinessResponse

logger = logging.getLogger(__name__)
BACKEND_ROOT = Path(__file__).resolve().parents[2]
_REQUIRED_RELIABILITY_TABLES: frozenset[str] = frozenset(
    {"reliability_metric_events", "circuit_breaker_states", "reliability_alerts"}
)
_REQUIRED_EXECUTION_LEASE_COLUMNS: frozenset[str] = frozenset(
    {"claim_id", "claim_expires_at", "duration_ms", "error_code"}
)


@dataclass(frozen=True)
class DatabaseHealthResult:
    """Structured result of a PostgreSQL connectivity check."""

    status: str
    database: str
    connected: bool
    latency_ms: float | None
    detail: str
    timestamp: datetime


def check_database_health() -> DatabaseHealthResult:
    """Execute a lightweight `SELECT 1` probe against the configured database."""
    started_at = perf_counter()
    checked_at = datetime.now(timezone.utc)

    try:
        session_factory = get_session_factory()
        with session_factory() as session:
            session.execute(text("SELECT 1"))
    except DatabaseConfigurationError as exc:
        return DatabaseHealthResult(
            status="error",
            database="postgresql",
            connected=False,
            latency_ms=None,
            detail=str(exc),
            timestamp=checked_at,
        )
    except (DatabaseConnectionError, OperationalError) as exc:
        logger.warning("Database health check failed: %s", type(exc).__name__)
        return DatabaseHealthResult(
            status="error",
            database="postgresql",
            connected=False,
            latency_ms=None,
            detail="Database connection failed. Verify PostgreSQL is running and credentials are valid.",
            timestamp=checked_at,
        )
    except SQLAlchemyError as exc:
        logger.warning("Database health check SQLAlchemy error: %s", type(exc).__name__)
        return DatabaseHealthResult(
            status="error",
            database="postgresql",
            connected=False,
            latency_ms=None,
            detail="Database query error during health check.",
            timestamp=checked_at,
        )

    elapsed_ms = round((perf_counter() - started_at) * 1000.0, 2)
    return DatabaseHealthResult(
        status="ok",
        database="postgresql",
        connected=True,
        latency_ms=elapsed_ms,
        detail="PostgreSQL connection verified.",
        timestamp=checked_at,
    )


def _expected_alembic_heads() -> list[str]:
    cfg = Config(str(BACKEND_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    return list(ScriptDirectory.from_config(cfg).get_heads())


def check_readiness() -> ReadinessResponse:
    """Verify database connectivity, migration parity, reliability tables, pool status, and stalled count."""
    checked_at = datetime.now(timezone.utc)
    checks: list[ReadinessCheckItem] = []

    db_probe = check_database_health()
    if not db_probe.connected:
        checks.append(
            ReadinessCheckItem(
                name="database",
                status="error",
                detail=db_probe.detail,
                latency_ms=db_probe.latency_ms,
            )
        )
        for skipped_name in ("migrations", "reliability_tables", "connection_pool", "reliability_services", "stalled_executions"):
            checks.append(
                ReadinessCheckItem(
                    name=skipped_name,
                    status="error",
                    detail="Skipped because primary database check failed.",
                )
            )
        return ReadinessResponse(
            status="not_ready",
            ready=False,
            timestamp=checked_at,
            checks=checks,
        )

    checks.append(
        ReadinessCheckItem(
            name="database",
            status="ok",
            detail="Database connection verified.",
            latency_ms=db_probe.latency_ms,
        )
    )

    session_factory = get_session_factory()
    overall_ready = True
    tables_ok = False

    with session_factory() as session:
        conn = session.connection()
        inspector = inspect(conn)
        table_names = set(inspector.get_table_names())

        # 1. Alembic migration parity
        try:
            expected_heads = _expected_alembic_heads()
            if "alembic_version" not in table_names:
                overall_ready = False
                checks.append(
                    ReadinessCheckItem(
                        name="migrations",
                        status="error",
                        detail="Alembic version table is missing.",
                        metadata={"expected_heads": expected_heads},
                    )
                )
            else:
                current_versions = [
                    str(row[0])
                    for row in session.execute(text("SELECT version_num FROM alembic_version")).all()
                ]
                matches = bool(current_versions) and set(current_versions) == set(expected_heads)
                if not matches:
                    overall_ready = False
                checks.append(
                    ReadinessCheckItem(
                        name="migrations",
                        status="ok" if matches else "error",
                        detail=(
                            "Database schema matches Alembic head."
                            if matches
                            else "Database migration revision does not match Alembic head."
                        ),
                        metadata={
                            "current_revisions": current_versions,
                            "expected_heads": expected_heads,
                        },
                    )
                )
        except Exception as exc:
            overall_ready = False
            logger.warning("Readiness migration inspection failed: %s", type(exc).__name__)
            checks.append(
                ReadinessCheckItem(
                    name="migrations",
                    status="error",
                    detail="Unable to verify Alembic migration state.",
                )
            )

        # 2. Required reliability tables and lease columns
        try:
            missing_tables = sorted(_REQUIRED_RELIABILITY_TABLES - table_names)
            exec_cols: set[str] = set()
            if "execution_sessions" in table_names:
                exec_cols = {c["name"] for c in inspector.get_columns("execution_sessions")}
            missing_cols = sorted(_REQUIRED_EXECUTION_LEASE_COLUMNS - exec_cols)
            tables_ok = not missing_tables and not missing_cols
            if not tables_ok:
                overall_ready = False
            checks.append(
                ReadinessCheckItem(
                    name="reliability_tables",
                    status="ok" if tables_ok else "error",
                    detail=(
                        "All required reliability tables and execution lease columns exist."
                        if tables_ok
                        else "Required Phase 11 reliability schema objects are missing."
                    ),
                    metadata={
                        "missing_tables": missing_tables,
                        "missing_execution_columns": missing_cols,
                    },
                )
            )
        except SQLAlchemyError as exc:
            overall_ready = False
            logger.warning("Readiness table check failed: %s", type(exc).__name__)
            checks.append(
                ReadinessCheckItem(
                    name="reliability_tables",
                    status="error",
                    detail="Unable to inspect required reliability tables.",
                )
            )

        # 3. Connection pool diagnostics (without exposing URL or credentials)
        try:
            pool: Any = conn.engine.pool
            pool_meta: dict[str, Any] = {"pool_type": type(pool).__name__}
            for attr, key in (
                ("size", "pool_size"),
                ("checkedin", "checked_in"),
                ("checkedout", "checked_out"),
                ("overflow", "overflow"),
            ):
                fn = getattr(pool, attr, None)
                if callable(fn):
                    pool_meta[key] = int(fn())
            checks.append(
                ReadinessCheckItem(
                    name="connection_pool",
                    status="ok",
                    detail="Database connection pool active.",
                    metadata=pool_meta,
                )
            )
        except Exception:
            checks.append(
                ReadinessCheckItem(
                    name="connection_pool",
                    status="warn",
                    detail="Connection pool metrics unavailable for active backend.",
                )
            )

        # 4. Reliability service initialization & open circuit count
        if tables_ok:
            try:
                open_circuits = int(
                    session.scalar(
                        select(func.count(CircuitBreakerState.service_key)).where(
                            CircuitBreakerState.state == CircuitBreakerStatus.OPEN
                        )
                    )
                    or 0
                )
                checks.append(
                    ReadinessCheckItem(
                        name="reliability_services",
                        status="ok",
                        detail="Reliability telemetry and circuit-breaker storage operational.",
                        metadata={"open_circuit_breakers": open_circuits},
                    )
                )
            except SQLAlchemyError as exc:
                overall_ready = False
                logger.warning("Readiness circuit breaker check failed: %s", type(exc).__name__)
                checks.append(
                    ReadinessCheckItem(
                        name="reliability_services",
                        status="error",
                        detail="Reliability storage query failed.",
                    )
                )
        else:
            overall_ready = False
            checks.append(
                ReadinessCheckItem(
                    name="reliability_services",
                    status="error",
                    detail="Reliability services unready because required schema is missing.",
                )
            )

        # 5. Stalled execution count
        try:
            now_utc = datetime.now(timezone.utc)
            stalled_count = int(
                session.scalar(
                    select(func.count(ExecutionSession.id)).where(
                        ExecutionSession.status == ExecutionStatus.RUNNING,
                        or_(
                            ExecutionSession.claim_expires_at.is_(None),
                            ExecutionSession.claim_expires_at <= now_utc,
                        ),
                    )
                )
                or 0
            )
            checks.append(
                ReadinessCheckItem(
                    name="stalled_executions",
                    status="warn" if stalled_count > 0 else "ok",
                    detail=(
                        f"{stalled_count} stalled execution(s) detected."
                        if stalled_count > 0
                        else "No stalled executions detected."
                    ),
                    metadata={"stalled_execution_count": stalled_count},
                )
            )
        except SQLAlchemyError as exc:
            logger.warning("Readiness stalled execution count failed: %s", type(exc).__name__)
            checks.append(
                ReadinessCheckItem(
                    name="stalled_executions",
                    status="warn",
                    detail="Unable to query stalled execution count.",
                )
            )

    return ReadinessResponse(
        status="ready" if overall_ready else "not_ready",
        ready=overall_ready,
        timestamp=checked_at,
        checks=checks,
    )
