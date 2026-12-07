"""Pydantic schemas for the modular AI Planner Engine."""

from typing import Literal

from pydantic import BaseModel, Field

PriorityLiteral = Literal["LOW", "MEDIUM", "HIGH", "URGENT"]
ValidationStatusLiteral = Literal["VALID", "REPAIRED", "INVALID"]


class GoalAnalysis(BaseModel):
    """Structured analysis extracted from a natural-language project goal."""

    main_objective: str
    domain: str
    functional_requirements: list[str] = Field(default_factory=list)
    technical_requirements: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class PlannerMilestone(BaseModel):
    """Logical project milestone grouping related execution tasks."""

    milestone_key: str = Field(..., min_length=1, max_length=32)
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1)
    sequence_order: int = Field(..., ge=1)


class PlannerSubtask(BaseModel):
    """Granular implementation step nested inside a decomposed task."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1)
    estimated_hours: float = Field(..., gt=0)


class PlannerTask(BaseModel):
    """Decomposed execution task with priority, approximate effort, and dependencies."""

    temp_id: str = Field(..., min_length=1, max_length=32)
    title: str = Field(..., min_length=1, max_length=200)
    description: str = Field(..., min_length=1)
    priority: PriorityLiteral = "MEDIUM"
    estimated_hours: float = Field(..., gt=0)
    milestone_key: str = Field(..., min_length=1, max_length=32)
    dependencies: list[str] = Field(default_factory=list)
    execution_order: int = Field(default=1, ge=1)
    requires_human_approval: bool = False
    subtasks: list[PlannerSubtask] = Field(default_factory=list)


class PlanValidationReport(BaseModel):
    """Validation result for a generated or user-edited execution plan."""

    is_valid: bool
    status: ValidationStatusLiteral
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    repaired_issues: list[str] = Field(default_factory=list)


class GeneratedPlanData(BaseModel):
    """Complete structured execution plan produced or validated by the Planner."""

    plan_title: str = Field(..., min_length=1, max_length=200)
    plan_summary: str = Field(..., min_length=1)
    objective: str = Field(..., min_length=1)
    goal_analysis: GoalAnalysis
    milestones: list[PlannerMilestone] = Field(default_factory=list)
    tasks: list[PlannerTask] = Field(default_factory=list)
    execution_sequence: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    effort_note: str = (
        "All hour estimates are approximate planning heuristics and should be "
        "calibrated against team velocity."
    )
    total_estimated_hours: float = Field(default=0.0, ge=0.0)


class PlannerGenerationResult(BaseModel):
    """Top-level result returned by PlannerAgent.generate_plan()."""

    plan: GeneratedPlanData
    validation: PlanValidationReport
    provider: str
    model_name: str | None = None
    is_fallback: bool
    fallback_reason: str | None = None


class ResearchContextInput(BaseModel):
    """Optional structured research output passed into PlannerAgent."""

    research_report_id: str | None = None
    report_title: str | None = None
    domain: str | None = None
    executive_summary: str | None = None
    functional_requirements: list[str] = Field(default_factory=list)
    technical_requirements: list[str] = Field(default_factory=list)
    non_functional_requirements: list[str] = Field(default_factory=list)
    recommended_technologies: list[str] = Field(default_factory=list)
    implementation_challenges: list[str] = Field(default_factory=list)
    technical_risks: list[str] = Field(default_factory=list)
    recommended_phases: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    planner_hints: list[str] = Field(default_factory=list)
    is_fallback: bool = True
