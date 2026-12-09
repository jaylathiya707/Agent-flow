"""SQLAlchemy ORM models for Phase 10 Human-in-the-Loop governance & audit."""

import re
from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum as SqlEnum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, utc_now
from app.models.enums import (
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    GovernanceNotificationType,
    RiskLevel,
)

if TYPE_CHECKING:
    from app.models.user import User
    from app.models.workflow import WorkflowRun


_NOTIFICATION_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-+/=]+"),
    re.compile(r"(?i)((?:api[_-]?key|token|secret|password|authorization)\s*[=:]\s*)([^\s,;'\"]+)"),
    re.compile(r"(?i)([?&](?:api_key|apikey|token|secret|password|key|access_token)=)([^&\s]+)"),
    re.compile(r"\b(?:sk|pk|ghp|gho|xoxb|xoxp|AIza)[A-Za-z0-9_\-]{10,}\b"),
)


def sanitize_governance_text(value: str | None) -> str:
    """Scrub secret patterns from notification text without altering normal prose."""
    if not value:
        return ""
    cleaned = str(value)
    for idx, pattern in enumerate(_NOTIFICATION_SECRET_PATTERNS):
        if idx == 3:
            cleaned = pattern.sub("[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
    return cleaned


def _enum_type(enum_cls: type[Any], *, name: str, length: int = 32) -> SqlEnum:
    return SqlEnum(
        enum_cls,
        name=name,
        native_enum=False,
        length=length,
        values_callable=lambda cls: [member.value for member in cls],
    )


class ApprovalPolicy(Base, TimestampMixin):
    """Per-user or system-default governance policy with mandatory safety floors."""

    __tablename__ = "approval_policies"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "scope_type",
            "scope_key",
            name="uq_approval_policies_owner_scope",
        ),
        Index(
            "ix_approval_policies_system_scope_unique",
            "scope_type",
            "scope_key",
            unique=True,
            sqlite_where=text("owner_id IS NULL"),
            postgresql_where=text("owner_id IS NULL"),
        ),
        Index(
            "ix_approval_policies_owner_scope_enabled",
            "owner_id",
            "scope_type",
            "scope_key",
            "enabled",
        ),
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
    scope_type: Mapped[str] = mapped_column(
        String(32),
        default="GLOBAL",
        server_default=text("'GLOBAL'"),
        nullable=False,
    )
    scope_key: Mapped[str] = mapped_column(
        String(120),
        default="DEFAULT",
        server_default=text("'DEFAULT'"),
        nullable=False,
    )
    auto_approve_max_risk: Mapped[RiskLevel] = mapped_column(
        _enum_type(RiskLevel, name="risk_level", length=16),
        default=RiskLevel.LOW,
        server_default=text("'LOW'"),
        nullable=False,
    )
    require_comment_on_reject: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    require_comment_on_critical_approve: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    default_ttl_seconds: Mapped[int] = mapped_column(
        Integer,
        default=3600,
        server_default=text("3600"),
        nullable=False,
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    policy_version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )

    owner: Mapped["User | None"] = relationship(
        foreign_keys=[owner_id],
        back_populates="approval_policies",
    )
    approval_requests: Mapped[list["ApprovalRequest"]] = relationship(
        back_populates="policy",
    )


class ApprovalRequest(Base, TimestampMixin):
    """Centralized Phase 10 Human-in-the-Loop approval request record."""

    __tablename__ = "approval_requests"
    __table_args__ = (
        Index("ix_approval_requests_owner_status", "owner_id", "status"),
        Index("ix_approval_requests_owner_risk", "owner_id", "risk_level"),
        Index("ix_approval_requests_entity", "entity_type", "entity_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    entity_type: Mapped[ApprovalEntityType] = mapped_column(
        _enum_type(ApprovalEntityType, name="approval_entity_type", length=32),
        nullable=False,
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )
    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflow_runs.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    status: Mapped[ApprovalStatus] = mapped_column(
        _enum_type(ApprovalStatus, name="approval_status", length=24),
        default=ApprovalStatus.PENDING,
        server_default=text("'PENDING'"),
        index=True,
        nullable=False,
    )
    risk_level: Mapped[RiskLevel] = mapped_column(
        _enum_type(RiskLevel, name="risk_level", length=16),
        index=True,
        nullable=False,
    )
    risk_score: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    risk_factors_json: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    policy_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("approval_policies.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    policy_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    requested_by_agent: Mapped[str] = mapped_column(
        String(64),
        default="user",
        server_default=text("'user'"),
        nullable=False,
    )
    action_spec_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    redacted_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        index=True,
        nullable=True,
    )
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    decision_comment: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    consumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="approval_requests",
    )
    decided_by_user: Mapped["User | None"] = relationship(
        foreign_keys=[decided_by_user_id],
    )
    workflow_run: Mapped["WorkflowRun | None"] = relationship()
    policy: Mapped["ApprovalPolicy | None"] = relationship(
        back_populates="approval_requests",
    )
    audit_logs: Mapped[list["ApprovalAuditLog"]] = relationship(
        back_populates="approval_request",
    )
    notifications: Mapped[list["GovernanceNotification"]] = relationship(
        back_populates="approval_request",
        cascade="all, delete-orphan",
    )


class ApprovalAuditLog(Base):
    """Immutable append-only Phase 10 approval audit log record."""

    __tablename__ = "approval_audit_logs"
    __table_args__ = (
        Index("ix_approval_audit_logs_owner_created", "owner_id", "created_at"),
        Index("ix_approval_audit_logs_entity", "entity_type", "entity_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("approval_requests.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    entity_type: Mapped[ApprovalEntityType] = mapped_column(
        _enum_type(ApprovalEntityType, name="approval_entity_type", length=32),
        nullable=False,
    )
    entity_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        nullable=False,
    )
    event_type: Mapped[ApprovalAuditEventType] = mapped_column(
        _enum_type(ApprovalAuditEventType, name="approval_audit_event_type", length=32),
        index=True,
        nullable=False,
    )
    risk_level: Mapped[RiskLevel] = mapped_column(
        _enum_type(RiskLevel, name="risk_level", length=16),
        nullable=False,
    )
    action_spec_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    requested_by_agent: Mapped[str] = mapped_column(
        String(64),
        default="user",
        server_default=text("'user'"),
        nullable=False,
    )
    decided_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    decision_comment: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    details_json: Mapped[dict[str, Any]] = mapped_column(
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

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="approval_audit_logs",
    )
    decided_by_user: Mapped["User | None"] = relationship(
        foreign_keys=[decided_by_user_id],
    )
    approval_request: Mapped["ApprovalRequest | None"] = relationship(
        back_populates="audit_logs",
    )


class GovernanceNotification(Base):
    """Persistent secret-free governance notification feed entry."""

    __tablename__ = "governance_notifications"
    __table_args__ = (
        Index(
            "ix_governance_notifications_owner_unread_created",
            "owner_id",
            "is_read",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("approval_requests.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    notification_type: Mapped[GovernanceNotificationType] = mapped_column(
        _enum_type(GovernanceNotificationType, name="governance_notification_type", length=32),
        index=True,
        nullable=False,
    )
    severity: Mapped[str] = mapped_column(
        String(24),
        default="INFO",
        server_default=text("'INFO'"),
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
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        index=True,
        nullable=False,
    )
    read_at: Mapped[datetime | None] = mapped_column(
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

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="governance_notifications",
    )
    approval_request: Mapped["ApprovalRequest | None"] = relationship(
        back_populates="notifications",
    )

    @validates("title", "message")
    def _validate_secret_free_text(self, key: str, value: str) -> str:
        sanitized = sanitize_governance_text(value)
        if key == "title":
            return sanitized[:200]
        return sanitized


__all__ = [
    "ApprovalAuditLog",
    "ApprovalPolicy",
    "ApprovalRequest",
    "GovernanceNotification",
    "sanitize_governance_text",
]
