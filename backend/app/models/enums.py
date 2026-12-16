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


class RiskLevel(str, Enum):
    """Server-classified Phase 10 HITL risk severity level."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ApprovalEntityType(str, Enum):
    """Domain entity governed by a Phase 10 ApprovalRequest."""

    PLANNING_SESSION = "PLANNING_SESSION"
    EXECUTION_SESSION = "EXECUTION_SESSION"
    WORKFLOW_PLAN = "WORKFLOW_PLAN"
    WORKFLOW_TOOL = "WORKFLOW_TOOL"
    EXTERNAL_TOOL = "EXTERNAL_TOOL"


class ApprovalStatus(str, Enum):
    """Lifecycle status of a centralized Phase 10 ApprovalRequest."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"


class ApprovalAuditEventType(str, Enum):
    """Append-only Phase 10 governance audit trail event types."""

    CREATED = "CREATED"
    POLICY_EVALUATED = "POLICY_EVALUATED"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    CONSUMED = "CONSUMED"
    HASH_MISMATCH_BLOCKED = "HASH_MISMATCH_BLOCKED"


class GovernanceNotificationType(str, Enum):
    """Persistent Phase 10 HITL notification event categories."""

    APPROVAL_REQUIRED = "APPROVAL_REQUIRED"
    APPROVAL_EXPIRING_SOON = "APPROVAL_EXPIRING_SOON"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    APPROVAL_DECIDED = "APPROVAL_DECIDED"


class CircuitBreakerStatus(str, Enum):
    """Adaptive dependency circuit-breaker states for Phase 11."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


class ReliabilityComponent(str, Enum):
    """Instrumented platform components for Phase 11 reliability metrics and alerts."""

    WORKFLOW = "WORKFLOW"
    EXECUTION = "EXECUTION"
    TOOL = "TOOL"
    LLM = "LLM"
    GOVERNANCE = "GOVERNANCE"
    API = "API"
    SYSTEM = "SYSTEM"


class FailureCategory(str, Enum):
    """Standardized error taxonomy for Phase 11 monitoring and analytics."""

    NONE = "NONE"
    TRANSIENT = "TRANSIENT"
    TIMEOUT = "TIMEOUT"
    RATE_LIMIT = "RATE_LIMIT"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    VALIDATION = "VALIDATION"
    SECURITY = "SECURITY"
    CONFIGURATION = "CONFIGURATION"
    APPROVAL = "APPROVAL"
    CANCELLED = "CANCELLED"
    DATABASE = "DATABASE"
    INTERNAL = "INTERNAL"


class ReliabilityAlertSeverity(str, Enum):
    """Severity tiers for Phase 11 reliability and SLO anomaly alerts."""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class EvaluationExecutionMode(str, Enum):
    """Supported execution strategies compared in Phase 12 experiments."""

    SEQUENTIAL_EXECUTION = "SEQUENTIAL_EXECUTION"
    LANGGRAPH_ORCHESTRATION = "LANGGRAPH_ORCHESTRATION"
    PLANNER_ONLY = "PLANNER_ONLY"
    RESEARCH_AND_PLAN = "RESEARCH_AND_PLAN"


class EvaluationRunStatus(str, Enum):
    """Lifecycle states for a repeatable Phase 12 benchmark evaluation run."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class EvaluationResultStatus(str, Enum):
    """Per-case outcome recorded inside an EvaluationRun."""

    PASSED = "PASSED"
    FAILED = "FAILED"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"


class EvaluationScorerType(str, Enum):
    """Explicit scorer family ensuring heterogeneous metrics remain separate."""

    EXACT_MATCH = "EXACT_MATCH"
    RULE_ASSERTION = "RULE_ASSERTION"
    SCHEMA_VALIDATOR = "SCHEMA_VALIDATOR"
    SEMANTIC_SIMILARITY = "SEMANTIC_SIMILARITY"
    LLM_JUDGE = "LLM_JUDGE"
    HUMAN_REVIEW = "HUMAN_REVIEW"
    OPERATIONAL = "OPERATIONAL"


class EvaluationDifficulty(str, Enum):
    """Standardized difficulty levels for benchmark test cases."""

    EASY = "EASY"
    MEDIUM = "MEDIUM"
    HARD = "HARD"
    ADVERSARIAL = "ADVERSARIAL"


class UsageSource(str, Enum):
    """Origin of token usage telemetry distinguishing fallback zero from missing provider data."""

    PROVIDER = "PROVIDER"
    FALLBACK_ZERO = "FALLBACK_ZERO"
    UNAVAILABLE = "UNAVAILABLE"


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
