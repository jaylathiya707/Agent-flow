"""SQLAlchemy ORM models for Phase 9 External Tool Integration & Audit Trail."""

from datetime import datetime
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
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ExternalToolExecutionStatus

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.user import User
    from app.models.workflow import WorkflowRun


class ExternalToolConfig(Base, TimestampMixin):
    """Per-user enable/disable state for registered external tools."""

    __tablename__ = "external_tool_configs"
    __table_args__ = (
        UniqueConstraint("owner_id", "tool_id", name="uq_external_tool_configs_owner_tool"),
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
    tool_id: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    owner: Mapped["User"] = relationship(back_populates="external_tool_configs")


class ExternalToolExecution(Base, TimestampMixin):
    """Persistent audit & HITL approval record for Phase 9 external tool invocations."""

    __tablename__ = "external_tool_executions"
    __table_args__ = (
        Index(
            "uq_external_tool_executions_owner_tool_idempotency",
            "owner_id",
            "tool_id",
            "idempotency_key",
            unique=True,
            sqlite_where=text("idempotency_key IS NOT NULL"),
            postgresql_where=text("idempotency_key IS NOT NULL"),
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
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflow_runs.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    tool_id: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    tool_name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    permission_level: Mapped[str] = mapped_column(String(32), nullable=False)
    requires_approval: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    status: Mapped[ExternalToolExecutionStatus] = mapped_column(
        SqlEnum(
            ExternalToolExecutionStatus,
            name="external_tool_execution_status",
            native_enum=False,
            length=24,
        ),
        default=ExternalToolExecutionStatus.PENDING,
        server_default=text("'PENDING'"),
        index=True,
        nullable=False,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    requested_by_agent: Mapped[str] = mapped_column(
        String(64),
        default="user",
        server_default=text("'user'"),
        nullable=False,
    )
    granted_permissions_json: Mapped[list[str]] = mapped_column(
        JSON,
        default=list,
        nullable=False,
    )
    arguments_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    encrypted_arguments: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_live_data: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    attempts_made: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    duration_ms: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        server_default=text("0"),
        nullable=False,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    approval_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approval_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="external_tool_executions",
    )
    project: Mapped["Project | None"] = relationship()
    workflow_run: Mapped["WorkflowRun | None"] = relationship()


__all__ = [
    "ExternalToolConfig",
    "ExternalToolExecution",
]
