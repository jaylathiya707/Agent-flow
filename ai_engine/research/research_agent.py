"""ResearchAgent orchestrating domain, requirements, tech stack, risk, and validation."""

from typing import Any

from ai_engine.planner.llm_provider import (
    LLMNotConfiguredError,
    LLMProvider,
    LLMProviderError,
    NullLLMProvider,
)
from ai_engine.research.domain_analyzer import DomainAnalyzer
from ai_engine.research.requirement_analyzer import RequirementAnalyzer
from ai_engine.research.research_validator import ResearchValidator
from ai_engine.research.risk_analyzer import RiskAnalyzer
from ai_engine.research.schemas import (
    FALLBACK_KNOWLEDGE_NOTE,
    LLM_KNOWLEDGE_NOTE,
    ResearchGenerationResult,
    ResearchReportData,
)
from ai_engine.research.technology_recommender import TechnologyRecommender

_RESEARCH_SYSTEM_PROMPT = (
    "You are AgentFlow Research Agent. Analyze the user's software project goal and "
    "output STRICTLY valid JSON matching these keys: "
    "report_title, executive_summary, objective, domain, sub_domains (string[]), "
    "domain_context, functional_requirements (string[]), technical_requirements (string[]), "
    "non_functional_requirements (string[]), "
    "technology_recommendations (array of {category, recommendation, rationale, tradeoffs, alternatives}), "
    "implementation_challenges (string[]), "
    "technical_risks (array of {title, severity [LOW|MEDIUM|HIGH|CRITICAL], impact, mitigation}), "
    "development_approach ({methodology, architecture_pattern, recommended_phases, verification_strategy}), "
    "assumptions (string[]), missing_information (string[]), planner_hints (string[]). "
    "STRICT RULE: You do NOT have live web search access. Do NOT invent URLs, paper titles, "
    "benchmarks, or claim that external web sources were verified."
)


class ResearchAgent:
    """Modular Research Agent with OpenAI-compatible LLM and offline deterministic fallback."""

    def __init__(
        self,
        *,
        llm_provider: LLMProvider | None = None,
        domain_analyzer: DomainAnalyzer | None = None,
        requirement_analyzer: RequirementAnalyzer | None = None,
        technology_recommender: TechnologyRecommender | None = None,
        risk_analyzer: RiskAnalyzer | None = None,
        research_validator: ResearchValidator | None = None,
    ) -> None:
        self._llm_provider = llm_provider or NullLLMProvider()
        self._domain_analyzer = domain_analyzer or DomainAnalyzer()
        self._requirement_analyzer = requirement_analyzer or RequirementAnalyzer()
        self._tech_recommender = technology_recommender or TechnologyRecommender()
        self._risk_analyzer = risk_analyzer or RiskAnalyzer()
        self._validator = research_validator or ResearchValidator()

    def _generate_deterministic(
        self,
        goal: str,
        *,
        constraints: str | None,
        preferred_tech_stack: str | None,
        fallback_reason: str | None,
        rag_context: str | None = None,
        live_search_context: str | None = None,
    ) -> ResearchGenerationResult:
        cleaned_goal = " ".join(goal.strip().split())
        domain_analysis = self._domain_analyzer.analyze(cleaned_goal)
        req_analysis = self._requirement_analyzer.analyze(
            cleaned_goal,
            domain_analysis=domain_analysis,
            constraints=constraints,
            preferred_tech_stack=preferred_tech_stack,
        )
        tech_recs = self._tech_recommender.recommend(
            cleaned_goal,
            domain_analysis=domain_analysis,
            preferred_tech_stack=preferred_tech_stack,
        )
        risk_analysis = self._risk_analyzer.analyze(
            cleaned_goal,
            domain_analysis=domain_analysis,
            req_analysis=req_analysis,
        )

        planner_hints = list(risk_analysis.planner_hints)
        assumptions = list(req_analysis.assumptions)
        if rag_context and rag_context.strip():
            preview_lines = [ln.strip() for ln in rag_context.splitlines() if ln.strip()][:5]
            planner_hints.append(
                "Incorporate grounded workspace RAG/memory references: "
                + " | ".join(preview_lines)[:380]
            )
            assumptions.append(
                "Research brief incorporated retrieved workspace knowledge/memory context."
            )
        if live_search_context and live_search_context.strip():
            search_lines = [ln.strip() for ln in live_search_context.splitlines() if ln.strip()][:5]
            planner_hints.append(
                "Live web search sources (distinct from offline analysis): "
                + " | ".join(search_lines)[:420]
            )
            assumptions.append(
                "Research brief appended verified live web search results via configured search provider."
            )

        title_base = cleaned_goal.rstrip(".")
        if len(title_base) > 85:
            title_base = f"{title_base[:82].rstrip()}..."
        report_title = f"{domain_analysis.domain} Research: {title_base}"[:200]

        executive_summary = (
            f"Structured architectural research brief for {domain_analysis.domain} covering "
            f"{len(req_analysis.functional_requirements)} functional requirement(s), "
            f"{len(tech_recs)} technology recommendation(s), "
            f"{len(risk_analysis.technical_risks)} technical risk(s), and "
            f"{len(req_analysis.missing_information)} open clarification item(s). "
            "Generated using AgentFlow's deterministic offline research analyzer (no external web search performed)."
        )

        candidate = ResearchReportData(
            report_title=report_title,
            executive_summary=executive_summary,
            objective=cleaned_goal,
            domain=domain_analysis.domain,
            sub_domains=domain_analysis.sub_domains,
            domain_context=domain_analysis.domain_context,
            functional_requirements=req_analysis.functional_requirements,
            technical_requirements=req_analysis.technical_requirements,
            non_functional_requirements=req_analysis.non_functional_requirements,
            technology_recommendations=tech_recs,
            implementation_challenges=risk_analysis.implementation_challenges,
            technical_risks=risk_analysis.technical_risks,
            development_approach=risk_analysis.development_approach,
            assumptions=assumptions,
            missing_information=req_analysis.missing_information,
            planner_hints=planner_hints,
            knowledge_basis_note=FALLBACK_KNOWLEDGE_NOTE,
        )

        validated, validation = self._validator.validate_report(
            candidate,
            repair=True,
            is_fallback=True,
        )
        assert validated is not None  # Deterministic path always yields a valid report.

        return ResearchGenerationResult(
            report=validated,
            validation=validation,
            provider="deterministic_fallback",
            model_name=None,
            is_fallback=True,
            fallback_reason=fallback_reason,
        )

    def generate_research(
        self,
        goal: str,
        *,
        constraints: str | None = None,
        preferred_tech_stack: str | None = None,
        timeout_seconds: float = 20.0,
        rag_context: str | None = None,
        live_search_context: str | None = None,
    ) -> ResearchGenerationResult:
        """Analyze a project goal and produce a validated ResearchGenerationResult."""
        cleaned_goal = " ".join(goal.strip().split())
        if len(cleaned_goal) < 10:
            raise ValueError("Goal must contain at least 10 non-whitespace characters.")

        fallback_reason: str | None = None
        if not isinstance(self._llm_provider, NullLLMProvider):
            user_prompt = (
                f"Project Objective: {cleaned_goal}\n"
                f"Constraints: {constraints or 'None specified'}\n"
                f"Preferred Technology Stack: {preferred_tech_stack or 'None specified'}\n"
            )
            if rag_context and rag_context.strip():
                user_prompt += (
                    "\nGrounded Workspace Knowledge & Memories "
                    "(cite ONLY these documents/memories if referenced; never invent external URLs):\n"
                    f"{rag_context.strip()}\n"
                )
            if live_search_context and live_search_context.strip():
                user_prompt += (
                    "\nLive Web Search Results (LIVE_SEARCH, preserve source URLs accurately):\n"
                    f"{live_search_context.strip()}\n"
                )
            try:
                raw_llm_report = self._llm_provider.generate_structured_json(
                    system_prompt=_RESEARCH_SYSTEM_PROMPT,
                    user_prompt=user_prompt,
                    timeout_seconds=timeout_seconds,
                )
                if "objective" not in raw_llm_report or not str(raw_llm_report.get("objective", "")).strip():
                    raw_llm_report["objective"] = cleaned_goal
                if "knowledge_basis_note" not in raw_llm_report:
                    raw_llm_report["knowledge_basis_note"] = LLM_KNOWLEDGE_NOTE

                validated_llm_report, validation = self._validator.validate_report(
                    raw_llm_report,
                    repair=True,
                    is_fallback=False,
                )
                if validated_llm_report is not None and validation.is_valid:
                    return ResearchGenerationResult(
                        report=validated_llm_report,
                        validation=validation,
                        provider=self._llm_provider.provider_name,
                        model_name=self._llm_provider.model_name,
                        is_fallback=False,
                        fallback_reason=None,
                    )
                fallback_reason = (
                    "External LLM produced invalid research output: "
                    + "; ".join(validation.errors[:2])
                )[:255]
            except (LLMNotConfiguredError, LLMProviderError, NotImplementedError) as exc:
                fallback_reason = str(exc)[:255]
        else:
            fallback_reason = (
                "No external LLM API key configured; used deterministic offline research analyzer."
            )

        return self._generate_deterministic(
            cleaned_goal,
            constraints=constraints,
            preferred_tech_stack=preferred_tech_stack,
            fallback_reason=fallback_reason,
            rag_context=rag_context,
            live_search_context=live_search_context,
        )

    @staticmethod
    def build_planner_context(
        report: ResearchReportData,
        *,
        research_report_id: str | None = None,
        is_fallback: bool = True,
    ) -> dict[str, Any]:
        """Convert a validated ResearchReportData into PlannerAgent research_context format."""
        return {
            "research_report_id": research_report_id,
            "report_title": report.report_title,
            "domain": report.domain,
            "executive_summary": report.executive_summary,
            "functional_requirements": list(report.functional_requirements),
            "technical_requirements": list(report.technical_requirements),
            "non_functional_requirements": list(report.non_functional_requirements),
            "recommended_technologies": [
                f"{item.category}: {item.recommendation}"
                for item in report.technology_recommendations
            ],
            "implementation_challenges": list(report.implementation_challenges),
            "technical_risks": [
                f"[{risk.severity}] {risk.title}: {risk.mitigation}"
                for risk in report.technical_risks
            ],
            "recommended_phases": list(report.development_approach.recommended_phases),
            "assumptions": list(report.assumptions),
            "missing_information": list(report.missing_information),
            "planner_hints": list(report.planner_hints),
            "is_fallback": is_fallback,
        }
