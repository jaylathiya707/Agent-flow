"""SQLAlchemy ORM models for Phase 11 Reliability & Monitoring telemetry."""

from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
import re
import sys
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SqlEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.orchestration.secret_crypto import is_encrypted_envelope  # noqa: E402
from ai_engine.tools.schemas import redact_sensitive_data, redact_sensitive_text  # noqa: E402
from app.db.base import Base, utc_now
from app.models.enums import (
    CircuitBreakerStatus,
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
)
from app.models.governance import sanitize_governance_text

if TYPE_CHECKING:
    from app.models.user import User

_DSN_CREDENTIAL_RE = re.compile(
    r"([a-z][a-z0-9+.-]*://[^:\s/@]+:)([^@\s]+)(@)",
    re.IGNORECASE,
)
_ENCRYPTED_TOKEN_RE = re.compile(r"AES256GCM:v1:[A-Za-z0-9_\-=]+")
_BLOCKED_TELEMETRY_KEYS: frozenset[str] = frozenset(
    {
        "password",
        "password_hash",
        "passwd",
        "api_key",
        "apikey",
        "api-key",
        "secret",
        "secret_key",
        "token",
        "access_token",
        "refresh_token",
        "authorization",
        "proxy-authorization",
        "cookie",
        "set-cookie",
        "encrypted_arguments",
        "encrypted_task_specs",
        "encrypted_task_overrides",
        "raw_arguments",
        "raw_headers",
        "plaintext_specs",
        "jwt_secret_key",
        "workflow_encryption_key",
        "database_url",
    }
)


def sanitize_reliability_text(value: str | None) -> str:
    """Scrub secret patterns, DSN passwords, and ciphertext envelopes from telemetry text."""
    if not value:
        return ""
    cleaned = str(value)
    if is_encrypted_envelope(cleaned):
        return "[REDACTED]"
    cleaned = _ENCRYPTED_TOKEN_RE.sub("[REDACTED]", cleaned)
    cleaned = _DSN_CREDENTIAL_RE.sub(r"\1[REDACTED]\3", cleaned)
    cleaned = sanitize_governance_text(redact_sensitive_text(cleaned))
    return cleaned


def sanitize_reliability_metadata(value: Any) -> Any:
    """Recursively sanitize telemetry metadata dicts and lists at the persistence boundary."""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for raw_key, raw_val in value.items():
            key_str = str(raw_key)
            if key_str.strip().lower() in _BLOCKED_TELEMETRY_KEYS:
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = sanitize_reliability_metadata(raw_val)
        redacted = redact_sensitive_data(cleaned)
        return redacted if isinstance(redacted, dict) else {}
    if isinstance(value, (list, tuple)):
        return [sanitize_reliability_metadata(item) for item in value]
    if isinstance(value, str):
        return sanitize_reliability_text(value)
    return value


def _enum_type(enum_cls: type[Any], *, name: str, length: int = 32) -> SqlEnum:
    return SqlEnum(
        enum_cls,
        name=name,
        native_enum=False,
        length=length,
        values_callable=lambda cls: [member.value for member in cls],
    )


class ReliabilityMetricEvent(Base):
    """Sanitized operational latency, status, retry, and failure telemetry event."""

    __tablename__ = "reliability_metric_events"
    __table_args__ = (
        Index("ix_reliability_metric_events_owner_component_created", "owner_id", "component", "created_at"),
        Index("ix_reliability_metric_events_owner_status_created", "owner_id", "status", "created_at"),
        Index("ix_reliability_metric_events_error_created", "error_code", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    correlation_id: Mapped[str | None] = mapped_column(
        String(64),
        index=True,
        nullable=True,
    )
    component: Mapped[ReliabilityComponent] = mapped_column(
        _enum_type(ReliabilityComponent, name="reliability_component", length=32),
        index=True,
        nullable=False,
    )
    operation: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
    )
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        index=True,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(24),
        index=True,
        nullable=False,
    )
    error_code: Mapped[str | None] = mapped_column(
        String(64),
        index=True,
        nullable=True,
    )
    failure_category: Mapped[FailureCategory | None] = mapped_column(
        _enum_type(FailureCategory, name="failure_category", length=32),
        nullable=True,
    )
    retry_attempt: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    duration_ms: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        server_default=text("0"),
        nullable=False,
    )
    prompt_tokens: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    completion_tokens: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    total_tokens: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    usage_source: Mapped[str | None] = mapped_column(
        String(24),
        nullable=True,
    )
    estimated_cost_usd: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    pricing_version: Mapped[str | None] = mapped_column(
        String(48),
        nullable=True,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        index=True,
        nullable=False,
    )

    owner: Mapped["User | None"] = relationship(
        foreign_keys=[owner_id],
        back_populates="reliability_metric_events",
    )

    @validates("metadata_json")
    def _validate_metadata(self, _key: str, value: Any) -> dict[str, Any]:
        cleaned = sanitize_reliability_metadata(value or {})
        return cleaned if isinstance(cleaned, dict) else {}

    @validates("error_code", "operation", "correlation_id")
    def _validate_strings(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        return sanitize_reliability_text(value)


class CircuitBreakerState(Base):
    """Persistent dependency circuit-breaker state shared safely across restarts."""

    __tablename__ = "circuit_breaker_states"

    service_key: Mapped[str] = mapped_column(
        String(100),
        primary_key=True,
    )
    state: Mapped[CircuitBreakerStatus] = mapped_column(
        _enum_type(CircuitBreakerStatus, name="circuit_breaker_status", length=16),
        default=CircuitBreakerStatus.CLOSED,
        server_default=text("'CLOSED'"),
        index=True,
        nullable=False,
    )
    failure_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    success_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    last_error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    last_failure_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    opened_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        index=True,
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    @validates("last_error_code", "service_key")
    def _validate_strings(self, _key: str, value: str | None) -> str | None:
        if value is None:
            return None
        return sanitize_reliability_text(value)


class ReliabilityAlert(Base):
    """Sanitized owner-scoped or system-wide reliability anomaly alert."""

    __tablename__ = "reliability_alerts"
    __table_args__ = (
        Index("ix_reliability_alerts_owner_ack_created", "owner_id", "is_acknowledged", "created_at"),
        Index("ix_reliability_alerts_owner_severity_created", "owner_id", "severity", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    alert_type: Mapped[str] = mapped_column(
        String(48),
        index=True,
        nullable=False,
    )
    severity: Mapped[ReliabilityAlertSeverity] = mapped_column(
        _enum_type(ReliabilityAlertSeverity, name="reliability_alert_severity", length=16),
        default=ReliabilityAlertSeverity.WARNING,
        server_default=text("'WARNING'"),
        nullable=False,
    )
    component: Mapped[ReliabilityComponent] = mapped_column(
        _enum_type(ReliabilityComponent, name="reliability_component", length=32),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(
        String(200),
        nullable=False,
    )
    message: Mapped[str] = mapped_column(
        Text,
        nullable=False,
    )
    is_acknowledged: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        index=True,
        nullable=False,
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        index=True,
        nullable=False,
    )

    owner: Mapped["User | None"] = relationship(
        foreign_keys=[owner_id],
        back_populates="reliability_alerts",
    )

    @validates("title", "message")
    def _validate_text(self, key: str, value: str) -> str:
        scrubbed = sanitize_reliability_text(value)
        if key == "title":
            return scrubbed[:200]
        return scrubbed


__all__ = [
    "CircuitBreakerState",
    "ReliabilityAlert",
    "ReliabilityMetricEvent",
    "sanitize_reliability_metadata",
    "sanitize_reliability_text",
]
