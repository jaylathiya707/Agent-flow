"""Authenticated Phase 11 Reliability & Monitoring API routes."""

from datetime import datetime
from enum import Enum
from typing import Annotated, Literal, TypeVar
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.db.session import get_db
from app.models.enums import (
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
)
from app.models.user import User
from app.schemas.reliability import (
    CircuitBreakerListResponse,
    CircuitBreakerResetRequest,
    CircuitBreakerResetResponse,
    FailureAnalyticsListResponse,
    ReliabilityAlertAcknowledgeResponse,
    ReliabilityAlertListResponse,
    ReliabilityMetricsResponse,
    ReliabilityOverviewResponse,
    StaleExecutionListResponse,
    StaleExecutionRecoverRequest,
    StaleExecutionRecoverResponse,
)
from app.services import reliability_service

router = APIRouter(prefix="/reliability", tags=["reliability"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]

_EnumT = TypeVar("_EnumT", bound=Enum)


def _parse_optional_enum(value: str | None, enum_cls: type[_EnumT], label: str) -> _EnumT | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().upper()
    try:
        return enum_cls(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid {label} filter '{value}'.",
        ) from exc


@router.get(
    "/overview",
    response_model=ReliabilityOverviewResponse,
    summary="Get owner-scoped operational reliability overview",
)
def get_reliability_overview(
    current_user: CurrentUser,
    db: DbSession,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
) -> ReliabilityOverviewResponse:
    """Return owner-scoped execution reliability totals, rates, alerts, and open circuit count."""
    try:
        return reliability_service.get_reliability_overview(
            db,
            owner_id=current_user.id,
            start_date=start_date,
            end_date=end_date,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get(
    "/metrics",
    response_model=ReliabilityMetricsResponse,
    summary="Get aggregated reliability throughput and latency percentiles",
)
def get_reliability_metrics(
    current_user: CurrentUser,
    db: DbSession,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    component: str | None = None,
    operation: str | None = Query(default=None, max_length=64),
    status_filter: str | None = Query(default=None, alias="status", max_length=24),
    interval: Literal["hour", "day"] = "hour",
) -> ReliabilityMetricsResponse:
    """Return bounded SQL-aggregated metrics, P50/P95/P99 latency, and bucketed series."""
    parsed_component = _parse_optional_enum(component, ReliabilityComponent, "component")
    try:
        return reliability_service.get_reliability_metrics(
            db,
            owner_id=current_user.id,
            start_date=start_date,
            end_date=end_date,
            component=parsed_component,
            operation=operation,
            status_filter=status_filter,
            interval=interval,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get(
    "/failures",
    response_model=FailureAnalyticsListResponse,
    summary="List sanitized aggregated failure analytics",
)
def list_failure_analytics(
    current_user: CurrentUser,
    db: DbSession,
    failure_category: str | None = None,
    component: str | None = None,
    operation: str | None = Query(default=None, max_length=64),
    error_code: str | None = Query(default=None, max_length=64),
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> FailureAnalyticsListResponse:
    """Return paginated sanitized failure summaries grouped by category, component, and error code."""
    parsed_cat = _parse_optional_enum(failure_category, FailureCategory, "failure_category")
    parsed_comp = _parse_optional_enum(component, ReliabilityComponent, "component")
    try:
        return reliability_service.list_failure_analytics(
            db,
            owner_id=current_user.id,
            failure_category=parsed_cat,
            component=parsed_comp,
            operation=operation,
            error_code=error_code,
            start_date=start_date,
            end_date=end_date,
            limit=limit,
            offset=offset,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get(
    "/circuit-breakers",
    response_model=CircuitBreakerListResponse,
    summary="List persisted dependency circuit-breaker states",
)
def list_circuit_breakers(
    current_user: CurrentUser,
    db: DbSession,
) -> CircuitBreakerListResponse:
    """List global dependency circuit breakers and any scoped to the authenticated owner."""
    return reliability_service.list_circuit_breakers(db, current_user=current_user)


@router.post(
    "/circuit-breakers/{service_key}/reset",
    response_model=CircuitBreakerResetResponse,
    summary="Atomically reset a dependency circuit breaker",
)
def reset_circuit_breaker(
    service_key: str,
    current_user: CurrentUser,
    db: DbSession,
    payload: CircuitBreakerResetRequest | None = None,
) -> CircuitBreakerResetResponse:
    """Reset a persisted circuit breaker if authorized; never weakens approval or security gates."""
    try:
        return reliability_service.reset_circuit_breaker(
            db,
            service_key=service_key,
            current_user=current_user,
            payload=payload,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get(
    "/stale-executions",
    response_model=StaleExecutionListResponse,
    summary="List stale RUNNING executions eligible or requiring review",
)
def list_stale_executions(
    current_user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> StaleExecutionListResponse:
    """List owner-scoped stale RUNNING executions with safe task summaries and recovery eligibility."""
    return reliability_service.list_stale_executions(
        db,
        owner_id=current_user.id,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/stale-executions/{execution_id}/recover",
    response_model=StaleExecutionRecoverResponse,
    summary="Safely recover an owned stale RUNNING execution",
)
def recover_stale_execution(
    execution_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    payload: StaleExecutionRecoverRequest | None = None,
) -> StaleExecutionRecoverResponse:
    """Safely recover or fail closed an owned stale execution without replaying unsafe/completed steps."""
    return reliability_service.recover_stale_execution(
        db,
        execution_id=execution_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.get(
    "/alerts",
    response_model=ReliabilityAlertListResponse,
    summary="List owner-scoped reliability alerts",
)
def list_reliability_alerts(
    current_user: CurrentUser,
    db: DbSession,
    severity: str | None = None,
    component: str | None = None,
    is_acknowledged: bool | None = None,
    include_system: bool = False,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ReliabilityAlertListResponse:
    """List paginated reliability alerts belonging to the authenticated owner."""
    parsed_sev = _parse_optional_enum(severity, ReliabilityAlertSeverity, "severity")
    parsed_comp = _parse_optional_enum(component, ReliabilityComponent, "component")
    is_admin = get_settings().is_reliability_admin(current_user.email)
    return reliability_service.list_alerts(
        db,
        owner_id=current_user.id,
        is_admin=is_admin,
        include_system=include_system,
        severity=parsed_sev,
        component=parsed_comp,
        is_acknowledged=is_acknowledged,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/alerts/{alert_id}/acknowledge",
    response_model=ReliabilityAlertAcknowledgeResponse,
    summary="Atomically acknowledge an owned reliability alert",
)
def acknowledge_reliability_alert(
    alert_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ReliabilityAlertAcknowledgeResponse:
    """Atomically mark an owned alert acknowledged; returns 404 for missing or cross-user IDs."""
    is_admin = get_settings().is_reliability_admin(current_user.email)
    return reliability_service.acknowledge_alert(
        db,
        alert_id=alert_id,
        owner_id=current_user.id,
        is_admin=is_admin,
    )
