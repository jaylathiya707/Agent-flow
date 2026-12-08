"""Domain enumerations shared across ORM models, schemas, and query filters."""

from enum import Enum


class TaskStatus(str, Enum):
    """Lifecycle status of an orchestrated task."""

    TODO = "TODO"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    # Phase 2 / future orchestration states preserved for backward compatibility
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"

    # Python alias for Phase 2 compatibility (`TaskStatus.PENDING is TaskStatus.TODO`)
    PENDING = "TODO"


class TaskPriority(str, Enum):
    """Scheduling priority for tasks."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    URGENT = "URGENT"

    # Python alias for Phase 2 compatibility
    CRITICAL = "URGENT"


class PlanStatus(str, Enum):
    """Lifecycle status of an intelligent planner session."""

    DRAFT = "DRAFT"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class PlanValidationStatus(str, Enum):
    """Validation outcome for a generated or edited execution plan."""

    VALID = "VALID"
    REPAIRED = "REPAIRED"
    INVALID = "INVALID"


class ResearchValidationStatus(str, Enum):
    """Validation outcome for a generated research report."""

    VALID = "VALID"
    REPAIRED = "REPAIRED"
    INVALID = "INVALID"


class ExecutionStatus(str, Enum):
    """Lifecycle status of a Phase 6B Execution Agent session and task attempt."""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"


class WorkflowStatus(str, Enum):
    """Lifecycle status of a Phase 7 LangGraph Multi-Agent Workflow."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class DocumentStatus(str, Enum):
    """Ingestion lifecycle status of a Phase 8 RAG KnowledgeDocument."""

    PENDING = "PENDING"
    INDEXED = "INDEXED"
    FAILED = "FAILED"


class MemoryScope(str, Enum):
    """Ownership scope of a Phase 8 long-term AgentMemory entry."""

    USER = "USER"
    PROJECT = "PROJECT"
    WORKFLOW = "WORKFLOW"


class ExternalToolExecutionStatus(str, Enum):
    """Lifecycle status of a Phase 9 ExternalToolExecution request."""

    PENDING = "PENDING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


_STATUS_ALIASES: dict[str, TaskStatus] = {
    "TODO": TaskStatus.TODO,
    "PENDING": TaskStatus.TODO,
    "IN_PROGRESS": TaskStatus.IN_PROGRESS,
    "COMPLETED": TaskStatus.COMPLETED,
    "AWAITING_APPROVAL": TaskStatus.AWAITING_APPROVAL,
    "FAILED": TaskStatus.FAILED,
    "CANCELLED": TaskStatus.CANCELLED,
}

_PRIORITY_ALIASES: dict[str, TaskPriority] = {
    "LOW": TaskPriority.LOW,
    "MEDIUM": TaskPriority.MEDIUM,
    "HIGH": TaskPriority.HIGH,
    "URGENT": TaskPriority.URGENT,
    "CRITICAL": TaskPriority.URGENT,
}


def normalize_task_status(value: TaskStatus | str) -> TaskStatus:
    """Parse TaskStatus values case-insensitively (including legacy `pending`)."""
    if isinstance(value, TaskStatus):
        return value
    if isinstance(value, str):
        key = value.strip().upper()
        if key in _STATUS_ALIASES:
            return _STATUS_ALIASES[key]
    allowed = ", ".join(["TODO", "IN_PROGRESS", "COMPLETED"])
    raise ValueError(f"Invalid task status '{value}'. Allowed values: {allowed}.")


def normalize_task_priority(value: TaskPriority | str) -> TaskPriority:
    """Parse TaskPriority values case-insensitively (including legacy `critical`)."""
    if isinstance(value, TaskPriority):
        return value
    if isinstance(value, str):
        key = value.strip().upper()
        if key in _PRIORITY_ALIASES:
            return _PRIORITY_ALIASES[key]
    allowed = ", ".join(["LOW", "MEDIUM", "HIGH", "URGENT"])
    raise ValueError(f"Invalid task priority '{value}'. Allowed values: {allowed}.")
