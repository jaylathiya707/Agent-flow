"""Durable PostgreSQL/SQLite circuit breaker service for external providers and tools."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
import re
from typing import TypeVar
import uuid

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import get_session_factory
from app.models.enums import (
    CircuitBreakerStatus,
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
)
from app.models.reliability import CircuitBreakerState, sanitize_reliability_text
from app.services.exceptions import ResourceNotFoundError
from app.services.reliability_telemetry import (
    classify_failure_category,
    record_event_with_factory,
    record_reliability_alert,
    record_reliability_event,
)

logger = logging.getLogger(__name__)
_T = TypeVar("_T")
_SERVICE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:._-]{0,99}$")
_SECRET_KEY_MARKERS: tuple[str, ...] = ("sk-", "bearer", "password", "secret", "token=", "aes256gcm")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _uses_row_lock(db: Session) -> bool:
    try:
        bind = db.get_bind()
        return bind.dialect.name in {"postgresql", "mysql", "oracle"}
    except Exception:
        return False


class CircuitBreakerOpenError(RuntimeError):
    """Raised fail-closed when a dependency circuit is OPEN, HALF_OPEN busy, or unreadable."""

    error_code: str = "CIRCUIT_OPEN"
    retryable: bool = True

    def __init__(
        self,
        message: str,
        *,
        service_key: str,
        retry_after_seconds: float = 0.0,
        next_retry_at: datetime | None = None,
    ) -> None:
        super().__init__(message)
        self.service_key = service_key
        self.retry_after_seconds = max(0.0, float(retry_after_seconds))
        self.next_retry_at = next_retry_at


@dataclass(frozen=True)
class CircuitBreakerConfig:
    """Configuration governing failure thresholds and half-open cooldown leases."""

    failure_threshold: int = 5
    recovery_timeout_seconds: float = 30.0
    half_open_probe_timeout_seconds: float = 30.0
    success_threshold: int = 1


class CircuitBreakerService:
    """Concurrency-safe persistent circuit breaker using SQLAlchemy transactions and CAS updates."""

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        config: CircuitBreakerConfig | None = None,
        now_fn: Callable[[], datetime] = _now_utc,
        component: ReliabilityComponent = ReliabilityComponent.SYSTEM,
    ) -> None:
        self._session_factory = session_factory
        self._config = config or CircuitBreakerConfig()
        self._now_fn = now_fn
        self._component = component

    @staticmethod
    def validate_service_key(service_key: str) -> str:
        """Validate an externally supplied circuit-breaker service_key against safe format rules."""
        raw = (service_key or "").strip()
        if not raw or len(raw) > 100 or ".." in raw:
            raise ValueError("Invalid circuit breaker service_key format.")
        if not _SERVICE_KEY_RE.match(raw):
            raise ValueError("Circuit breaker service_key contains unsupported characters.")
        lowered = raw.lower()
        if any(marker in lowered for marker in _SECRET_KEY_MARKERS):
            raise ValueError("Circuit breaker service_key cannot contain secret-like tokens.")
        return sanitize_reliability_text(raw)[:100]

    @staticmethod
    def _normalize_service_key(service_key: str) -> str:
        cleaned = sanitize_reliability_text(service_key).strip()[:100]
        if not cleaned:
            raise ValueError("Circuit breaker service_key cannot be empty.")
        return cleaned

    def reset_circuit_breaker(
        self,
        service_key: str,
        *,
        actor_user_id: uuid.UUID,
        reason: str | None = None,
    ) -> tuple[CircuitBreakerState, CircuitBreakerStatus]:
        """Atomically reset an existing circuit breaker to CLOSED and record an operational event."""
        key = self.validate_service_key(service_key)
        now_utc = _as_utc(self._now_fn()) or _now_utc()
        safe_reason = sanitize_reliability_text(reason or "").strip()[:500] or None

        try:
            with self._session_factory() as db:
                stmt = select(CircuitBreakerState).where(CircuitBreakerState.service_key == key)
                if _uses_row_lock(db):
                    stmt = stmt.with_for_update()
                existing = db.scalar(stmt)
                if existing is None:
                    raise ResourceNotFoundError(f"Circuit breaker '{key}' was not found.")

                prev_state = self._coerce_status(existing.state) or CircuitBreakerStatus.OPEN
                res = db.execute(
                    update(CircuitBreakerState)
                    .where(CircuitBreakerState.service_key == key)
                    .values(
                        state=CircuitBreakerStatus.CLOSED,
                        failure_count=0,
                        success_count=0,
                        last_error_code=None,
                        opened_at=None,
                        next_retry_at=None,
                        updated_at=now_utc,
                    )
                    .execution_options(synchronize_session=False)
                )
                if res.rowcount != 1:
                    db.rollback()
                    raise ResourceNotFoundError(f"Circuit breaker '{key}' was not found.")

                record_reliability_event(
                    db,
                    owner_id=actor_user_id,
                    component=self._component,
                    operation=f"circuit:{key}",
                    status="RESET",
                    failure_category=FailureCategory.NONE,
                    metadata={
                        "service_key": key,
                        "previous_state": prev_state.value,
                        "reset_by_user_id": str(actor_user_id),
                        **({"reason": safe_reason} if safe_reason else {}),
                    },
                    commit=False,
                )
                db.commit()
                db.expire_all()
                refreshed = db.scalar(
                    select(CircuitBreakerState).where(CircuitBreakerState.service_key == key)
                )
                assert refreshed is not None
                return refreshed, prev_state
        except (ResourceNotFoundError, ValueError):
            raise
        except SQLAlchemyError as exc:
            logger.warning("Circuit breaker reset DB error for '%s': %s", key, type(exc).__name__)
            raise CircuitBreakerOpenError(
                f"Failed resetting circuit breaker '{key}'.",
                service_key=key,
            ) from exc

    def _get_or_create_row(self, db: Session, service_key: str, *, for_update: bool = False) -> CircuitBreakerState:
        stmt = select(CircuitBreakerState).where(CircuitBreakerState.service_key == service_key)
        if for_update and _uses_row_lock(db):
            stmt = stmt.with_for_update()
        row = db.scalar(stmt)
        if row is not None:
            return row

        now_utc = _as_utc(self._now_fn()) or _now_utc()
        new_row = CircuitBreakerState(
            service_key=service_key,
            state=CircuitBreakerStatus.CLOSED,
            failure_count=0,
            success_count=0,
            updated_at=now_utc,
        )
        try:
            with db.begin_nested():
                db.add(new_row)
                db.flush()
            return new_row
        except IntegrityError:
            retry_stmt = select(CircuitBreakerState).where(CircuitBreakerState.service_key == service_key)
            if for_update and _uses_row_lock(db):
                retry_stmt = retry_stmt.with_for_update()
            existing = db.scalar(retry_stmt)
            if existing is None:
                raise
            return existing

    @staticmethod
    def _coerce_status(raw_state: CircuitBreakerStatus | str | None) -> CircuitBreakerStatus | None:
        if isinstance(raw_state, CircuitBreakerStatus):
            return raw_state
        if isinstance(raw_state, str):
            try:
                return CircuitBreakerStatus(raw_state.strip().upper())
            except ValueError:
                return None
        return None

    def get_state(self, service_key: str) -> CircuitBreakerState:
        """Read (or lazily initialize) persisted CircuitBreakerState, failing closed on DB errors."""
        key = self._normalize_service_key(service_key)
        try:
            with self._session_factory() as db:
                row = self._get_or_create_row(db, key, for_update=False)
                db.commit()
                db.refresh(row)
                return row
        except SQLAlchemyError as exc:
            logger.warning("Circuit breaker DB read failed for '%s': %s", key, type(exc).__name__)
            raise CircuitBreakerOpenError(
                f"Circuit breaker storage unavailable for '{key}'; failing closed.",
                service_key=key,
                retry_after_seconds=self._config.recovery_timeout_seconds,
            ) from exc

    def before_call(self, service_key: str) -> str:
        """Authorize a dependency call or fail closed with CircuitBreakerOpenError.

        Guarantees at most one concurrent HALF_OPEN probe via atomic compare-and-swap.
        """
        key = self._normalize_service_key(service_key)
        now_utc = _as_utc(self._now_fn()) or _now_utc()

        try:
            with self._session_factory() as db:
                row = self._get_or_create_row(db, key, for_update=False)
                state = self._coerce_status(row.state)

                # Invalid/corrupted persisted state fails closed rather than allowing unsafe calls.
                if state is None:
                    logger.warning("Invalid circuit breaker state encountered for '%s'; failing closed.", key)
                    db.commit()
                    raise CircuitBreakerOpenError(
                        f"Circuit breaker for '{key}' has invalid state; failing closed.",
                        service_key=key,
                        retry_after_seconds=self._config.recovery_timeout_seconds,
                    )

                if state == CircuitBreakerStatus.CLOSED:
                    db.commit()
                    return "CLOSED"

                next_retry_at = _as_utc(row.next_retry_at)
                if state == CircuitBreakerStatus.OPEN:
                    if next_retry_at is None or now_utc < next_retry_at:
                        remaining = (
                            (next_retry_at - now_utc).total_seconds()
                            if next_retry_at is not None
                            else self._config.recovery_timeout_seconds
                        )
                        db.commit()
                        raise CircuitBreakerOpenError(
                            f"Circuit breaker for '{key}' is OPEN; retry after {max(1, int(remaining))}s.",
                            service_key=key,
                            retry_after_seconds=max(0.0, remaining),
                            next_retry_at=next_retry_at,
                        )

                    # Cooldown expired: atomically claim sole HALF_OPEN recovery probe via CAS.
                    probe_deadline = now_utc + timedelta(
                        seconds=max(1.0, float(self._config.half_open_probe_timeout_seconds))
                    )
                    cas = db.execute(
                        update(CircuitBreakerState)
                        .where(
                            CircuitBreakerState.service_key == key,
                            CircuitBreakerState.state == CircuitBreakerStatus.OPEN,
                            CircuitBreakerState.next_retry_at.is_not(None),
                            CircuitBreakerState.next_retry_at <= now_utc,
                        )
                        .values(
                            state=CircuitBreakerStatus.HALF_OPEN,
                            success_count=0,
                            next_retry_at=probe_deadline,
                            updated_at=now_utc,
                        )
                        .execution_options(synchronize_session=False)
                    )
                    if cas.rowcount != 1:
                        db.rollback()
                        raise CircuitBreakerOpenError(
                            f"Circuit breaker for '{key}' recovery probe already claimed concurrently.",
                            service_key=key,
                            retry_after_seconds=self._config.half_open_probe_timeout_seconds,
                            next_retry_at=probe_deadline,
                        )

                    record_reliability_event(
                        db,
                        owner_id=None,
                        component=self._component,
                        operation=f"circuit:{key}",
                        status="HALF_OPEN",
                        failure_category=FailureCategory.NONE,
                        metadata={"service_key": key, "transition": "OPEN->HALF_OPEN"},
                        commit=False,
                    )
                    db.commit()
                    return "HALF_OPEN_PROBE"

                # State is HALF_OPEN: allow only ONE probe while its lease is valid.
                if next_retry_at is None or now_utc < next_retry_at:
                    remaining = (
                        (next_retry_at - now_utc).total_seconds()
                        if next_retry_at is not None
                        else self._config.half_open_probe_timeout_seconds
                    )
                    db.commit()
                    raise CircuitBreakerOpenError(
                        f"Circuit breaker for '{key}' is HALF_OPEN with an active recovery probe.",
                        service_key=key,
                        retry_after_seconds=max(0.0, remaining),
                        next_retry_at=next_retry_at,
                    )

                # Probe lease expired (crashed worker): atomically claim recovery probe slot.
                new_deadline = now_utc + timedelta(
                    seconds=max(1.0, float(self._config.half_open_probe_timeout_seconds))
                )
                reclaim = db.execute(
                    update(CircuitBreakerState)
                    .where(
                        CircuitBreakerState.service_key == key,
                        CircuitBreakerState.state == CircuitBreakerStatus.HALF_OPEN,
                        CircuitBreakerState.next_retry_at.is_not(None),
                        CircuitBreakerState.next_retry_at <= now_utc,
                    )
                    .values(
                        next_retry_at=new_deadline,
                        updated_at=now_utc,
                    )
                    .execution_options(synchronize_session=False)
                )
                if reclaim.rowcount != 1:
                    db.rollback()
                    raise CircuitBreakerOpenError(
                        f"Circuit breaker for '{key}' stale recovery probe claimed concurrently.",
                        service_key=key,
                        retry_after_seconds=self._config.half_open_probe_timeout_seconds,
                    )
                db.commit()
                return "HALF_OPEN_PROBE"
        except CircuitBreakerOpenError:
            raise
        except (SQLAlchemyError, LookupError, ValueError) as exc:
            logger.warning("Circuit breaker DB check failed for '%s': %s", key, type(exc).__name__)
            raise CircuitBreakerOpenError(
                f"Circuit breaker storage unavailable for '{key}'; failing closed.",
                service_key=key,
                retry_after_seconds=self._config.recovery_timeout_seconds,
            ) from exc

    def record_success(self, service_key: str) -> CircuitBreakerState:
        """Record successful dependency call; close circuit if recovery threshold is met."""
        key = self._normalize_service_key(service_key)
        now_utc = _as_utc(self._now_fn()) or _now_utc()

        try:
            with self._session_factory() as db:
                row = self._get_or_create_row(db, key, for_update=True)
                state = self._coerce_status(row.state)
                if state == CircuitBreakerStatus.HALF_OPEN:
                    row.success_count = int(row.success_count or 0) + 1
                    row.updated_at = now_utc
                    if row.success_count >= max(1, int(self._config.success_threshold)):
                        row.state = CircuitBreakerStatus.CLOSED
                        row.failure_count = 0
                        row.success_count = 0
                        row.last_error_code = None
                        row.opened_at = None
                        row.next_retry_at = None
                        record_reliability_event(
                            db,
                            owner_id=None,
                            component=self._component,
                            operation=f"circuit:{key}",
                            status="CLOSED",
                            failure_category=FailureCategory.NONE,
                            metadata={"service_key": key, "transition": "HALF_OPEN->CLOSED"},
                            commit=False,
                        )
                elif state == CircuitBreakerStatus.CLOSED and (row.failure_count or 0) > 0:
                    row.failure_count = 0
                    row.last_error_code = None
                    row.updated_at = now_utc

                db.commit()
                db.refresh(row)
                return row
        except SQLAlchemyError as exc:
            logger.warning("Circuit breaker record_success DB error for '%s': %s", key, type(exc).__name__)
            raise CircuitBreakerOpenError(
                f"Failed updating circuit breaker state after call to '{key}'.",
                service_key=key,
            ) from exc

    def record_failure(
        self,
        service_key: str,
        *,
        error_code: str,
        transient: bool = True,
    ) -> CircuitBreakerState:
        """Record failure; only qualifying transient failures increment counters or trip OPEN."""
        key = self._normalize_service_key(service_key)
        now_utc = _as_utc(self._now_fn()) or _now_utc()
        safe_code = sanitize_reliability_text(error_code)[:64] or "TRANSIENT_FAILURE"

        try:
            with self._session_factory() as db:
                row = self._get_or_create_row(db, key, for_update=True)
                if not transient:
                    db.commit()
                    db.refresh(row)
                    return row

                state = self._coerce_status(row.state)
                row.failure_count = int(row.failure_count or 0) + 1
                row.last_error_code = safe_code
                row.last_failure_at = now_utc
                row.updated_at = now_utc

                if state == CircuitBreakerStatus.HALF_OPEN:
                    next_retry = now_utc + timedelta(seconds=float(self._config.recovery_timeout_seconds))
                    row.state = CircuitBreakerStatus.OPEN
                    row.success_count = 0
                    row.opened_at = now_utc
                    row.next_retry_at = next_retry
                    record_reliability_event(
                        db,
                        owner_id=None,
                        component=self._component,
                        operation=f"circuit:{key}",
                        status="OPEN",
                        error_code=safe_code,
                        failure_category=FailureCategory.CIRCUIT_OPEN,
                        metadata={
                            "service_key": key,
                            "transition": "HALF_OPEN->OPEN",
                            "failure_count": row.failure_count,
                        },
                        commit=False,
                    )
                    record_reliability_alert(
                        db,
                        owner_id=None,
                        alert_type="CIRCUIT_REOPENED",
                        severity=ReliabilityAlertSeverity.CRITICAL,
                        component=self._component,
                        title=f"Circuit breaker re-opened for '{key}'",
                        message=f"Half-open recovery probe failed with {safe_code}; circuit re-opened.",
                        commit=False,
                    )
                elif (
                    state == CircuitBreakerStatus.CLOSED
                    and row.failure_count >= max(1, int(self._config.failure_threshold))
                ):
                    next_retry = now_utc + timedelta(seconds=float(self._config.recovery_timeout_seconds))
                    row.state = CircuitBreakerStatus.OPEN
                    row.success_count = 0
                    row.opened_at = now_utc
                    row.next_retry_at = next_retry
                    record_reliability_event(
                        db,
                        owner_id=None,
                        component=self._component,
                        operation=f"circuit:{key}",
                        status="OPEN",
                        error_code=safe_code,
                        failure_category=FailureCategory.CIRCUIT_OPEN,
                        metadata={
                            "service_key": key,
                            "transition": "CLOSED->OPEN",
                            "failure_count": row.failure_count,
                        },
                        commit=False,
                    )
                    record_reliability_alert(
                        db,
                        owner_id=None,
                        alert_type="CIRCUIT_OPEN",
                        severity=ReliabilityAlertSeverity.WARNING,
                        component=self._component,
                        title=f"Circuit breaker opened for '{key}'",
                        message=(
                            f"Service '{key}' reached {row.failure_count} transient failure(s) "
                            f"(last: {safe_code}) and will pause calls until {next_retry.isoformat()}."
                        ),
                        commit=False,
                    )

                db.commit()
                db.refresh(row)
                return row
        except SQLAlchemyError as exc:
            logger.warning("Circuit breaker record_failure DB error for '%s': %s", key, type(exc).__name__)
            raise CircuitBreakerOpenError(
                f"Failed recording failure state for circuit '{key}'; failing closed.",
                service_key=key,
            ) from exc

    def call(
        self,
        service_key: str,
        fn: Callable[[], _T],
        *,
        classify_error: Callable[[Exception], tuple[str, bool]] | None = None,
    ) -> _T:
        """Execute `fn` guarded by persistent circuit breaker state."""
        self.before_call(service_key)
        try:
            result = fn()
        except Exception as exc:
            if classify_error is not None:
                code, transient = classify_error(exc)
            else:
                code = getattr(exc, "error_code", type(exc).__name__)
                transient = bool(getattr(exc, "retryable", True))
            self.record_failure(service_key, error_code=code, transient=transient)
            raise
        self.record_success(service_key)
        return result


def build_configured_llm_provider(settings: Settings):
    """Build LLM provider wired to persistent CircuitBreakerService & sanitized telemetry."""
    from ai_engine.evaluation.cost_estimator import estimate_llm_cost
    from ai_engine.planner.llm_provider import LLMRetryPolicy, build_llm_provider

    cb = CircuitBreakerService(
        get_session_factory(),
        component=ReliabilityComponent.LLM,
    )

    def _telemetry_hook(ev: dict) -> None:
        p_tok = ev.get("prompt_tokens")
        c_tok = ev.get("completion_tokens")
        u_src = ev.get("usage_source")
        cost_est = estimate_llm_cost(
            provider=settings.llm_provider,
            model_name=settings.llm_model,
            prompt_tokens=p_tok if isinstance(p_tok, int) else None,
            completion_tokens=c_tok if isinstance(c_tok, int) else None,
            usage_source=str(u_src) if u_src else None,
        )
        record_event_with_factory(
            get_session_factory(),
            owner_id=None,
            component=ReliabilityComponent.LLM,
            operation=str(ev.get("operation", "llm_call")),
            status=str(ev.get("status", "UNKNOWN")),
            error_code=ev.get("error_code"),
            failure_category=classify_failure_category(error_code=ev.get("error_code")),
            retry_attempt=int(ev.get("retry_attempt", 0)),
            duration_ms=float(ev.get("duration_ms", 0.0)),
            prompt_tokens=p_tok if isinstance(p_tok, int) else None,
            completion_tokens=c_tok if isinstance(c_tok, int) else None,
            total_tokens=ev.get("total_tokens") if isinstance(ev.get("total_tokens"), int) else None,
            usage_source=str(u_src) if u_src else None,
            estimated_cost_usd=cost_est.estimated_cost_usd,
            pricing_version=cost_est.pricing_version,
            metadata=ev.get("metadata") if isinstance(ev.get("metadata"), dict) else None,
        )

    return build_llm_provider(
        provider=settings.llm_provider,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model_name=settings.llm_model,
        retry_policy=LLMRetryPolicy(
            total_deadline_seconds=max(5.0, float(settings.llm_timeout_seconds) * 1.5),
        ),
        circuit_breaker=cb,
        telemetry_hook=_telemetry_hook,
    )


__all__ = [
    "CircuitBreakerConfig",
    "CircuitBreakerOpenError",
    "CircuitBreakerService",
    "build_configured_llm_provider",
]
