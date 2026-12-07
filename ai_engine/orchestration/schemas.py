"""Typed schemas and stage/status enums for Phase 7 LangGraph Orchestration."""

from typing import Any, Literal

from pydantic import BaseModel, Field

WorkflowStageLiteral = Literal[
    "INPUT_VALIDATION",
    "RESEARCH",
    "PLANNING",
    "PLAN_VALIDATION",
    "HUMAN_APPROVAL",
    "EXECUTION",
    "RESULT_VERIFICATION",
    "FINAL_RESPONSE",
]

WorkflowStatusLiteral = Literal[
    "PENDING",
    "RUNNING",
    "AWAITING_APPROVAL",
    "APPROVED",
    "REJECTED",
    "COMPLETED",
    "FAILED",
    "CANCELLED",
]


class StageTimelineEntry(BaseModel):
    """Structured stage transition audit entry inside a workflow run."""

    stage: WorkflowStageLiteral
    status: str
    message: str
    timestamp: str


class WorkflowStepMessage(BaseModel):
    """Sanitized orchestration log message stored in shared LangGraph state."""

    stage: WorkflowStageLiteral
    role: Literal["system", "validator", "research", "planner", "approval", "execution", "verifier"]
    content: str
    timestamp: str


class WorkflowRunSummary(BaseModel):
    """Compact summary item returned when listing orchestration workflows."""

    workflow_id: str
    user_id: str
    original_goal: str
    current_stage: WorkflowStageLiteral
    workflow_status: WorkflowStatusLiteral
    research_report_id: str | None = None
    planning_session_id: str | None = None
    execution_session_id: str | None = None
    retry_count: int = 0
    max_retries: int = 2
    human_approval_required: bool = True
    created_at: str
    updated_at: str


__all__ = [
    "StageTimelineEntry",
    "WorkflowRunSummary",
    "WorkflowStageLiteral",
    "WorkflowStatusLiteral",
    "WorkflowStepMessage",
]
