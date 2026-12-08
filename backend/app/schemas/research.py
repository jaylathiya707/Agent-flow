"""Pydantic request and response schemas for Phase 6A Research Agent APIs."""

from datetime import datetime
import uuid

from pydantic import BaseModel, Field, field_validator

from ai_engine.research.schemas import (
    DevelopmentApproach,
    TechnicalRisk,
    TechnologyRecommendation,
)
from app.models.enums import ResearchValidationStatus


class ResearchGenerateRequest(BaseModel):
    """Input payload for POST /api/research/generate."""

    goal: str = Field(..., min_length=10, max_length=2000)
    constraints: str | None = Field(default=None, max_length=1000)
    preferred_tech_stack: str | None = Field(default=None, max_length=255)
    project_id: uuid.UUID | None = None
    use_rag: bool = True
    use_web_search: bool = False

    @field_validator("goal")
    @classmethod
    def validate_goal(cls, value: str) -> str:
        stripped = value.strip()
        if len(stripped) < 10:
            raise ValueError("Goal must contain at least 10 non-whitespace characters.")
        return stripped


class ResearchReportSummary(BaseModel):
    """Compact summary item returned by GET /api/research/history."""

    id: uuid.UUID
    owner_id: uuid.UUID
    goal: str
    report_title: str
    executive_summary: str
    domain: str
    generation_provider: str
    model_name: str | None = None
    is_fallback: bool
    validation_status: ResearchValidationStatus
    recommendation_count: int
    risk_count: int
    created_at: datetime
    updated_at: datetime


class ResearchReportRead(BaseModel):
    """Full structured research report returned by generate and get endpoints."""

    id: uuid.UUID
    owner_id: uuid.UUID
    goal: str
    constraints: str | None = None
    preferred_tech_stack: str | None = None
    report_title: str
    executive_summary: str
    objective: str
    domain: str
    sub_domains: list[str]
    domain_context: str
    functional_requirements: list[str]
    technical_requirements: list[str]
    non_functional_requirements: list[str]
    technology_recommendations: list[TechnologyRecommendation]
    implementation_challenges: list[str]
    technical_risks: list[TechnicalRisk]
    development_approach: DevelopmentApproach
    assumptions: list[str]
    missing_information: list[str]
    planner_hints: list[str]
    knowledge_basis_note: str
    validation_status: ResearchValidationStatus
    validation_warnings: list[str]
    repaired_issues: list[str]
    generation_provider: str
    model_name: str | None = None
    is_fallback: bool
    fallback_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class ResearchHistoryResponse(BaseModel):
    """Paginated list of saved research reports owned by the authenticated user."""

    items: list[ResearchReportSummary]
    total: int
    limit: int
    offset: int


__all__ = [
    "ResearchGenerateRequest",
    "ResearchHistoryResponse",
    "ResearchReportRead",
    "ResearchReportSummary",
]
