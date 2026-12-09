"""SQLAlchemy ORM models for Phase 7 LangGraph Workflow persistence and checkpoints."""

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin
from app.models.enums import WorkflowStatus

if TYPE_CHECKING:
    from app.models.execution import ExecutionSession
    from app.models.planner import PlanningSession
    from app.models.project import Project
    from app.models.research import ResearchReport
    from app.models.user import User


class WorkflowRun(Base, TimestampMixin):
    """Persistent owner-scoped LangGraph multi-agent orchestration run."""

    __tablename__ = "workflow_runs"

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
    research_report_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_reports.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    planning_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_sessions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    execution_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution_sessions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    approved_project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )

    original_goal: Mapped[str] = mapped_column(Text, nullable=False)
    constraints: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_tech_stack: Mapped[str | None] = mapped_column(String(255), nullable=True)
    max_tasks: Mapped[int] = mapped_column(Integer, default=10, server_default=text("10"), nullable=False)
    granted_permissions_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    task_overrides_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    encrypted_task_overrides: Mapped[str | None] = mapped_column(Text, nullable=True)

    current_stage: Mapped[str] = mapped_column(
        String(64),
        default="INPUT_VALIDATION",
        server_default=text("'INPUT_VALIDATION'"),
        nullable=False,
    )
    workflow_status: Mapped[WorkflowStatus] = mapped_column(
        Enum(
            WorkflowStatus,
            name="workflow_status",
            native_enum=False,
            length=24,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        default=WorkflowStatus.PENDING,
        server_default=text("'PENDING'"),
        index=True,
        nullable=False,
    )

    human_approval_required: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )
    approval_decision: Mapped[str | None] = mapped_column(String(32), nullable=True)
    approved_spec_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tool_approval_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approval_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    claim_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    claim_acquired_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    claim_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        index=True,
        nullable=True,
    )
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"), nullable=False)
    max_retries: Mapped[int] = mapped_column(Integer, default=2, server_default=text("2"), nullable=False)

    messages_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    errors_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    stage_history_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    research_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    plan_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    execution_summary_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    final_result_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="workflow_runs",
    )
    research_report: Mapped["ResearchReport | None"] = relationship()
    planning_session: Mapped["PlanningSession | None"] = relationship()
    execution_session: Mapped["ExecutionSession | None"] = relationship()
    approved_project: Mapped["Project | None"] = relationship()
    checkpoints: Mapped[list["WorkflowCheckpoint"]] = relationship(
        back_populates="workflow_run",
        cascade="all, delete-orphan",
        order_by="WorkflowCheckpoint.created_at",
    )


class WorkflowCheckpoint(Base):
    """SQLAlchemy-persisted LangGraph checkpoint snapshot bound to a WorkflowRun."""

    __tablename__ = "workflow_checkpoints"
    __table_args__ = (
        UniqueConstraint(
            "thread_id",
            "checkpoint_ns",
            "checkpoint_id",
            name="uq_workflow_checkpoints_thread_ns_id",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    workflow_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflow_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    thread_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    checkpoint_ns: Mapped[str] = mapped_column(String(128), default="", nullable=False)
    checkpoint_id: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    parent_checkpoint_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    checkpoint_type: Mapped[str] = mapped_column(String(64), nullable=False)
    checkpoint_b64: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_type: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_b64: Mapped[str] = mapped_column(Text, nullable=False)
    writes_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )

    workflow_run: Mapped["WorkflowRun"] = relationship(back_populates="checkpoints")
