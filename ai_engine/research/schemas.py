"""Pydantic schemas for the modular AI Research Agent."""

from typing import Literal

from pydantic import BaseModel, Field

RiskSeverityLiteral = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
ResearchValidationStatusLiteral = Literal["VALID", "REPAIRED", "INVALID"]

FALLBACK_KNOWLEDGE_NOTE = (
    "Fallback deterministic analysis generated offline without external web search, "
    "live documentation lookup, or verified external citations."
)

LLM_KNOWLEDGE_NOTE = (
    "AI-synthesized research analysis from configured LLM weights without live external "
    "web retrieval; verify library versions and compliance claims before adoption."
)


class TechnologyRecommendation(BaseModel):
    """Structured architecture or tooling recommendation produced by Research Agent."""

    category: str = Field(..., min_length=1, max_length=100)
    recommendation: str = Field(..., min_length=1, max_length=200)
    rationale: str = Field(..., min_length=1)
    tradeoffs: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)


class TechnicalRisk(BaseModel):
    """Technical risk assessment with impact and concrete mitigation strategy."""

    title: str = Field(..., min_length=1, max_length=200)
    severity: RiskSeverityLiteral = "MEDIUM"
    impact: str = Field(..., min_length=1)
    mitigation: str = Field(..., min_length=1)


class DevelopmentApproach(BaseModel):
    """Recommended engineering methodology, architecture style, and delivery phases."""

    methodology: str = Field(..., min_length=1, max_length=150)
    architecture_pattern: str = Field(..., min_length=1, max_length=200)
    recommended_phases: list[str] = Field(default_factory=list)
    verification_strategy: str = Field(..., min_length=1)


class ResearchReportData(BaseModel):
    """Complete structured research report consumed by users and Planner Agent."""

    report_title: str = Field(..., min_length=1, max_length=200)
    executive_summary: str = Field(..., min_length=1)
    objective: str = Field(..., min_length=1)
    domain: str = Field(..., min_length=1, max_length=120)
    sub_domains: list[str] = Field(default_factory=list)
    domain_context: str = Field(..., min_length=1)
    functional_requirements: list[str] = Field(default_factory=list)
    technical_requirements: list[str] = Field(default_factory=list)
    non_functional_requirements: list[str] = Field(default_factory=list)
    technology_recommendations: list[TechnologyRecommendation] = Field(default_factory=list)
    implementation_challenges: list[str] = Field(default_factory=list)
    technical_risks: list[TechnicalRisk] = Field(default_factory=list)
    development_approach: DevelopmentApproach
    assumptions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    planner_hints: list[str] = Field(default_factory=list)
    knowledge_basis_note: str = FALLBACK_KNOWLEDGE_NOTE


class ResearchValidationReport(BaseModel):
    """Validation result for a generated or candidate research report."""

    is_valid: bool
    status: ResearchValidationStatusLiteral
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    repaired_issues: list[str] = Field(default_factory=list)


class ResearchGenerationResult(BaseModel):
    """Top-level result returned by ResearchAgent.generate_research()."""

    report: ResearchReportData
    validation: ResearchValidationReport
    provider: str
    model_name: str | None = None
    is_fallback: bool
    fallback_reason: str | None = None


__all__ = [
    "DevelopmentApproach",
    "FALLBACK_KNOWLEDGE_NOTE",
    "LLM_KNOWLEDGE_NOTE",
    "ResearchGenerationResult",
    "ResearchReportData",
    "ResearchValidationReport",
    "ResearchValidationStatusLiteral",
    "RiskSeverityLiteral",
    "TechnicalRisk",
    "TechnologyRecommendation",
]
