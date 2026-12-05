"""Database connectivity verification isolated from API route handlers."""

from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from time import perf_counter

from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError

from app.db.session import (
    DatabaseConfigurationError,
    DatabaseConnectionError,
    get_session_factory,
)

logger = logging.getLogger(__name__)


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
