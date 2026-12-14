"""SQLAlchemy ORM models for Phase 6B Execution Agent persistence."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import ExecutionStatus

if TYPE_CHECKING:
    from app.models.planner import PlanningSession
    from app.models.project import Project
    from app.models.task import Task
    from app.models.user import User


def _execution_status_enum() -> Enum:
    return Enum(
        ExecutionStatus,
        name="execution_status",
        native_enum=False,
        length=24,
        values_callable=lambda enum_cls: [member.value for member in enum_cls],
    )


class ExecutionSession(Base, TimestampMixin):
    """Top-level persistent execution run for an approved plan or authorized project tasks."""

    __tablename__ = "execution_sessions"
    __table_args__ = (
        Index(
            "ix_execution_sessions_active_plan_unique",
            "owner_id",
            "planning_session_id",
            unique=True,
            sqlite_where=text(
                "planning_session_id IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
            postgresql_where=text(
                "planning_session_id IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
        ),
        Index(
            "ix_execution_sessions_active_task_unique",
            "owner_id",
            "task_id",
            unique=True,
            sqlite_where=text(
                "task_id IS NOT NULL AND planning_session_id IS NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
            postgresql_where=text(
                "task_id IS NOT NULL AND planning_session_id IS NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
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
    project_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    planning_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_sessions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )

    status: Mapped[ExecutionStatus] = mapped_column(
        _execution_status_enum(),
        default=ExecutionStatus.QUEUED,
        server_default=text("'QUEUED'"),
        index=True,
        nullable=False,
    )
    granted_permissions_json: Mapped[list[str]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    human_approved: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    approved_spec_hash: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    approval_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )

    retry_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    max_retries: Mapped[int] = mapped_column(
        Integer,
        default=3,
        server_default=text("3"),
        nullable=False,
    )
    total_tasks: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    completed_tasks: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )

    task_specs_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    encrypted_task_specs: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    structured_output_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )
    error_code: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    duration_ms: Mapped[float | None] = mapped_column(
        Float,
        nullable=True,
    )
    claim_id: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        index=True,
        nullable=True,
    )

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="execution_sessions",
    )
    project: Mapped["Project"] = relationship()
    planning_session: Mapped["PlanningSession | None"] = relationship()
    task: Mapped["Task | None"] = relationship()

    attempts: Mapped[list["ExecutionTaskAttempt"]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
        order_by="ExecutionTaskAttempt.attempt_number, ExecutionTaskAttempt.execution_order",
    )
    events: Mapped[list["ExecutionEvent"]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
        order_by="ExecutionEvent.sequence_no",
    )
    tool_records: Mapped[list["ToolExecutionRecord"]] = relationship(
        back_populates="execution",
        cascade="all, delete-orphan",
        order_by="ToolExecutionRecord.created_at",
    )


class ExecutionTaskAttempt(Base, TimestampMixin):
    """Per-task attempt record produced during an ExecutionSession run or retry."""

    __tablename__ = "execution_task_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    task_title: Mapped[str] = mapped_column(String(200), nullable=False)
    attempt_number: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    execution_order: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[ExecutionStatus] = mapped_column(
        _execution_status_enum(),
        default=ExecutionStatus.QUEUED,
        server_default=text("'QUEUED'"),
        index=True,
        nullable=False,
    )
    tool_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    tool_input_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    tool_output_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    structured_output_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    execution: Mapped["ExecutionSession"] = relationship(back_populates="attempts")
    task: Mapped["Task | None"] = relationship()


class ExecutionEvent(Base):
    """Append-only structured lifecycle and log event inside an ExecutionSession."""

    __tablename__ = "execution_events"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution_task_attempts.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    sequence_no: Mapped[int] = mapped_column(Integer, nullable=False)
    level: Mapped[str] = mapped_column(String(16), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    execution: Mapped["ExecutionSession"] = relationship(back_populates="events")


class ToolExecutionRecord(Base):
    """Audit record for every safe tool invocation inside an ExecutionSession."""

    __tablename__ = "tool_execution_records"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    attempt_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution_task_attempts.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    tool_name: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    permission: Mapped[str] = mapped_column(String(32), nullable=False)
    requires_approval: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    human_approved: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    success: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    arguments_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    output_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        server_default=text("0"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    execution: Mapped["ExecutionSession"] = relationship(back_populates="tool_records")
