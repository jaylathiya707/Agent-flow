"""PlannerAgent orchestrating goal analysis, LLM/fallback generation, DAG, and validation."""

from typing import Any

from ai_engine.planner.dependency_analyzer import DependencyAnalyzer
from ai_engine.planner.effort_estimator import EffortEstimator
from ai_engine.planner.goal_analyzer import GoalAnalyzer
from ai_engine.planner.llm_provider import (
    LLMNotConfiguredError,
    LLMProvider,
    LLMProviderError,
    NullLLMProvider,
)
from ai_engine.planner.plan_validator import PlanValidator
from ai_engine.planner.priority_engine import PriorityEngine
from ai_engine.planner.schemas import (
    GeneratedPlanData,
    GoalAnalysis,
    PlanValidationReport,
    PlannerGenerationResult,
    ResearchContextInput,
)
from ai_engine.planner.task_decomposer import TaskDecomposer


class PlannerAgent:
    """Coordinates modular planning components with deterministic fallback reliability."""

    def __init__(
        self,
        *,
        llm_provider: LLMProvider | None = None,
        goal_analyzer: GoalAnalyzer | None = None,
        task_decomposer: TaskDecomposer | None = None,
        priority_engine: PriorityEngine | None = None,
        effort_estimator: EffortEstimator | None = None,
        dependency_analyzer: DependencyAnalyzer | None = None,
        plan_validator: PlanValidator | None = None,
    ) -> None:
        self._llm_provider = llm_provider or NullLLMProvider()
        self._goal_analyzer = goal_analyzer or GoalAnalyzer()
        self._task_decomposer = task_decomposer or TaskDecomposer()
        self._priority_engine = priority_engine or PriorityEngine()
        self._effort_estimator = effort_estimator or EffortEstimator()
        self._dep_analyzer = dependency_analyzer or DependencyAnalyzer()
        self._validator = plan_validator or PlanValidator(self._dep_analyzer)

    @staticmethod
    def _build_risks(
        analysis: GoalAnalysis,
        *,
        research_context: ResearchContextInput | None = None,
    ) -> list[str]:
        risks = [
            "Scope creep if unclarified functional details are discovered mid-implementation.",
            "Integration regressions without isolated automated test coverage.",
        ]
        goal_lower = analysis.main_objective.lower()
        if any(kw in goal_lower for kw in ("payment", "checkout", "stripe")):
            risks.append(
                "Payment webhook replay or partial failure could leave order states inconsistent."
            )
        if any(kw in goal_lower for kw in ("auth", "admin", "user")):
            risks.append(
                "Insufficient ownership or role checks could expose cross-user data (IDOR/BOLA)."
            )
        if research_context:
            for item in research_context.technical_risks:
                if item.strip() and item.strip() not in risks:
                    risks.append(item.strip())
            for challenge in research_context.implementation_challenges[:3]:
                text = f"Implementation challenge: {challenge.strip()}"
                if challenge.strip() and text not in risks:
                    risks.append(text)
        return risks

    def _generate_deterministic(
        self,
        goal: str,
        analysis: GoalAnalysis,
        *,
        preferred_tech_stack: str | None,
        max_tasks: int,
        fallback_reason: str | None,
        research_context: ResearchContextInput | None = None,
        rag_context: str | None = None,
        tool_context: str | None = None,
    ) -> PlannerGenerationResult:
        milestones, tasks = self._task_decomposer.decompose(
            analysis,
            preferred_tech_stack=preferred_tech_stack,
            max_tasks=max_tasks,
        )
        tasks = self._priority_engine.assign_priorities(tasks)
        tasks, total_hours, effort_note = self._effort_estimator.estimate(tasks)
        ordered_tasks, execution_sequence = self._dep_analyzer.analyze_and_order(tasks)

        title_base = goal.strip().rstrip(".")
        if len(title_base) > 90:
            title_base = f"{title_base[:87].rstrip()}..."
        plan_title = f"{analysis.domain}: {title_base}"[:200]
        plan_summary = (
            f"Structured {len(ordered_tasks)}-task execution plan across "
            f"{len(milestones)} milestones for {analysis.domain} "
            f"(~{total_hours}h approximate effort)."
        )
        if research_context and research_context.report_title:
            plan_summary += (
                f" Informed by research report '{research_context.report_title}'."
            )

        assumptions = list(analysis.assumptions)
        if rag_context and rag_context.strip():
            plan_summary += " Grounded with retrieved workspace knowledge/memory."
            assumptions.append(
                "Execution plan incorporates retrieved workspace knowledge base and long-term memory context."
            )
        if tool_context and tool_context.strip():
            assumptions.append(
                "Planner factored enabled external/safe tool capabilities and prior tool results."
            )

        candidate = GeneratedPlanData(
            plan_title=plan_title,
            plan_summary=plan_summary,
            objective=analysis.main_objective,
            goal_analysis=analysis,
            milestones=milestones,
            tasks=ordered_tasks,
            execution_sequence=execution_sequence,
            risks=self._build_risks(analysis, research_context=research_context),
            assumptions=assumptions,
            effort_note=effort_note,
            total_estimated_hours=total_hours,
        )

        validated, report = self._validator.validate_plan(
            candidate,
            max_tasks_limit=max_tasks,
            repair=True,
        )
        assert validated is not None  # Deterministic generator always yields a valid plan.

        return PlannerGenerationResult(
            plan=validated,
            validation=report,
            provider="deterministic_fallback",
            model_name=None,
            is_fallback=True,
            fallback_reason=fallback_reason,
        )

    def generate_plan(
        self,
        goal: str,
        *,
        constraints: str | None = None,
        preferred_tech_stack: str | None = None,
        max_tasks: int = 12,
        max_tasks_limit: int = 30,
        timeout_seconds: float = 20.0,
        research_context: ResearchContextInput | dict[str, Any] | None = None,
        rag_context: str | None = None,
        tool_context: str | None = None,
    ) -> PlannerGenerationResult:
        """Generate and validate a complete execution plan from a user goal."""
        if max_tasks < 1 or max_tasks > max_tasks_limit:
            raise ValueError(
                f"max_tasks must be between 1 and {max_tasks_limit} (got {max_tasks})."
            )

        parsed_research = (
            research_context
            if isinstance(research_context, ResearchContextInput)
            else (
                ResearchContextInput.model_validate(research_context)
                if research_context is not None
                else None
            )
        )

        analysis = self._goal_analyzer.analyze(
            goal,
            constraints=constraints,
            preferred_tech_stack=preferred_tech_stack,
            research_context=parsed_research,
        )

        fallback_reason: str | None = None
        if not isinstance(self._llm_provider, NullLLMProvider):
            prompt = (
                f"Objective: {analysis.main_objective}\n"
                f"Domain: {analysis.domain}\n"
                f"Constraints: {constraints or 'None specified'}\n"
                f"Preferred Stack: {preferred_tech_stack or 'None specified'}\n"
                f"Max Tasks: {max_tasks}\n"
            )
            if parsed_research is not None:
                prompt += (
                    "\nResearch Context:\n"
                    f"- Summary: {parsed_research.executive_summary or 'N/A'}\n"
                    f"- Recommended Technologies: {'; '.join(parsed_research.recommended_technologies[:6]) or 'N/A'}\n"
                    f"- Challenges: {'; '.join(parsed_research.implementation_challenges[:4]) or 'N/A'}\n"
                    f"- Risks: {'; '.join(parsed_research.technical_risks[:4]) or 'N/A'}\n"
                    f"- Phases: {'; '.join(parsed_research.recommended_phases[:4]) or 'N/A'}\n"
                    f"- Planner Hints: {'; '.join(parsed_research.planner_hints[:4]) or 'N/A'}\n"
                )
            if rag_context and rag_context.strip():
                prompt += f"\nWorkspace Knowledge & Memory Context:\n{rag_context.strip()}\n"
            if tool_context and tool_context.strip():
                prompt += f"\nAvailable External Tools & Tool Outputs:\n{tool_context.strip()}\n"
            try:
                raw_llm_plan = self._llm_provider.generate_structured_plan(
                    prompt,
                    max_tasks=max_tasks,
                    timeout_seconds=timeout_seconds,
                )
                if "goal_analysis" not in raw_llm_plan:
                    raw_llm_plan["goal_analysis"] = analysis.model_dump()
                validated_llm_plan, report = self._validator.validate_plan(
                    raw_llm_plan,
                    max_tasks_limit=max_tasks,
                    repair=True,
                )
                if validated_llm_plan is not None and report.is_valid:
                    return PlannerGenerationResult(
                        plan=validated_llm_plan,
                        validation=report,
                        provider=self._llm_provider.provider_name,
                        model_name=self._llm_provider.model_name,
                        is_fallback=False,
                        fallback_reason=None,
                    )
                fallback_reason = (
                    "External LLM produced an invalid plan: "
                    + "; ".join(report.errors[:2])
                )[:255]
            except LLMNotConfiguredError as exc:
                fallback_reason = str(exc)[:255]
            except LLMProviderError as exc:
                fallback_reason = str(exc)[:255]
        else:
            fallback_reason = "No external LLM API key configured; used deterministic planner."

        return self._generate_deterministic(
            goal,
            analysis,
            preferred_tech_stack=preferred_tech_stack,
            max_tasks=max_tasks,
            fallback_reason=fallback_reason,
            research_context=parsed_research,
            rag_context=rag_context,
            tool_context=tool_context,
        )

    def validate_proposed_plan(
        self,
        raw_plan: dict[str, Any] | GeneratedPlanData,
        *,
        max_tasks_limit: int = 30,
    ) -> tuple[GeneratedPlanData | None, PlanValidationReport]:
        """Strictly validate a proposed or user-edited plan."""
        return self._validator.validate_plan(
            raw_plan,
            max_tasks_limit=max_tasks_limit,
            repair=False,
        )
