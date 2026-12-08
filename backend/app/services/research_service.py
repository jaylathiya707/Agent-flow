"""Persistence, history, ownership, and LLM orchestration services for Research Agent."""

import logging
from pathlib import Path
import sys
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

# Ensure repository root (`ai_engine/`) is importable regardless of working directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.memory import format_rag_context_prompt  # noqa: E402
from ai_engine.planner import ResearchContextInput, build_llm_provider  # noqa: E402
from ai_engine.research import (  # noqa: E402
    DevelopmentApproach,
    ResearchAgent,
    ResearchReportData,
    TechnicalRisk,
    TechnologyRecommendation,
)
from app.core.config import get_settings  # noqa: E402
from app.models.enums import ResearchValidationStatus  # noqa: E402
from app.models.research import ResearchReport  # noqa: E402
from app.schemas.memory import RAGRetrieveRequest  # noqa: E402
from app.schemas.tools import ExternalToolExecuteRequest  # noqa: E402
from app.schemas.research import (  # noqa: E402
    ResearchGenerateRequest,
    ResearchHistoryResponse,
    ResearchReportRead,
    ResearchReportSummary,
)
from app.services.exceptions import (  # noqa: E402
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)
from app.services import memory_service, tool_service  # noqa: E402

logger = logging.getLogger(__name__)


def _build_default_research_agent() -> ResearchAgent:
    """Build ResearchAgent reusing Phase 5's shared LLM provider factory."""
    settings = get_settings()
    provider = build_llm_provider(
        provider=settings.llm_provider,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model_name=settings.llm_model,
    )
    return ResearchAgent(llm_provider=provider)


def get_owned_report_or_raise(
    db: Session,
    research_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ResearchReport:
    """Load a persisted ResearchReport by ID and enforce owner isolation."""
    report = db.scalar(select(ResearchReport).where(ResearchReport.id == research_id))
    if report is None:
        raise ResourceNotFoundError(f"Research report '{research_id}' was not found.")
    if report.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this research report.")
    return report


def _serialize_research_report(report: ResearchReport) -> ResearchReportRead:
    """Convert a ResearchReport ORM row into ResearchReportRead."""
    return ResearchReportRead(
        id=report.id,
        owner_id=report.owner_id,
        goal=report.goal,
        constraints=report.constraints,
        preferred_tech_stack=report.preferred_tech_stack,
        report_title=report.report_title,
        executive_summary=report.executive_summary,
        objective=report.objective,
        domain=report.domain,
        sub_domains=list(report.sub_domains_json or []),
        domain_context=report.domain_context,
        functional_requirements=list(report.functional_requirements_json or []),
        technical_requirements=list(report.technical_requirements_json or []),
        non_functional_requirements=list(report.non_functional_requirements_json or []),
        technology_recommendations=[
            TechnologyRecommendation.model_validate(item)
            for item in (report.technology_recommendations_json or [])
        ],
        implementation_challenges=list(report.implementation_challenges_json or []),
        technical_risks=[
            TechnicalRisk.model_validate(item)
            for item in (report.technical_risks_json or [])
        ],
        development_approach=DevelopmentApproach.model_validate(
            report.development_approach_json
        ),
        assumptions=list(report.assumptions_json or []),
        missing_information=list(report.missing_information_json or []),
        planner_hints=list(report.planner_hints_json or []),
        knowledge_basis_note=report.knowledge_basis_note,
        validation_status=report.validation_status,
        validation_warnings=list(report.validation_warnings_json or []),
        repaired_issues=list(report.repaired_issues_json or []),
        generation_provider=report.generation_provider,
        model_name=report.model_name,
        is_fallback=report.is_fallback,
        fallback_reason=report.fallback_reason,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


def build_planner_context_from_report(report: ResearchReport) -> ResearchContextInput:
    """Map an owned ResearchReport ORM row into Planner's ResearchContextInput."""
    serialized = _serialize_research_report(report)
    data = ResearchReportData(
        report_title=serialized.report_title,
        executive_summary=serialized.executive_summary,
        objective=serialized.objective,
        domain=serialized.domain,
        sub_domains=serialized.sub_domains,
        domain_context=serialized.domain_context,
        functional_requirements=serialized.functional_requirements,
        technical_requirements=serialized.technical_requirements,
        non_functional_requirements=serialized.non_functional_requirements,
        technology_recommendations=serialized.technology_recommendations,
        implementation_challenges=serialized.implementation_challenges,
        technical_risks=serialized.technical_risks,
        development_approach=serialized.development_approach,
        assumptions=serialized.assumptions,
        missing_information=serialized.missing_information,
        planner_hints=serialized.planner_hints,
        knowledge_basis_note=serialized.knowledge_basis_note,
    )
    return ResearchContextInput.model_validate(
        ResearchAgent.build_planner_context(
            data,
            research_report_id=str(report.id),
            is_fallback=report.is_fallback,
        )
    )


def generate_and_save_research(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: ResearchGenerateRequest,
    agent: ResearchAgent | None = None,
) -> ResearchReportRead:
    """Generate a validated research report and persist it for the authenticated user."""
    settings = get_settings()
    rag_context_text: str | None = None
    if payload.use_rag:
        packet = memory_service.retrieve_rag_context(
            db,
            owner_id=owner_id,
            payload=RAGRetrieveRequest(
                query=payload.goal,
                project_id=payload.project_id,
                top_k=settings.rag_default_top_k,
                include_memories=True,
                strict_project_scope=(payload.project_id is not None),
            ),
        )
        formatted = format_rag_context_prompt(packet)
        rag_context_text = formatted or None

    live_search_text: str | None = None
    if payload.use_web_search:
        try:
            tool_exec = tool_service.request_tool_execution(
                db,
                owner_id=owner_id,
                payload=ExternalToolExecuteRequest(
                    tool_id="web_search",
                    arguments={"query": payload.goal[:400], "max_results": 5},
                    granted_permissions=["READ"],
                    project_id=payload.project_id,
                    requested_by_agent="research",
                ),
            )
            results = (tool_exec.output or {}).get("results") or []
            if tool_exec.status.value == "SUCCEEDED" and results:
                lines = [
                    f"- [{hit.get('title', 'Result')}]({hit.get('url', '')}): {hit.get('snippet', '')}"
                    for hit in results[:5]
                    if isinstance(hit, dict) and hit.get("url")
                ]
                if lines:
                    live_search_text = "\n".join(lines)
        except Exception as exc:
            from ai_engine.tools import redact_sensitive_text

            logger.info(
                "Research Agent web_search unavailable/skipped (%s): %s",
                type(exc).__name__,
                redact_sensitive_text(str(exc)),
            )

    research_agent = agent or _build_default_research_agent()
    result = research_agent.generate_research(
        payload.goal,
        constraints=payload.constraints,
        preferred_tech_stack=payload.preferred_tech_stack,
        timeout_seconds=settings.llm_timeout_seconds,
        rag_context=rag_context_text,
        live_search_context=live_search_text,
    )
    report_data = result.report

    row = ResearchReport(
        owner_id=owner_id,
        goal=payload.goal,
        constraints=payload.constraints,
        preferred_tech_stack=payload.preferred_tech_stack,
        report_title=report_data.report_title[:200],
        executive_summary=report_data.executive_summary,
        objective=report_data.objective,
        domain=report_data.domain[:120],
        sub_domains_json=report_data.sub_domains,
        domain_context=report_data.domain_context,
        functional_requirements_json=report_data.functional_requirements,
        technical_requirements_json=report_data.technical_requirements,
        non_functional_requirements_json=report_data.non_functional_requirements,
        technology_recommendations_json=[
            item.model_dump() for item in report_data.technology_recommendations
        ],
        implementation_challenges_json=report_data.implementation_challenges,
        technical_risks_json=[item.model_dump() for item in report_data.technical_risks],
        development_approach_json=report_data.development_approach.model_dump(),
        assumptions_json=report_data.assumptions,
        missing_information_json=report_data.missing_information,
        planner_hints_json=report_data.planner_hints,
        knowledge_basis_note=report_data.knowledge_basis_note,
        validation_status=ResearchValidationStatus(result.validation.status),
        validation_warnings_json=result.validation.warnings,
        repaired_issues_json=result.validation.repaired_issues,
        generation_provider=result.provider,
        model_name=result.model_name,
        is_fallback=result.is_fallback,
        fallback_reason=result.fallback_reason,
    )

    try:
        db.add(row)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to persist research report: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to save research report.") from exc

    db.refresh(row)
    return _serialize_research_report(row)


def list_research_history(
    db: Session,
    *,
    owner_id: uuid.UUID,
    limit: int = 20,
    offset: int = 0,
) -> ResearchHistoryResponse:
    """List saved research reports owned by `owner_id` with pagination."""
    total = (
        db.scalar(
            select(func.count(ResearchReport.id)).where(ResearchReport.owner_id == owner_id)
        )
        or 0
    )

    stmt = (
        select(ResearchReport)
        .where(ResearchReport.owner_id == owner_id)
        .order_by(ResearchReport.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = list(db.scalars(stmt).all())
    items = [
        ResearchReportSummary(
            id=row.id,
            owner_id=row.owner_id,
            goal=row.goal,
            report_title=row.report_title,
            executive_summary=row.executive_summary,
            domain=row.domain,
            generation_provider=row.generation_provider,
            model_name=row.model_name,
            is_fallback=row.is_fallback,
            validation_status=row.validation_status,
            recommendation_count=len(row.technology_recommendations_json or []),
            risk_count=len(row.technical_risks_json or []),
            created_at=row.created_at,
            updated_at=row.updated_at,
        )
        for row in rows
    ]
    return ResearchHistoryResponse(items=items, total=int(total), limit=limit, offset=offset)


def get_research_report(
    db: Session,
    research_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> ResearchReportRead:
    """Return full details of an owned research report."""
    report = get_owned_report_or_raise(db, research_id, owner_id)
    return _serialize_research_report(report)


def delete_research_report(
    db: Session,
    research_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete one owned research report inside a transaction."""
    report = get_owned_report_or_raise(db, research_id, owner_id)
    try:
        db.delete(report)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning(
            "Failed to delete research report %s: %s", research_id, type(exc).__name__
        )
        raise ServiceDatabaseError("Unable to delete research report.") from exc
