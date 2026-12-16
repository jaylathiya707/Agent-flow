"""Centralized sanitized telemetry event and alert recording for Phase 11."""

from collections.abc import Callable, Mapping
import logging
from typing import Any
import uuid

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.observability import get_correlation_id
from app.models.enums import (
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
)
from app.models.reliability import (
    ReliabilityAlert,
    ReliabilityMetricEvent,
    sanitize_reliability_metadata,
    sanitize_reliability_text,
)
from app.services.approval_policy_service import _is_missing_schema_error

logger = logging.getLogger(__name__)


def classify_failure_category(
    error_code: str | None = None,
    exc: BaseException | None = None,
) -> FailureCategory:
    """Map an error code or exception deterministically into FailureCategory."""
    code = (error_code or "").strip().upper()
    if code in {"NONE", ""}:
        if exc is None:
            return FailureCategory.NONE
    if "CIRCUIT_OPEN" in code or (exc is not None and type(exc).__name__ in {"CircuitBreakerOpenError", "LLMCircuitOpenError"}):
        return FailureCategory.CIRCUIT_OPEN
    if "TIMEOUT" in code or (exc is not None and "Timeout" in type(exc).__name__):
        return FailureCategory.TIMEOUT
    if "RATE_LIMIT" in code or "429" in code or (exc is not None and "RateLimit" in type(exc).__name__):
        return FailureCategory.RATE_LIMIT
    if "TRANSIENT" in code or "NETWORK" in code or "HTTP_5" in code:
        return FailureCategory.TRANSIENT
    if "SECURITY" in code or "INTEGRITY" in code or "AUTH" in code:
        return FailureCategory.SECURITY
    if "APPROVAL" in code or "REPLAY" in code or "REVIEW" in code:
        return FailureCategory.APPROVAL
    if "CANCELLED" in code:
        return FailureCategory.CANCELLED
    if "CONFIG" in code or "KEY" in code or "NOT_CONFIGURED" in code:
        return FailureCategory.CONFIGURATION
    if "VALIDATION" in code or "MALFORMED" in code:
        return FailureCategory.VALIDATION
    if "DB" in code or "DATABASE" in code or isinstance(exc, SQLAlchemyError):
        return FailureCategory.DATABASE
    return FailureCategory.INTERNAL


def record_reliability_event(
    db: Session,
    *,
    owner_id: uuid.UUID | None = None,
    component: ReliabilityComponent,
    operation: str,
    status: str,
    entity_id: uuid.UUID | None = None,
    error_code: str | None = None,
    failure_category: FailureCategory | None = None,
    retry_attempt: int = 0,
    duration_ms: float = 0.0,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    usage_source: str | None = None,
    estimated_cost_usd: float | None = None,
    pricing_version: str | None = None,
    metadata: Mapping[str, Any] | None = None,
    correlation_id: str | None = None,
    commit: bool = False,
) -> ReliabilityMetricEvent | None:
    """Persist a sanitized ReliabilityMetricEvent cleanly without leaking secrets."""
    resolved_cid = correlation_id or get_correlation_id()
    safe_meta = sanitize_reliability_metadata(dict(metadata or {}))
    resolved_cat = failure_category
    if resolved_cat is None and status.upper() not in {"OK", "SUCCEEDED", "CLOSED", "RECOVERED"}:
        resolved_cat = classify_failure_category(error_code=error_code)

    event = ReliabilityMetricEvent(
        owner_id=owner_id,
        correlation_id=sanitize_reliability_text(resolved_cid)[:64] if resolved_cid else None,
        component=component,
        operation=sanitize_reliability_text(operation)[:64],
        entity_id=entity_id,
        status=sanitize_reliability_text(status).upper()[:24],
        error_code=sanitize_reliability_text(error_code)[:64] if error_code else None,
        failure_category=resolved_cat,
        retry_attempt=max(0, int(retry_attempt)),
        duration_ms=max(0.0, float(duration_ms)),
        prompt_tokens=prompt_tokens if (prompt_tokens is not None and prompt_tokens >= 0) else None,
        completion_tokens=(
            completion_tokens if (completion_tokens is not None and completion_tokens >= 0) else None
        ),
        total_tokens=total_tokens if (total_tokens is not None and total_tokens >= 0) else None,
        usage_source=sanitize_reliability_text(usage_source).upper()[:24] if usage_source else None,
        estimated_cost_usd=(
            round(max(0.0, float(estimated_cost_usd)), 8)
            if estimated_cost_usd is not None
            else None
        ),
        pricing_version=sanitize_reliability_text(pricing_version)[:48] if pricing_version else None,
        metadata_json=safe_meta if isinstance(safe_meta, dict) else {},
    )
    try:
        if commit:
            db.add(event)
            db.commit()
            db.refresh(event)
            return event
        with db.begin_nested():
            db.add(event)
            db.flush()
        return event
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        if _is_missing_schema_error(exc):
            logger.debug("Skipping reliability metric persistence (schema 0012 pending).")
            return None
        logger.warning("Unable to persist reliability metric event: %s", type(exc).__name__)
        return None


def record_reliability_alert(
    db: Session,
    *,
    owner_id: uuid.UUID | None = None,
    alert_type: str,
    severity: ReliabilityAlertSeverity,
    component: ReliabilityComponent,
    title: str,
    message: str,
    commit: bool = False,
) -> ReliabilityAlert | None:
    """Persist a sanitized ReliabilityAlert cleanly."""
    alert = ReliabilityAlert(
        owner_id=owner_id,
        alert_type=sanitize_reliability_text(alert_type)[:48],
        severity=severity,
        component=component,
        title=sanitize_reliability_text(title)[:200],
        message=sanitize_reliability_text(message),
    )
    try:
        if commit:
            db.add(alert)
            db.commit()
            db.refresh(alert)
            return alert
        with db.begin_nested():
            db.add(alert)
            db.flush()
        return alert
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        if _is_missing_schema_error(exc):
            logger.debug("Skipping reliability alert persistence (schema 0012 pending).")
            return None
        logger.warning("Unable to persist reliability alert: %s", type(exc).__name__)
        return None


def record_event_with_factory(
    session_factory: Callable[[], Session] | None,
    *,
    owner_id: uuid.UUID | None = None,
    component: ReliabilityComponent,
    operation: str,
    status: str,
    entity_id: uuid.UUID | None = None,
    error_code: str | None = None,
    failure_category: FailureCategory | None = None,
    retry_attempt: int = 0,
    duration_ms: float = 0.0,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    total_tokens: int | None = None,
    usage_source: str | None = None,
    estimated_cost_usd: float | None = None,
    pricing_version: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> None:
    """Best-effort isolated telemetry writer used by background/retry hooks."""
    if session_factory is None:
        return
    try:
        with session_factory() as db:
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=component,
                operation=operation,
                status=status,
                entity_id=entity_id,
                error_code=error_code,
                failure_category=failure_category,
                retry_attempt=retry_attempt,
                duration_ms=duration_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=total_tokens,
                usage_source=usage_source,
                estimated_cost_usd=estimated_cost_usd,
                pricing_version=pricing_version,
                metadata=metadata,
                commit=True,
            )
    except Exception as exc:
        logger.warning("Isolated telemetry write failed: %s", type(exc).__name__)


__all__ = [
    "classify_failure_category",
    "record_event_with_factory",
    "record_reliability_alert",
    "record_reliability_event",
]
