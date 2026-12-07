"""Pydantic schemas and types for the Phase 6B Execution Agent engine."""

from typing import Any, Literal

from pydantic import BaseModel, Field

ExecutionStatusLiteral = Literal[
    "QUEUED",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "AWAITING_APPROVAL",
]

EventLevelLiteral = Literal["INFO", "WARNING", "ERROR"]
ToolPermissionLiteral = Literal["COMPUTE", "TRANSFORM", "READ", "WRITE"]


class ExecutionTaskSpec(BaseModel):
    """Normalized specification of an authorized task ready for execution."""

    task_id: str | None = None
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    execution_order: int = Field(default=1, ge=1)
    requires_human_approval: bool = False
    tool_name: str | None = Field(default=None, max_length=100)
    tool_arguments: dict[str, Any] = Field(default_factory=dict)


class ToolDefinitionMetadata(BaseModel):
    """Public metadata describing a safe registered execution tool."""

    name: str
    description: str
    permission: ToolPermissionLiteral
    requires_approval: bool


class ToolInvocationResult(BaseModel):
    """Structured result captured after invoking one safe registered tool."""

    tool_name: str
    permission: ToolPermissionLiteral
    requires_approval: bool
    human_approved: bool
    success: bool
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    duration_ms: float = 0.0


class TaskAttemptResult(BaseModel):
    """Outcome of executing one task attempt inside an execution run."""

    task_id: str | None = None
    task_title: str
    execution_order: int
    attempt_number: int = Field(default=1, ge=1)
    status: ExecutionStatusLiteral
    tool_name: str | None = None
    tool_input: dict[str, Any] = Field(default_factory=dict)
    tool_output: dict[str, Any] = Field(default_factory=dict)
    structured_output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    tool_record: ToolInvocationResult | None = None


class ExecutionEventRecord(BaseModel):
    """Structured audit/log event emitted during execution lifecycle transitions."""

    sequence_no: int = Field(..., ge=1)
    level: EventLevelLiteral = "INFO"
    event_type: str = Field(..., min_length=1, max_length=64)
    message: str = Field(..., min_length=1)
    task_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ExecutionEngineResult(BaseModel):
    """Complete result returned by ExecutionAgent / ExecutionEngine."""

    status: ExecutionStatusLiteral
    total_tasks: int = Field(ge=0)
    completed_tasks: int = Field(ge=0)
    task_attempts: list[TaskAttemptResult] = Field(default_factory=list)
    tool_records: list[ToolInvocationResult] = Field(default_factory=list)
    events: list[ExecutionEventRecord] = Field(default_factory=list)
    structured_output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
