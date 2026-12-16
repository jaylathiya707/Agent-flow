"""User SQLAlchemy ORM model with Argon2 password hash and refresh session relationship."""

from typing import TYPE_CHECKING
import uuid

from sqlalchemy import Boolean, String, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.execution import ExecutionSession
    from app.models.evaluation import (
        BenchmarkReport,
        EvaluationDataset,
        EvaluationExperiment,
        EvaluationRun,
    )
    from app.models.governance import (
        ApprovalAuditLog,
        ApprovalPolicy,
        ApprovalRequest,
        GovernanceNotification,
    )
    from app.models.memory import AgentMemory, KnowledgeDocument
    from app.models.planner import PlanningSession
    from app.models.project import Project
    from app.models.refresh_session import RefreshSession
    from app.models.reliability import ReliabilityAlert, ReliabilityMetricEvent
    from app.models.research import ResearchReport
    from app.models.task import Task
    from app.models.tools import ExternalToolConfig, ExternalToolExecution
    from app.models.user import User
    from app.models.workflow import WorkflowRun


class User(Base, TimestampMixin):
    """Platform user who authenticates, owns projects, and creates tasks."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False,
    )
    full_name: Mapped[str] = mapped_column(
        String(150),
        nullable=False,
    )
    password_hash: Mapped[str | None] = mapped_column(
        String(255),
        nullable=True,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    projects: Mapped[list["Project"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    created_tasks: Mapped[list["Task"]] = relationship(
        back_populates="created_by_user",
    )
    refresh_sessions: Mapped[list["RefreshSession"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    planning_sessions: Mapped[list["PlanningSession"]] = relationship(
        foreign_keys="PlanningSession.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    research_reports: Mapped[list["ResearchReport"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    execution_sessions: Mapped[list["ExecutionSession"]] = relationship(
        foreign_keys="ExecutionSession.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    workflow_runs: Mapped[list["WorkflowRun"]] = relationship(
        foreign_keys="WorkflowRun.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    knowledge_documents: Mapped[list["KnowledgeDocument"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    agent_memories: Mapped[list["AgentMemory"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    external_tool_configs: Mapped[list["ExternalToolConfig"]] = relationship(
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    external_tool_executions: Mapped[list["ExternalToolExecution"]] = relationship(
        foreign_keys="ExternalToolExecution.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    approval_policies: Mapped[list["ApprovalPolicy"]] = relationship(
        foreign_keys="ApprovalPolicy.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    approval_requests: Mapped[list["ApprovalRequest"]] = relationship(
        foreign_keys="ApprovalRequest.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    approval_audit_logs: Mapped[list["ApprovalAuditLog"]] = relationship(
        foreign_keys="ApprovalAuditLog.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    governance_notifications: Mapped[list["GovernanceNotification"]] = relationship(
        foreign_keys="GovernanceNotification.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    reliability_metric_events: Mapped[list["ReliabilityMetricEvent"]] = relationship(
        foreign_keys="ReliabilityMetricEvent.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    reliability_alerts: Mapped[list["ReliabilityAlert"]] = relationship(
        foreign_keys="ReliabilityAlert.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    evaluation_datasets: Mapped[list["EvaluationDataset"]] = relationship(
        foreign_keys="EvaluationDataset.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    evaluation_experiments: Mapped[list["EvaluationExperiment"]] = relationship(
        foreign_keys="EvaluationExperiment.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    evaluation_runs: Mapped[list["EvaluationRun"]] = relationship(
        foreign_keys="EvaluationRun.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
    benchmark_reports: Mapped[list["BenchmarkReport"]] = relationship(
        foreign_keys="BenchmarkReport.owner_id",
        back_populates="owner",
        cascade="all, delete-orphan",
    )
