"""SQLAlchemy 2.0 engine creation, session lifecycle, and FastAPI dependency."""

from collections.abc import Generator
import logging

from fastapi import HTTPException, status
from sqlalchemy import Engine, create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

logger = logging.getLogger(__name__)

_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None


class DatabaseConfigurationError(RuntimeError):
    """Raised when required database configuration is missing or invalid."""


class DatabaseConnectionError(RuntimeError):
    """Raised when the database cannot be reached or fails health verification."""


def _build_engine_kwargs(database_url: str) -> dict[str, object]:
    """Build SQLAlchemy engine options appropriate for the target dialect."""
    settings = get_settings()
    url = make_url(database_url)
    kwargs: dict[str, object] = {
        "echo": settings.db_echo,
        "pool_pre_ping": settings.db_pool_pre_ping,
    }

    if url.drivername.startswith("postgresql"):
        kwargs["pool_size"] = settings.db_pool_size
        kwargs["max_overflow"] = settings.db_max_overflow
        kwargs["connect_args"] = {"connect_timeout": settings.db_connect_timeout}

    return kwargs


def get_engine() -> Engine:
    """Return a lazily initialized SQLAlchemy Engine instance."""
    global _engine
    if _engine is None:
        settings = get_settings()
        try:
            database_url = settings.require_database_url()
            _engine = create_engine(database_url, **_build_engine_kwargs(database_url))
        except ValueError as exc:
            raise DatabaseConfigurationError(str(exc)) from exc
        except SQLAlchemyError as exc:
            logger.exception("Failed to initialize SQLAlchemy engine.")
            raise DatabaseConnectionError(
                "Unable to initialize database engine."
            ) from exc
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return a lazily initialized SQLAlchemy session factory."""
    global _session_factory
    if _session_factory is None:
        engine = get_engine()
        _session_factory = sessionmaker(
            bind=engine,
            class_=Session,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_db_state() -> None:
    """Dispose the active engine and clear cached session factory (useful in tests)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency that yields a scoped SQLAlchemy Session.

    Rolls back on database errors and always closes the session. Raises HTTP 503
    if the database is not configured or cannot be reached.
    """
    try:
        session_factory = get_session_factory()
    except (DatabaseConfigurationError, DatabaseConnectionError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    db = session_factory()
    try:
        yield db
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Database session rolled back due to SQLAlchemyError: %s", type(exc).__name__)
        raise
    finally:
        db.close()
