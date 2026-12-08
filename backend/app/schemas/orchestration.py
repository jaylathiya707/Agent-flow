"""Pydantic request and response schemas for Phase 7 LangGraph Orchestration APIs."""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, Field

from app.models.enums import WorkflowStatus
from app.schemas.execution import ExecutionTaskOverride
from app.schemas.planner import PlanApproveTaskOverride

WorkflowToolPermissionLiteral = Literal["COMPUTE", "TRANSFORM", "READ", "WRITE", "DESTRUCTIVE"]


class WorkflowToolRequest(BaseModel):
    """External or safe tool call requested during a LangGraph workflow."""

    tool_id: str = Field(..., min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)


class WorkflowStartRequest(BaseModel):
    """Input payload for POST /api/orchestration/start."""

    goal: str = Field(..., min_length=1, max_length=2500)
    constraints: str | None = Field(default=None, max_length=1000)
    preferred_tech_stack: str | None = Field(default=None, max_length=255)
    max_tasks: int = Field(default=10, ge=1, le=30)
    max_retries: int = Field(default=2, ge=0, le=5)
    project_id: uuid.UUID | None = None
    use_rag: bool = True
    use_web_search: bool = False
    save_workflow_memory: bool = True
    tool_requests: list[WorkflowToolRequest] = Field(default_factory=list)
    granted_permissions: list[WorkflowToolPermissionLiteral] = Field(
        default_factory=lambda: ["COMPUTE", "TRANSFORM", "READ"]
    )
    task_overrides: list[ExecutionTaskOverride] = Field(default_factory=list)


class WorkflowApproveRequest(BaseModel):
    """Optional edits accepted when approving a paused workflow's draft plan."""

    project_name: str | None = Field(default=None, min_length=1, max_length=150)
    project_description: str | None = None
    tasks: list[PlanApproveTaskOverride] | None = None
    resume_immediately: bool = False


class WorkflowRejectRequest(BaseModel):
    """Optional reason when rejecting a paused workflow."""

    reason: str | None = Field(default=None, max_length=500)


class WorkflowResumeRequest(BaseModel):
    """Optional execution overrides supplied when resuming or retrying a workflow."""

    task_overrides: list[ExecutionTaskOverride] | None = None


class WorkflowRunSummary(BaseModel):
    """Compact summary item returned by GET /api/orchestration."""

    id: uuid.UUID
    owner_id: uuid.UUID
    original_goal: str
    current_stage: str
    workflow_status: WorkflowStatus
    research_report_id: uuid.UUID | None = None
    planning_session_id: uuid.UUID | None = None
    execution_session_id: uuid.UUID | None = None
    approved_project_id: uuid.UUID | None = None
    human_approval_required: bool
    approval_decision: str | None = None
    retry_count: int
    max_retries: int
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowRunRead(BaseModel):
    """Full orchestration workflow state, summaries, logs, and final result."""

    id: uuid.UUID
    owner_id: uuid.UUID
    original_goal: str
    constraints: str | None = None
    preferred_tech_stack: str | None = None
    max_tasks: int
    granted_permissions: list[str]
    current_stage: str
    workflow_status: WorkflowStatus
    research_report_id: uuid.UUID | None = None
    planning_session_id: uuid.UUID | None = None
    execution_session_id: uuid.UUID | None = None
    approved_project_id: uuid.UUID | None = None
    human_approval_required: bool
    approval_decision: str | None = None
    rejection_reason: str | None = None
    cancel_requested: bool
    retry_count: int
    max_retries: int
    research_summary: dict[str, Any] | None = None
    plan_summary: dict[str, Any] | None = None
    execution_summary: dict[str, Any] | None = None
    messages: list[dict[str, Any]] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    stage_history: list[dict[str, Any]] = Field(default_factory=list)
    final_result: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowListResponse(BaseModel):
    """Paginated list of orchestration workflows owned by the current user."""

    items: list[WorkflowRunSummary]
    total: int
    limit: int
    offset: int


class WorkflowHistoryClearResponse(BaseModel):
    """Summary returned after clearing eligible terminal workflow history."""

    deleted_count: int = Field(ge=0)
    skipped_active_count: int = Field(default=0, ge=0)
    detail: str


__all__ = [
    "WorkflowApproveRequest",
    "WorkflowHistoryClearResponse",
    "WorkflowListResponse",
    "WorkflowRejectRequest",
    "WorkflowResumeRequest",
    "WorkflowRunRead",
    "WorkflowRunSummary",
    "WorkflowStartRequest",
]
