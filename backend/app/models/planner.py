"""SQLAlchemy ORM models for persistent Intelligent Planner sessions."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    Float,
    ForeignKey,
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
from app.models.enums import PlanStatus, PlanValidationStatus, TaskPriority

if TYPE_CHECKING:
    from app.models.project import Project
    from app.models.research import ResearchReport
    from app.models.task import Task
    from app.models.user import User


class PlanningSession(Base, TimestampMixin):
    """Persisted AI/fallback planning session owned by an authenticated user."""

    __tablename__ = "planning_sessions"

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
    approved_project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("projects.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    research_report_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("research_reports.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    constraints: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_tech_stack: Mapped[str | None] = mapped_column(String(255), nullable=True)
    max_tasks: Mapped[int] = mapped_column(Integer, nullable=False)

    plan_title: Mapped[str] = mapped_column(String(200), nullable=False)
    plan_summary: Mapped[str] = mapped_column(Text, nullable=False)
    objective: Mapped[str] = mapped_column(Text, nullable=False)
    goal_analysis_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    risks_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    assumptions_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    validation_warnings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False)

    generation_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_fallback: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    fallback_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    status: Mapped[PlanStatus] = mapped_column(
        Enum(
            PlanStatus,
            name="plan_status",
            native_enum=False,
            length=24,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        default=PlanStatus.DRAFT,
        server_default=text("'DRAFT'"),
        index=True,
        nullable=False,
    )
    validation_status: Mapped[PlanValidationStatus] = mapped_column(
        Enum(
            PlanValidationStatus,
            name="plan_validation_status",
            native_enum=False,
            length=24,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        default=PlanValidationStatus.VALID,
        server_default=text("'VALID'"),
        nullable=False,
    )
    total_estimated_hours: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        server_default=text("0"),
        nullable=False,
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
    rejection_reason: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="planning_sessions",
    )
    approved_project: Mapped["Project | None"] = relationship()
    research_report: Mapped["ResearchReport | None"] = relationship(
        back_populates="planning_sessions",
    )
    milestones: Mapped[list["PlanningMilestone"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="PlanningMilestone.sequence_order",
    )
    tasks: Mapped[list["PlanningTask"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="PlanningTask.execution_order",
    )
    dependencies: Mapped[list["PlanningTaskDependency"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
    )


class PlanningMilestone(Base):
    """Milestone grouping within a planning session."""

    __tablename__ = "planning_milestones"
    __table_args__ = (
        UniqueConstraint("session_id", "milestone_key", name="uq_planning_milestones_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    milestone_key: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    sequence_order: Mapped[int] = mapped_column(Integer, nullable=False)

    session: Mapped["PlanningSession"] = relationship(back_populates="milestones")
    tasks: Mapped[list["PlanningTask"]] = relationship(back_populates="milestone")


class PlanningTask(Base):
    """Decomposed task generated by the Planner Agent prior to approval."""

    __tablename__ = "planning_tasks"
    __table_args__ = (
        UniqueConstraint("session_id", "temp_id", name="uq_planning_tasks_temp_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    milestone_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_milestones.id", ondelete="SET NULL"),
        nullable=True,
    )
    approved_task_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("tasks.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    temp_id: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    priority: Mapped[TaskPriority] = mapped_column(
        Enum(
            TaskPriority,
            name="planning_task_priority",
            native_enum=False,
            length=16,
            values_callable=lambda enum_cls: [member.value for member in enum_cls],
        ),
        default=TaskPriority.MEDIUM,
        nullable=False,
    )
    estimated_hours: Mapped[float] = mapped_column(Float, nullable=False)
    execution_order: Mapped[int] = mapped_column(Integer, nullable=False)
    requires_human_approval: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    subtasks_json: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False)

    session: Mapped["PlanningSession"] = relationship(back_populates="tasks")
    milestone: Mapped["PlanningMilestone | None"] = relationship(back_populates="tasks")
    approved_task: Mapped["Task | None"] = relationship()


class PlanningTaskDependency(Base):
    """Directed dependency edge: `task_id` depends on `depends_on_task_id`."""

    __tablename__ = "planning_task_dependencies"
    __table_args__ = (
        UniqueConstraint(
            "task_id",
            "depends_on_task_id",
            name="uq_planning_task_deps_edge",
        ),
        CheckConstraint(
            "task_id <> depends_on_task_id",
            name="no_self_dependency",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_tasks.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    depends_on_task_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_tasks.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )

    session: Mapped["PlanningSession"] = relationship(back_populates="dependencies")
