"""SQLAlchemy ORM model registry for AgentFlow.

Implemented models:
- User (Phase 2, extended in Phase 4)
- Project (Phase 2)
- Task (Phase 2, extended in Phase 3)
- RefreshSession (Phase 4)
- PlanningSession, PlanningMilestone, PlanningTask, PlanningTaskDependency (Phase 5)

Planned for subsequent phases (intentionally unimplemented):
- Subtask
- Agent
- Execution
- AgentMessage
- Tool
- Approval
- Memory
- Document
- ExecutionLog
- Evaluation
"""

from app.db.base import Base
from app.models.enums import (
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    CircuitBreakerStatus,
    DocumentStatus,
    EvaluationDifficulty,
    EvaluationExecutionMode,
    EvaluationResultStatus,
    EvaluationRunStatus,
    EvaluationScorerType,
    ExecutionStatus,
    ExternalToolExecutionStatus,
    FailureCategory,
    GovernanceNotificationType,
    MemoryScope,
    PlanStatus,
    PlanValidationStatus,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
    ResearchValidationStatus,
    RiskLevel,
    TaskPriority,
    TaskStatus,
    UsageSource,
    WorkflowStatus,
)
from app.models.evaluation import (
    BenchmarkReport,
    EvaluationCase,
    EvaluationDataset,
    EvaluationExperiment,
    EvaluationMetric,
    EvaluationResult,
    EvaluationRun,
)
from app.models.execution import (
    ExecutionEvent,
    ExecutionSession,
    ExecutionTaskAttempt,
    ToolExecutionRecord,
)
from app.models.governance import (
    ApprovalAuditLog,
    ApprovalPolicy,
    ApprovalRequest,
    GovernanceNotification,
)
from app.models.memory import AgentMemory, DocumentChunk, KnowledgeDocument
from app.models.tools import ExternalToolConfig, ExternalToolExecution
from app.models.workflow import WorkflowCheckpoint, WorkflowRun
from app.models.planner import (
    PlanningMilestone,
    PlanningSession,
    PlanningTask,
    PlanningTaskDependency,
)
from app.models.project import Project
from app.models.refresh_session import RefreshSession
from app.models.reliability import (
    CircuitBreakerState,
    ReliabilityAlert,
    ReliabilityMetricEvent,
)
from app.models.research import ResearchReport
from app.models.task import Task
from app.models.user import User

PLANNED_MODELS: tuple[str, ...] = (
    "Subtask",
    "Agent",
    "Execution",
    "AgentMessage",
    "Tool",
    "Approval",
    "Memory",
    "Document",
    "ExecutionLog",
    "Evaluation",
)

__all__ = [
    "AgentMemory",
    "ApprovalAuditEventType",
    "ApprovalAuditLog",
    "ApprovalEntityType",
    "ApprovalPolicy",
    "ApprovalRequest",
    "ApprovalStatus",
    "Base",
    "BenchmarkReport",
    "CircuitBreakerState",
    "CircuitBreakerStatus",
    "DocumentChunk",
    "DocumentStatus",
    "EvaluationCase",
    "EvaluationDataset",
    "EvaluationDifficulty",
    "EvaluationExecutionMode",
    "EvaluationExperiment",
    "EvaluationMetric",
    "EvaluationResult",
    "EvaluationResultStatus",
    "EvaluationRun",
    "EvaluationRunStatus",
    "EvaluationScorerType",
    "ExecutionEvent",
    "ExecutionSession",
    "ExecutionStatus",
    "ExecutionTaskAttempt",
    "ExternalToolConfig",
    "ExternalToolExecution",
    "ExternalToolExecutionStatus",
    "FailureCategory",
    "GovernanceNotification",
    "GovernanceNotificationType",
    "KnowledgeDocument",
    "MemoryScope",
    "PLANNED_MODELS",
    "PlanStatus",
    "PlanValidationStatus",
    "PlanningMilestone",
    "PlanningSession",
    "PlanningTask",
    "PlanningTaskDependency",
    "Project",
    "RefreshSession",
    "ReliabilityAlert",
    "ReliabilityAlertSeverity",
    "ReliabilityComponent",
    "ReliabilityMetricEvent",
    "ResearchReport",
    "ResearchValidationStatus",
    "RiskLevel",
    "Task",
    "TaskPriority",
    "TaskStatus",
    "ToolExecutionRecord",
    "UsageSource",
    "User",
    "WorkflowCheckpoint",
    "WorkflowRun",
    "WorkflowStatus",
]
