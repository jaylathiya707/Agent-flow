"""Pydantic request and response schemas for Phase 6B Execution Agent APIs."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, Field

from ai_engine.execution.schemas import ToolDefinitionMetadata, ToolPermissionLiteral
from app.models.enums import ExecutionStatus


class ExecutionTaskOverride(BaseModel):
    """Optional tool override for a specific task or step during execution."""

    task_id: uuid.UUID | None = None
    tool_name: str | None = Field(default=None, max_length=100)
    tool_arguments: dict[str, Any] = Field(default_factory=dict)
    requires_human_approval: bool | None = None


class ExecutionStartRequest(BaseModel):
    """Input payload for POST /api/executions/start."""

    planning_session_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    task_overrides: list[ExecutionTaskOverride] | None = None
    granted_permissions: list[ToolPermissionLiteral] = Field(
        default_factory=lambda: ["COMPUTE", "TRANSFORM", "READ"]
    )
    human_approved: bool = False
    max_retries: int = Field(default=3, ge=0, le=5)
    queue_only: bool = False


class ExecutionRetryRequest(BaseModel):
    """Optional payload for POST /api/executions/{execution_id}/retry."""

    human_approved: bool | None = None
    task_overrides: list[ExecutionTaskOverride] | None = None


class ExecutionTaskAttemptRead(BaseModel):
    """Serialized task execution attempt inside an ExecutionSession."""

    id: uuid.UUID
    execution_id: uuid.UUID
    task_id: uuid.UUID | None = None
    task_title: str
    attempt_number: int
    execution_order: int
    status: ExecutionStatus
    tool_name: str | None = None
    tool_input: dict[str, Any] = Field(default_factory=dict)
    tool_output: dict[str, Any] = Field(default_factory=dict)
    structured_output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ExecutionEventRead(BaseModel):
    """Serialized lifecycle/log event inside an ExecutionSession."""

    id: uuid.UUID
    execution_id: uuid.UUID
    attempt_id: uuid.UUID | None = None
    sequence_no: int
    level: str
    event_type: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ToolExecutionRecordRead(BaseModel):
    """Serialized safe tool execution record."""

    id: uuid.UUID
    execution_id: uuid.UUID
    attempt_id: uuid.UUID | None = None
    tool_name: str
    permission: str
    requires_approval: bool
    human_approved: bool
    success: bool
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    duration_ms: float
    created_at: datetime


class ExecutionSessionSummary(BaseModel):
    """Compact execution run summary returned by GET /api/executions."""

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID
    project_name: str | None = None
    planning_session_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    status: ExecutionStatus
    retry_count: int
    max_retries: int
    total_tasks: int
    completed_tasks: int
    human_approved: bool
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ExecutionSessionRead(BaseModel):
    """Full execution session details returned by start/get/cancel/retry."""

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID
    project_name: str | None = None
    planning_session_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    status: ExecutionStatus
    granted_permissions: list[str]
    human_approved: bool
    cancel_requested: bool
    retry_count: int
    max_retries: int
    total_tasks: int
    completed_tasks: int
    structured_output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime
    attempts: list[ExecutionTaskAttemptRead] = Field(default_factory=list)
    events: list[ExecutionEventRead] = Field(default_factory=list)
    tool_records: list[ToolExecutionRecordRead] = Field(default_factory=list)
    available_tools: list[ToolDefinitionMetadata] = Field(default_factory=list)


class ExecutionListResponse(BaseModel):
    """Paginated list of execution sessions owned by the current user."""

    items: list[ExecutionSessionSummary]
    total: int
    limit: int
    offset: int


class ExecutionEventsResponse(BaseModel):
    """Ordered events stream returned by GET /api/executions/{execution_id}/events."""

    execution_id: uuid.UUID
    status: ExecutionStatus
    events: list[ExecutionEventRead]
    total: int


class ExecutionHistoryClearResponse(BaseModel):
    """Summary returned after clearing eligible terminal execution history."""

    deleted_count: int = Field(ge=0)
    skipped_active_count: int = Field(default=0, ge=0)
    detail: str


__all__ = [
    "ExecutionEventRead",
    "ExecutionEventsResponse",
    "ExecutionHistoryClearResponse",
    "ExecutionListResponse",
    "ExecutionRetryRequest",
    "ExecutionSessionRead",
    "ExecutionSessionSummary",
    "ExecutionStartRequest",
    "ExecutionTaskAttemptRead",
    "ExecutionTaskOverride",
    "ToolExecutionRecordRead",
]
