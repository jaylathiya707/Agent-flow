"""Health-check endpoints for service and database availability monitoring."""

from datetime import datetime, timezone

from fastapi import APIRouter, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from app.core.config import get_settings
from app.db.health import check_database_health, check_readiness
from app.schemas.health import DatabaseHealthResponse, HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse, summary="Service health check")
def health_check() -> HealthResponse:
    """Return the current health status and metadata of the backend API."""
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service=settings.app_name,
        version=settings.app_version,
        environment=settings.environment,
        timestamp=datetime.now(timezone.utc),
    )


@router.get(
    "/health/db",
    response_model=DatabaseHealthResponse,
    summary="PostgreSQL database health check",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": DatabaseHealthResponse,
            "description": "Database is unconfigured or unreachable.",
        }
    },
)
def database_health_check() -> DatabaseHealthResponse | JSONResponse:
    """Verify PostgreSQL connectivity via the isolated database health service."""
    result = check_database_health()
    payload = DatabaseHealthResponse(
        status="ok" if result.connected else "error",
        database="postgresql",
        connected=result.connected,
        latency_ms=result.latency_ms,
        detail=result.detail,
        timestamp=result.timestamp,
    )
    if not result.connected:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=jsonable_encoder(payload),
        )
    return payload


@router.get(
    "/health/readiness",
    response_model=ReadinessResponse,
    summary="Deep application and reliability readiness check",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "Application is not ready (database, migration parity, or reliability schema unavailable).",
        }
    },
)
def readiness_check() -> ReadinessResponse | JSONResponse:
    """Verify DB connectivity, Alembic parity, required reliability tables, pool health, and stalled runs."""
    result = check_readiness()
    if not result.ready:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=jsonable_encoder(result),
        )
    return result
