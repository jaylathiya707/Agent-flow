"""Pydantic request and response schemas for Phase 5 Planner APIs."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ai_engine.planner.schemas import (
    GoalAnalysis,
    PlanValidationReport,
    PlannerMilestone,
    PlannerSubtask,
    PriorityLiteral,
    ResearchContextInput,
)
from app.models.enums import PlanStatus, PlanValidationStatus


class PlannerGenerateRequest(BaseModel):
    """Input payload for POST /api/planner/generate."""

    goal: str = Field(..., min_length=10, max_length=2000)
    constraints: str | None = Field(default=None, max_length=1000)
    preferred_tech_stack: str | None = Field(default=None, max_length=255)
    max_tasks: int = Field(default=12, ge=1, le=30)
    research_report_id: uuid.UUID | None = None
    research_context: ResearchContextInput | None = None
    project_id: uuid.UUID | None = None
    use_rag: bool = True
    include_tool_catalog: bool = True
    tool_execution_ids: list[uuid.UUID] = Field(default_factory=list)

    @field_validator("goal")
    @classmethod
    def validate_goal(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 10:
            raise ValueError("Goal must contain at least 10 non-whitespace characters.")
        return stripped


class PlannerValidateRequest(BaseModel):
    """Input payload for POST /api/planner/validate."""

    plan_title: str = Field(default="Proposed Plan", max_length=200)
    plan_summary: str = Field(default="")
    objective: str = Field(default="")
    goal_analysis: dict[str, Any] | None = None
    milestones: list[dict[str, Any]] = Field(default_factory=list)
    tasks: list[dict[str, Any]] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    max_tasks: int = Field(default=30, ge=1, le=50)


class PlannerTaskRead(BaseModel):
    """Serialized planning task returned within a PlanningSessionRead."""

    id: uuid.UUID
    temp_id: str
    title: str
    description: str
    priority: PriorityLiteral
    estimated_hours: float
    milestone_key: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    execution_order: int
    requires_human_approval: bool
    approved_task_id: uuid.UUID | None = None
    subtasks: list[PlannerSubtask] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class PlanningSessionSummary(BaseModel):
    """Compact summary item returned by GET /api/planner/history."""

    id: uuid.UUID
    owner_id: uuid.UUID
    approved_project_id: uuid.UUID | None = None
    research_report_id: uuid.UUID | None = None
    goal: str
    max_tasks: int
    plan_title: str
    plan_summary: str
    generation_provider: str
    model_name: str | None = None
    is_fallback: bool
    status: PlanStatus
    validation_status: PlanValidationStatus
    total_estimated_hours: float
    task_count: int
    created_at: datetime
    updated_at: datetime


class PlanningSessionRead(BaseModel):
    """Full detailed planning session returned by generate/get/approve/reject."""

    id: uuid.UUID
    owner_id: uuid.UUID
    approved_project_id: uuid.UUID | None = None
    research_report_id: uuid.UUID | None = None
    goal: str
    constraints: str | None = None
    preferred_tech_stack: str | None = None
    max_tasks: int
    plan_title: str
    plan_summary: str
    objective: str
    goal_analysis: GoalAnalysis
    milestones: list[PlannerMilestone]
    tasks: list[PlannerTaskRead]
    execution_sequence: list[str]
    risks: list[str]
    assumptions: list[str]
    validation_warnings: list[str]
    effort_note: str
    generation_provider: str
    model_name: str | None = None
    is_fallback: bool
    fallback_reason: str | None = None
    status: PlanStatus
    validation_status: PlanValidationStatus
    total_estimated_hours: float
    created_at: datetime
    updated_at: datetime


class PlanningHistoryResponse(BaseModel):
    """Paginated list of planning sessions owned by the authenticated user."""

    items: list[PlanningSessionSummary]
    total: int
    limit: int
    offset: int


class PlanApproveTaskOverride(BaseModel):
    """Editable task override sent when approving a generated plan."""

    temp_id: str = Field(..., min_length=1, max_length=32)
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1)
    priority: PriorityLiteral = "MEDIUM"
    estimated_hours: float = Field(..., gt=0)
    milestone_key: str = Field(default="M1", min_length=1, max_length=32)
    dependencies: list[str] = Field(default_factory=list)
    execution_order: int = Field(default=1, ge=1)
    requires_human_approval: bool = False
    subtasks: list[PlannerSubtask] = Field(default_factory=list)


class PlanApproveRequest(BaseModel):
    """Optional overrides accepted by POST /api/planner/{plan_id}/approve."""

    project_name: str | None = Field(default=None, min_length=1, max_length=150)
    project_description: str | None = None
    tasks: list[PlanApproveTaskOverride] | None = None


class PlanApproveResponse(BaseModel):
    """Result returned after transactional approval creates Project + Tasks."""

    plan: PlanningSessionRead
    project_id: uuid.UUID
    project_name: str
    created_task_ids: list[uuid.UUID]
    created_task_count: int


class PlanRejectRequest(BaseModel):
    """Optional rejection payload for POST /api/planner/{plan_id}/reject."""

    reason: str | None = Field(default=None, max_length=500)


class PlanningHistoryClearResponse(BaseModel):
    """Summary returned after clearing the current user's planner history."""

    deleted_count: int = Field(ge=0)
    detail: str


__all__ = [
    "PlanApproveRequest",
    "PlanApproveResponse",
    "PlanApproveTaskOverride",
    "PlanRejectRequest",
    "PlanValidationReport",
    "PlannerGenerateRequest",
    "PlannerTaskRead",
    "PlannerValidateRequest",
    "PlanningHistoryClearResponse",
    "PlanningHistoryResponse",
    "PlanningSessionRead",
    "PlanningSessionSummary",
]
