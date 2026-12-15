"""Business logic and SQL aggregations for Phase 11 Reliability & Monitoring APIs."""

from datetime import datetime, timedelta, timezone
import logging
import math
from typing import Literal
import uuid

from sqlalchemy import String, case, cast, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

from ai_engine.tools.schemas import redact_sensitive_text
from app.core.config import get_settings
from app.db.session import get_session_factory
from app.models.enums import (
    ApprovalEntityType,
    ApprovalStatus,
    CircuitBreakerStatus,
    ExecutionStatus,
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
)
from app.models.execution import ExecutionSession
from app.models.reliability import (
    CircuitBreakerState,
    ReliabilityAlert,
    ReliabilityMetricEvent,
    sanitize_reliability_text,
)
from app.models.user import User
from app.schemas.reliability import (
    CircuitBreakerListResponse,
    CircuitBreakerResetRequest,
    CircuitBreakerResetResponse,
    CircuitBreakerStateRead,
    FailureAnalyticsItem,
    FailureAnalyticsListResponse,
    ReliabilityAlertAcknowledgeResponse,
    ReliabilityAlertListResponse,
    ReliabilityAlertRead,
    ReliabilityMetricBucket,
    ReliabilityMetricsResponse,
    ReliabilityOverviewResponse,
    StaleExecutionItem,
    StaleExecutionListResponse,
    StaleExecutionRecoverRequest,
    StaleExecutionRecoverResponse,
    StaleExecutionTaskSummary,
)
from app.services import execution_service
from app.services.approval_service import ApprovalService
from app.services.circuit_breaker_service import CircuitBreakerService
from app.services.exceptions import (
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)

logger = logging.getLogger(__name__)

_SUCCESS_METRIC_STATUSES: tuple[str, ...] = (
    "OK",
    "SUCCEEDED",
    "COMPLETED",
    "RECOVERED",
    "CLOSED",
    "RESET",
)
_FAILURE_METRIC_STATUSES: tuple[str, ...] = (
    "FAILED",
    "BLOCKED",
    "CONFLICT",
    "CLAIM_CONFLICT",
    "OPEN",
)
_MAX_METRICS_WINDOW_DAYS = 90


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def validate_date_range(
    start_date: datetime | None,
    end_date: datetime | None,
    *,
    max_days: int | None = None,
) -> tuple[datetime | None, datetime | None]:
    """Validate optional UTC-normalized date bounds and maximum query span."""
    start_utc = _as_utc(start_date)
    end_utc = _as_utc(end_date)
    if start_utc is not None and end_utc is not None:
        if start_utc > end_utc:
            raise ValueError("start_date must be earlier than or equal to end_date.")
        if max_days is not None and (end_utc - start_utc) > timedelta(days=max_days):
            raise ValueError(f"Date range cannot exceed {max_days} days.")
    return start_utc, end_utc


def _percentile_sorted(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    n = len(sorted_vals)
    if n == 1:
        return round(float(sorted_vals[0]), 3)
    pos = (n - 1) * p
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return round(float(sorted_vals[lo]), 3)
    frac = pos - lo
    return round(float(sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac), 3)


def _parse_bucket_dt(raw: datetime | str) -> datetime:
    if isinstance(raw, datetime):
        return _as_utc(raw) or _now_utc()
    parsed = datetime.fromisoformat(str(raw))
    return _as_utc(parsed) or _now_utc()


def _dialect_name(db: Session) -> str:
    try:
        return db.get_bind().dialect.name
    except Exception:
        return "sqlite"


# ---------------------------------------------------------------------------
# 1. Reliability Overview
# ---------------------------------------------------------------------------


def get_reliability_overview(
    db: Session,
    *,
    owner_id: uuid.UUID,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
) -> ReliabilityOverviewResponse:
    """Compute owner-scoped reliability overview via single-pass SQL aggregations."""
    start_utc, end_utc = validate_date_range(start_date, end_date)
    now_utc = _now_utc()

    exec_filters = [ExecutionSession.owner_id == owner_id]
    event_filters = [ReliabilityMetricEvent.owner_id == owner_id]
    if start_utc is not None:
        exec_filters.append(ExecutionSession.created_at >= start_utc)
        event_filters.append(ReliabilityMetricEvent.created_at >= start_utc)
    if end_utc is not None:
        exec_filters.append(ExecutionSession.created_at <= end_utc)
        event_filters.append(ReliabilityMetricEvent.created_at <= end_utc)

    stale_cond = (
        (ExecutionSession.status == ExecutionStatus.RUNNING)
        & or_(
            ExecutionSession.claim_expires_at.is_(None),
            ExecutionSession.claim_expires_at <= now_utc,
        )
    )

    try:
        exec_row = db.execute(
            select(
                func.count(ExecutionSession.id).label("total_executions"),
                func.coalesce(
                    func.sum(case((ExecutionSession.status == ExecutionStatus.SUCCEEDED, 1), else_=0)),
                    0,
                ).label("successful_executions"),
                func.coalesce(
                    func.sum(case((ExecutionSession.status == ExecutionStatus.FAILED, 1), else_=0)),
                    0,
                ).label("failed_executions"),
                func.coalesce(
                    func.sum(case((ExecutionSession.status == ExecutionStatus.RUNNING, 1), else_=0)),
                    0,
                ).label("running_executions"),
                func.coalesce(
                    func.sum(case((stale_cond, 1), else_=0)),
                    0,
                ).label("stale_executions"),
                func.coalesce(func.avg(ExecutionSession.duration_ms), 0.0).label("avg_duration_ms"),
            ).where(*exec_filters)
        ).one()

        recent_cutoff = now_utc - timedelta(hours=24)
        if start_utc is not None and start_utc > recent_cutoff:
            recent_cutoff = start_utc

        total_events = int(
            db.scalar(select(func.count(ReliabilityMetricEvent.id)).where(*event_filters)) or 0
        )
        recent_failures = int(
            db.scalar(
                select(func.count(ReliabilityMetricEvent.id)).where(
                    *event_filters,
                    ReliabilityMetricEvent.created_at >= recent_cutoff,
                    ReliabilityMetricEvent.status.in_(_FAILURE_METRIC_STATUSES),
                )
            )
            or 0
        )
        open_breakers = int(
            db.scalar(
                select(func.count(CircuitBreakerState.service_key)).where(
                    CircuitBreakerState.state == CircuitBreakerStatus.OPEN
                )
            )
            or 0
        )
        unack_alerts = int(
            db.scalar(
                select(func.count(ReliabilityAlert.id)).where(
                    ReliabilityAlert.owner_id == owner_id,
                    ReliabilityAlert.is_acknowledged.is_(False),
                )
            )
            or 0
        )
    except SQLAlchemyError as exc:
        logger.warning("Failed aggregating reliability overview: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to compute reliability overview.") from exc

    total_exec = int(exec_row.total_executions or 0)
    succ_exec = int(exec_row.successful_executions or 0)
    fail_exec = int(exec_row.failed_executions or 0)
    terminal_completed = succ_exec + fail_exec
    success_rate = round((succ_exec / terminal_completed) * 100.0, 2) if terminal_completed > 0 else 0.0

    return ReliabilityOverviewResponse(
        start_date=start_utc,
        end_date=end_utc,
        total_executions=total_exec,
        successful_executions=succ_exec,
        failed_executions=fail_exec,
        running_executions=int(exec_row.running_executions or 0),
        stale_executions=int(exec_row.stale_executions or 0),
        success_rate=success_rate,
        avg_execution_duration_ms=round(float(exec_row.avg_duration_ms or 0.0), 3),
        total_reliability_events=total_events,
        open_circuit_breakers=open_breakers,
        unacknowledged_alerts=unack_alerts,
        recent_failure_count=recent_failures,
        generated_at=now_utc,
    )


# ---------------------------------------------------------------------------
# 2. Reliability Metrics (SQL Aggregates, Percentiles & Time Buckets)
# ---------------------------------------------------------------------------


def get_reliability_metrics(
    db: Session,
    *,
    owner_id: uuid.UUID,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    component: ReliabilityComponent | None = None,
    operation: str | None = None,
    status_filter: str | None = None,
    interval: Literal["hour", "day"] = "hour",
) -> ReliabilityMetricsResponse:
    """Compute bounded SQL-aggregated metrics, P50/P95/P99 latency, and bucketed rates."""
    now_utc = _now_utc()
    start_utc, end_utc = validate_date_range(
        start_date, end_date, max_days=_MAX_METRICS_WINDOW_DAYS
    )
    if end_utc is None:
        end_utc = now_utc
    if start_utc is None:
        start_utc = end_utc - timedelta(days=7)
    if start_utc > end_utc:
        raise ValueError("start_date must be earlier than or equal to end_date.")
    if (end_utc - start_utc) > timedelta(days=_MAX_METRICS_WINDOW_DAYS):
        raise ValueError(f"Date range cannot exceed {_MAX_METRICS_WINDOW_DAYS} days.")

    clean_operation = sanitize_reliability_text(operation).strip()[:64] if operation and operation.strip() else None
    clean_status = sanitize_reliability_text(status_filter).strip().upper()[:24] if status_filter and status_filter.strip() else None

    filters = [
        ReliabilityMetricEvent.owner_id == owner_id,
        ReliabilityMetricEvent.created_at >= start_utc,
        ReliabilityMetricEvent.created_at <= end_utc,
    ]
    if component is not None:
        filters.append(ReliabilityMetricEvent.component == component)
    if clean_operation is not None:
        filters.append(ReliabilityMetricEvent.operation == clean_operation)
    if clean_status is not None:
        filters.append(ReliabilityMetricEvent.status == clean_status)

    success_expr = case((ReliabilityMetricEvent.status.in_(_SUCCESS_METRIC_STATUSES), 1), else_=0)
    failure_expr = case((ReliabilityMetricEvent.status.in_(_FAILURE_METRIC_STATUSES), 1), else_=0)

    try:
        agg_row = db.execute(
            select(
                func.count(ReliabilityMetricEvent.id).label("total_requests"),
                func.coalesce(func.sum(success_expr), 0).label("success_count"),
                func.coalesce(func.sum(failure_expr), 0).label("failure_count"),
                func.coalesce(func.avg(ReliabilityMetricEvent.duration_ms), 0.0).label("avg_duration_ms"),
            ).where(*filters)
        ).one()

        dialect = _dialect_name(db)
        total_req = int(agg_row.total_requests or 0)
        if total_req == 0:
            p50 = p95 = p99 = 0.0
        elif dialect == "postgresql":
            pct_row = db.execute(
                select(
                    func.coalesce(
                        func.percentile_cont(0.50).within_group(ReliabilityMetricEvent.duration_ms),
                        0.0,
                    ).label("p50"),
                    func.coalesce(
                        func.percentile_cont(0.95).within_group(ReliabilityMetricEvent.duration_ms),
                        0.0,
                    ).label("p95"),
                    func.coalesce(
                        func.percentile_cont(0.99).within_group(ReliabilityMetricEvent.duration_ms),
                        0.0,
                    ).label("p99"),
                ).where(*filters)
            ).one()
            p50 = round(float(pct_row.p50 or 0.0), 3)
            p95 = round(float(pct_row.p95 or 0.0), 3)
            p99 = round(float(pct_row.p99 or 0.0), 3)
        else:
            durations = [
                float(val)
                for val in db.scalars(
                    select(ReliabilityMetricEvent.duration_ms)
                    .where(*filters)
                    .order_by(ReliabilityMetricEvent.duration_ms.asc())
                ).all()
            ]
            p50 = _percentile_sorted(durations, 0.50)
            p95 = _percentile_sorted(durations, 0.95)
            p99 = _percentile_sorted(durations, 0.99)

        if dialect == "postgresql":
            bucket_col = func.date_trunc(interval, ReliabilityMetricEvent.created_at).label("bucket_start")
        else:
            fmt = "%Y-%m-%dT%H:00:00" if interval == "hour" else "%Y-%m-%dT00:00:00"
            bucket_col = func.strftime(fmt, ReliabilityMetricEvent.created_at).label("bucket_start")

        bucket_rows = db.execute(
            select(
                bucket_col,
                func.count(ReliabilityMetricEvent.id).label("total_requests"),
                func.coalesce(func.sum(success_expr), 0).label("success_count"),
                func.coalesce(func.sum(failure_expr), 0).label("failure_count"),
                func.coalesce(func.avg(ReliabilityMetricEvent.duration_ms), 0.0).label("avg_duration_ms"),
            )
            .where(*filters)
            .group_by(bucket_col)
            .order_by(bucket_col.asc())
        ).all()
    except SQLAlchemyError as exc:
        logger.warning("Failed aggregating reliability metrics: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to compute reliability metrics.") from exc

    succ_cnt = int(agg_row.success_count or 0)
    fail_cnt = int(agg_row.failure_count or 0)
    denom = succ_cnt + fail_cnt
    overall_rate = round((succ_cnt / denom) * 100.0, 2) if denom > 0 else 0.0

    buckets: list[ReliabilityMetricBucket] = []
    for row in bucket_rows:
        b_succ = int(row.success_count or 0)
        b_fail = int(row.failure_count or 0)
        b_denom = b_succ + b_fail
        b_rate = round((b_succ / b_denom) * 100.0, 2) if b_denom > 0 else 0.0
        buckets.append(
            ReliabilityMetricBucket(
                bucket_start=_parse_bucket_dt(row.bucket_start),
                total_requests=int(row.total_requests or 0),
                success_count=b_succ,
                failure_count=b_fail,
                success_rate=b_rate,
                average_duration_ms=round(float(row.avg_duration_ms or 0.0), 3),
            )
        )

    return ReliabilityMetricsResponse(
        start_date=start_utc,
        end_date=end_utc,
        interval=interval,
        component=component,
        operation=clean_operation,
        status=clean_status,
        total_requests=total_req,
        success_count=succ_cnt,
        failure_count=fail_cnt,
        success_rate=overall_rate,
        average_duration_ms=round(float(agg_row.avg_duration_ms or 0.0), 3),
        p50_duration_ms=p50,
        p95_duration_ms=p95,
        p99_duration_ms=p99,
        buckets=buckets,
    )


# ---------------------------------------------------------------------------
# 3. Failure Analytics (Sanitized Grouped Summaries)
# ---------------------------------------------------------------------------


def list_failure_analytics(
    db: Session,
    *,
    owner_id: uuid.UUID,
    failure_category: FailureCategory | None = None,
    component: ReliabilityComponent | None = None,
    operation: str | None = None,
    error_code: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    limit: int = 25,
    offset: int = 0,
) -> FailureAnalyticsListResponse:
    """Return paginated SQL-grouped failure analytics scrubbed of any sensitive values."""
    start_utc, end_utc = validate_date_range(start_date, end_date)
    filters = [
        ReliabilityMetricEvent.owner_id == owner_id,
        or_(
            ReliabilityMetricEvent.status.in_(_FAILURE_METRIC_STATUSES),
            ReliabilityMetricEvent.failure_category.is_not(None)
            & (ReliabilityMetricEvent.failure_category != FailureCategory.NONE),
        ),
    ]
    if failure_category is not None:
        filters.append(ReliabilityMetricEvent.failure_category == failure_category)
    if component is not None:
        filters.append(ReliabilityMetricEvent.component == component)
    if operation and operation.strip():
        filters.append(ReliabilityMetricEvent.operation == sanitize_reliability_text(operation).strip()[:64])
    if error_code and error_code.strip():
        filters.append(ReliabilityMetricEvent.error_code == sanitize_reliability_text(error_code).strip()[:64])
    if start_utc is not None:
        filters.append(ReliabilityMetricEvent.created_at >= start_utc)
    if end_utc is not None:
        filters.append(ReliabilityMetricEvent.created_at <= end_utc)

    cat_col = func.coalesce(ReliabilityMetricEvent.failure_category, FailureCategory.INTERNAL).label(
        "failure_category"
    )
    err_col = func.coalesce(ReliabilityMetricEvent.error_code, "UNSPECIFIED_ERROR").label("error_code")

    grouped_stmt = (
        select(
            cat_col,
            ReliabilityMetricEvent.component.label("component"),
            ReliabilityMetricEvent.operation.label("operation"),
            err_col,
            func.count(ReliabilityMetricEvent.id).label("occurrence_count"),
            func.max(ReliabilityMetricEvent.created_at).label("latest_occurrence"),
            func.max(cast(ReliabilityMetricEvent.entity_id, String)).label("related_entity_id_str"),
            func.coalesce(func.max(ReliabilityMetricEvent.retry_attempt), 0).label("max_retry_attempt"),
            func.coalesce(func.avg(ReliabilityMetricEvent.retry_attempt), 0.0).label("avg_retry_attempt"),
        )
        .where(*filters)
        .group_by(
            cat_col,
            ReliabilityMetricEvent.component,
            ReliabilityMetricEvent.operation,
            err_col,
        )
    )

    try:
        total = int(db.scalar(select(func.count()).select_from(grouped_stmt.subquery())) or 0)
        rows = db.execute(
            grouped_stmt.order_by(func.max(ReliabilityMetricEvent.created_at).desc())
            .limit(limit)
            .offset(offset)
        ).all()
    except SQLAlchemyError as exc:
        logger.warning("Failed querying failure analytics: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to load failure analytics.") from exc

    items: list[FailureAnalyticsItem] = []
    for row in rows:
        raw_cat = row.failure_category
        resolved_cat = (
            raw_cat
            if isinstance(raw_cat, FailureCategory)
            else FailureCategory(str(raw_cat))
        )
        rel_uuid: uuid.UUID | None = None
        if row.related_entity_id_str:
            try:
                rel_uuid = uuid.UUID(str(row.related_entity_id_str))
            except ValueError:
                rel_uuid = None

        items.append(
            FailureAnalyticsItem(
                failure_category=resolved_cat,
                component=row.component,
                operation=sanitize_reliability_text(row.operation)[:64],
                error_code=sanitize_reliability_text(row.error_code)[:64],
                occurrence_count=int(row.occurrence_count or 0),
                latest_occurrence=_as_utc(row.latest_occurrence) or _now_utc(),
                related_entity_id=rel_uuid,
                max_retry_attempt=int(row.max_retry_attempt or 0),
                avg_retry_attempt=round(float(row.avg_retry_attempt or 0.0), 2),
            )
        )

    return FailureAnalyticsListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# 4. Circuit Breakers
# ---------------------------------------------------------------------------


def list_circuit_breakers(
    db: Session,
    *,
    current_user: User,
) -> CircuitBreakerListResponse:
    """List global dependency circuit breakers and any scoped strictly to current_user."""
    user_prefix = f"user:{current_user.id}:"
    try:
        rows = list(
            db.scalars(
                select(CircuitBreakerState)
                .where(
                    or_(
                        ~CircuitBreakerState.service_key.like("user:%"),
                        CircuitBreakerState.service_key.like(f"{user_prefix}%"),
                    )
                )
                .order_by(CircuitBreakerState.updated_at.desc())
            ).all()
        )
    except SQLAlchemyError as exc:
        logger.warning("Failed listing circuit breakers: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to load circuit breaker states.") from exc

    items = [
        CircuitBreakerStateRead(
            service_key=sanitize_reliability_text(row.service_key)[:100],
            state=row.state,
            failure_count=int(row.failure_count or 0),
            success_count=int(row.success_count or 0),
            last_error_code=sanitize_reliability_text(row.last_error_code)[:64] if row.last_error_code else None,
            last_failure_at=_as_utc(row.last_failure_at),
            opened_at=_as_utc(row.opened_at),
            next_retry_at=_as_utc(row.next_retry_at),
            updated_at=_as_utc(row.updated_at) or _now_utc(),
        )
        for row in rows
    ]
    return CircuitBreakerListResponse(items=items, total=len(items))


def reset_circuit_breaker(
    db: Session,
    *,
    service_key: str,
    current_user: User,
    payload: CircuitBreakerResetRequest | None = None,
) -> CircuitBreakerResetResponse:
    """Authorize and atomically reset a persisted circuit breaker without touching security gates."""
    validated_key = CircuitBreakerService.validate_service_key(service_key)
    settings = get_settings()
    is_own_user_key = validated_key.startswith(f"user:{current_user.id}:")
    if not is_own_user_key and not settings.is_reliability_admin(current_user.email):
        raise ForbiddenError(
            "Only authorized reliability administrators can reset system circuit breakers."
        )

    component = (
        ReliabilityComponent.LLM
        if validated_key.startswith("llm:")
        else ReliabilityComponent.TOOL
        if validated_key.startswith("tool:")
        else ReliabilityComponent.SYSTEM
    )
    breaker = CircuitBreakerService(get_session_factory(), component=component)
    updated_row, prev_state = breaker.reset_circuit_breaker(
        validated_key,
        actor_user_id=current_user.id,
        reason=payload.reason if payload else None,
    )
    now_utc = _now_utc()
    return CircuitBreakerResetResponse(
        circuit_breaker=CircuitBreakerStateRead(
            service_key=updated_row.service_key,
            state=updated_row.state,
            failure_count=int(updated_row.failure_count or 0),
            success_count=int(updated_row.success_count or 0),
            last_error_code=updated_row.last_error_code,
            last_failure_at=_as_utc(updated_row.last_failure_at),
            opened_at=_as_utc(updated_row.opened_at),
            next_retry_at=_as_utc(updated_row.next_retry_at),
            updated_at=_as_utc(updated_row.updated_at) or now_utc,
        ),
        previous_state=prev_state,
        reset_by_user_id=current_user.id,
        reset_at=now_utc,
        message=f"Circuit breaker '{validated_key}' reset from {prev_state.value} to CLOSED.",
    )


# ---------------------------------------------------------------------------
# 5. Stale Execution Detection & Safe Recovery
# ---------------------------------------------------------------------------


def _assess_stale_recovery_eligibility(
    db: Session,
    execution: ExecutionSession,
    *,
    owner_id: uuid.UUID,
) -> tuple[bool, str]:
    if execution.cancel_requested:
        return True, "Pending user cancellation; recovery transitions execution safely to CANCELLED."

    uncertain = execution_service._detect_uncertain_in_flight_task(execution)
    if uncertain is not None:
        return (
            False,
            f"Uncertain in-flight task '{sanitize_reliability_text(uncertain)}' requires manual review rather than automatic replay.",
        )

    try:
        specs = execution_service._decrypt_execution_task_specs(execution)
        agent = execution_service.build_execution_agent_for_user(owner_id)
        requires_restricted = execution_service._specs_require_restricted_tool_approval(
            specs, agent=agent
        )
    except Exception:
        return (
            False,
            "Encrypted execution specifications cannot be verified; automatic replay is blocked.",
        )

    latest_req = ApprovalService.find_latest_request_for_entity(
        db,
        owner_id=owner_id,
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        entity_id=execution.id,
    )
    if requires_restricted and latest_req is None:
        return False, "Missing canonical Phase 10 HITL approval request; fresh approval is required."
    if latest_req is not None and (
        latest_req.consumed_at is not None or latest_req.status != ApprovalStatus.APPROVED
    ):
        return (
            False,
            f"Approval request ({latest_req.status.value}) cannot be replayed; recovery will fail closed.",
        )

    return True, "Eligible for safe recovery without repeating already-succeeded tasks."


def list_stale_executions(
    db: Session,
    *,
    owner_id: uuid.UUID,
    limit: int = 25,
    offset: int = 0,
) -> StaleExecutionListResponse:
    """List paginated owner-scoped stale RUNNING executions with safe task and eligibility info."""
    now_utc = _now_utc()
    stale_filter = [
        ExecutionSession.owner_id == owner_id,
        ExecutionSession.status == ExecutionStatus.RUNNING,
        or_(
            ExecutionSession.claim_expires_at.is_(None),
            ExecutionSession.claim_expires_at <= now_utc,
        ),
    ]

    try:
        total = int(db.scalar(select(func.count(ExecutionSession.id)).where(*stale_filter)) or 0)
        rows = list(
            db.scalars(
                select(ExecutionSession)
                .options(
                    selectinload(ExecutionSession.attempts),
                    selectinload(ExecutionSession.events),
                )
                .where(*stale_filter)
                .order_by(ExecutionSession.updated_at.asc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
    except SQLAlchemyError as exc:
        logger.warning("Failed listing stale executions: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to list stale executions.") from exc

    items: list[StaleExecutionItem] = []
    for row in rows:
        safe_tasks: list[StaleExecutionTaskSummary] = []
        for idx, raw_spec in enumerate(list(row.task_specs_json or []), start=1):
            if not isinstance(raw_spec, dict):
                continue
            safe_tasks.append(
                StaleExecutionTaskSummary(
                    title=redact_sensitive_text(str(raw_spec.get("title") or f"Task {idx}"))[:200],
                    tool_name=(
                        sanitize_reliability_text(str(raw_spec["tool_name"]))[:100]
                        if raw_spec.get("tool_name")
                        else None
                    ),
                    execution_order=int(raw_spec.get("execution_order") or idx),
                )
            )
        last_event_at = max((_as_utc(ev.created_at) for ev in row.events if ev.created_at), default=None)
        last_activity = max(
            [dt for dt in (_as_utc(row.updated_at), _as_utc(row.started_at), last_event_at) if dt is not None],
            default=now_utc,
        )
        eligible, reason = _assess_stale_recovery_eligibility(db, row, owner_id=owner_id)
        items.append(
            StaleExecutionItem(
                execution_id=row.id,
                project_id=row.project_id,
                planning_session_id=row.planning_session_id,
                task_id=row.task_id,
                status=row.status,
                total_tasks=int(row.total_tasks or 0),
                completed_tasks=int(row.completed_tasks or 0),
                tasks=safe_tasks,
                last_activity_at=last_activity,
                claim_expires_at=_as_utc(row.claim_expires_at),
                duration_ms=float(row.duration_ms) if row.duration_ms is not None else None,
                error_code=sanitize_reliability_text(row.error_code)[:64] if row.error_code else None,
                cancel_requested=bool(row.cancel_requested),
                recovery_eligible=eligible,
                recovery_reason=reason,
            )
        )

    return StaleExecutionListResponse(
        items=items,
        total=total,
        limit=limit,
        offset=offset,
    )


def recover_stale_execution(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: StaleExecutionRecoverRequest | None = None,
) -> StaleExecutionRecoverResponse:
    """Delegate stale execution recovery to execution_service while preserving ownership and HITL gates."""
    resume_flag = bool(payload.resume) if payload is not None else False
    result = execution_service.recover_stale_execution(
        db,
        execution_id,
        owner_id=owner_id,
        resume=resume_flag,
    )
    db.expire_all()
    row = db.get(ExecutionSession, execution_id)
    err_code = row.error_code if row is not None else None
    recovered_cleanly = result.status != ExecutionStatus.FAILED or err_code not in {
        "UNCERTAIN_IN_FLIGHT_REQUIRES_REVIEW",
        "APPROVAL_REPLAY_BLOCKED",
    }
    if err_code == "UNCERTAIN_IN_FLIGHT_REQUIRES_REVIEW":
        msg = "Stale execution halted: uncertain in-flight task requires manual review."
    elif err_code == "APPROVAL_REPLAY_BLOCKED":
        msg = "Stale execution halted: consumed or missing approval cannot be replayed."
    elif result.status == ExecutionStatus.CANCELLED:
        msg = "Stale execution finalized cleanly as CANCELLED per pending cancellation request."
    elif result.status == ExecutionStatus.QUEUED:
        msg = "Stale execution safely reset to QUEUED preserving completed task history."
    else:
        msg = f"Stale execution recovery finished with status {result.status.value}."

    return StaleExecutionRecoverResponse(
        execution_id=result.id,
        previous_status=ExecutionStatus.RUNNING,
        recovered_status=result.status,
        completed_tasks=result.completed_tasks,
        total_tasks=result.total_tasks,
        error_code=err_code,
        recovered=recovered_cleanly,
        message=msg,
        execution=result,
    )


# ---------------------------------------------------------------------------
# 6. Reliability Alerts
# ---------------------------------------------------------------------------


def list_alerts(
    db: Session,
    *,
    owner_id: uuid.UUID,
    is_admin: bool = False,
    include_system: bool = False,
    severity: ReliabilityAlertSeverity | None = None,
    component: ReliabilityComponent | None = None,
    is_acknowledged: bool | None = None,
    limit: int = 25,
    offset: int = 0,
) -> ReliabilityAlertListResponse:
    """List paginated owner-scoped reliability alerts."""
    owner_cond = (
        or_(ReliabilityAlert.owner_id == owner_id, ReliabilityAlert.owner_id.is_(None))
        if (is_admin and include_system)
        else (ReliabilityAlert.owner_id == owner_id)
    )
    filters = [owner_cond]
    if severity is not None:
        filters.append(ReliabilityAlert.severity == severity)
    if component is not None:
        filters.append(ReliabilityAlert.component == component)
    if is_acknowledged is not None:
        filters.append(ReliabilityAlert.is_acknowledged.is_(is_acknowledged))

    try:
        total = int(db.scalar(select(func.count(ReliabilityAlert.id)).where(*filters)) or 0)
        unack_total = int(
            db.scalar(
                select(func.count(ReliabilityAlert.id)).where(
                    owner_cond,
                    ReliabilityAlert.is_acknowledged.is_(False),
                )
            )
            or 0
        )
        rows = list(
            db.scalars(
                select(ReliabilityAlert)
                .where(*filters)
                .order_by(ReliabilityAlert.created_at.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
    except SQLAlchemyError as exc:
        logger.warning("Failed listing reliability alerts: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to load reliability alerts.") from exc

    return ReliabilityAlertListResponse(
        items=[ReliabilityAlertRead.model_validate(row) for row in rows],
        total=total,
        unacknowledged_count=unack_total,
        limit=limit,
        offset=offset,
    )


def acknowledge_alert(
    db: Session,
    *,
    alert_id: uuid.UUID,
    owner_id: uuid.UUID,
    is_admin: bool = False,
) -> ReliabilityAlertAcknowledgeResponse:
    """Atomically acknowledge an owner-visible reliability alert (404 on missing or cross-user)."""
    now_utc = _now_utc()
    owner_cond = (
        or_(ReliabilityAlert.owner_id == owner_id, ReliabilityAlert.owner_id.is_(None))
        if is_admin
        else (ReliabilityAlert.owner_id == owner_id)
    )

    try:
        res = db.execute(
            update(ReliabilityAlert)
            .where(ReliabilityAlert.id == alert_id, owner_cond)
            .values(
                is_acknowledged=True,
                acknowledged_at=func.coalesce(ReliabilityAlert.acknowledged_at, now_utc),
            )
            .execution_options(synchronize_session=False)
        )
        if res.rowcount != 1:
            db.rollback()
            raise ResourceNotFoundError(f"Reliability alert '{alert_id}' was not found.")
        db.commit()
        row = db.scalar(select(ReliabilityAlert).where(ReliabilityAlert.id == alert_id, owner_cond))
        if row is None:
            raise ResourceNotFoundError(f"Reliability alert '{alert_id}' was not found.")
        db.refresh(row)
    except ResourceNotFoundError:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed acknowledging reliability alert %s: %s", alert_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to acknowledge reliability alert.") from exc

    return ReliabilityAlertAcknowledgeResponse(
        alert=ReliabilityAlertRead.model_validate(row),
        acknowledged=True,
        message="Reliability alert acknowledged.",
    )
