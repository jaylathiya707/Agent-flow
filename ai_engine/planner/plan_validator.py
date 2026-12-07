"""Comprehensive plan validator rejecting or repairing malformed execution plans."""

from typing import Any

from ai_engine.planner.dependency_analyzer import (
    DependencyAnalyzer,
    DependencyCycleError,
    InvalidDependencyError,
)
from ai_engine.planner.schemas import (
    GeneratedPlanData,
    GoalAnalysis,
    PlanValidationReport,
    PlannerMilestone,
    PlannerSubtask,
    PlannerTask,
)

VALID_PRIORITIES: frozenset[str] = frozenset({"LOW", "MEDIUM", "HIGH", "URGENT"})


class PlanValidator:
    """Validates structural, priority, effort, size, and DAG constraints on a plan."""

    def __init__(self, dependency_analyzer: DependencyAnalyzer | None = None) -> None:
        self._dep_analyzer = dependency_analyzer or DependencyAnalyzer()

    def validate_plan(
        self,
        raw_or_plan: GeneratedPlanData | dict[str, Any],
        *,
        max_tasks_limit: int = 30,
        repair: bool = False,
    ) -> tuple[GeneratedPlanData | None, PlanValidationReport]:
        """Validate (and optionally repair) a proposed or generated plan.

        When `repair=False`, rejects invalid titles, empty plans, invalid priorities,
        negative/zero effort, invalid or circular dependencies, ordering violations,
        and excessively large plans without mutating errors away.
        """
        data = (
            raw_or_plan.model_dump()
            if isinstance(raw_or_plan, GeneratedPlanData)
            else dict(raw_or_plan)
        )

        errors: list[str] = []
        warnings: list[str] = []
        repaired_issues: list[str] = []

        raw_tasks = data.get("tasks")
        if not isinstance(raw_tasks, list) or len(raw_tasks) == 0:
            errors.append("Plan must contain at least one task.")
            return None, PlanValidationReport(
                is_valid=False,
                status="INVALID",
                errors=errors,
                warnings=warnings,
                repaired_issues=repaired_issues,
            )

        if len(raw_tasks) > max_tasks_limit:
            if repair:
                raw_tasks = raw_tasks[:max_tasks_limit]
                repaired_issues.append(
                    f"Trimmed plan from {len(data['tasks'])} to {max_tasks_limit} tasks."
                )
            else:
                errors.append(
                    f"Plan contains {len(raw_tasks)} tasks, exceeding maximum allowed ({max_tasks_limit})."
                )

        normalized_tasks: list[PlannerTask] = []
        seen_ids: set[str] = set()

        for idx, raw_task in enumerate(raw_tasks, start=1):
            if not isinstance(raw_task, dict):
                errors.append(f"Task #{idx} must be a JSON object.")
                continue

            temp_id = str(raw_task.get("temp_id") or "").strip()
            if not temp_id:
                if repair:
                    temp_id = f"T{idx}"
                    repaired_issues.append(f"Assigned missing temp_id '{temp_id}' to task #{idx}.")
                else:
                    errors.append(f"Task #{idx} is missing a temp_id.")
                    temp_id = f"__missing_{idx}"

            if temp_id in seen_ids:
                errors.append(f"Duplicate task identifier '{temp_id}'.")
            seen_ids.add(temp_id)

            title = str(raw_task.get("title") or "").strip()
            if not title:
                errors.append(f"Task '{temp_id}' is missing a title.")

            description = str(raw_task.get("description") or "").strip()
            if not description:
                if repair and title:
                    description = f"Complete implementation for {title}."
                    repaired_issues.append(f"Added fallback description for '{temp_id}'.")
                elif not description:
                    warnings.append(f"Task '{temp_id}' has an empty description.")
                    description = title or "Pending description."

            raw_priority = str(raw_task.get("priority") or "").strip().upper()
            if raw_priority not in VALID_PRIORITIES:
                if repair:
                    raw_priority = "MEDIUM"
                    repaired_issues.append(
                        f"Normalized invalid priority on '{temp_id}' to MEDIUM."
                    )
                else:
                    errors.append(
                        f"Task '{temp_id}' has invalid priority '{raw_task.get('priority')}'. "
                        f"Allowed: LOW, MEDIUM, HIGH, URGENT."
                    )
                    raw_priority = "MEDIUM"

            try:
                effort = float(raw_task.get("estimated_hours", 0))
            except (TypeError, ValueError):
                effort = -1.0

            if effort <= 0:
                if repair:
                    effort = 2.0
                    repaired_issues.append(
                        f"Adjusted non-positive estimated_hours on '{temp_id}' to 2.0h."
                    )
                else:
                    errors.append(
                        f"Task '{temp_id}' must have positive estimated_hours (got {raw_task.get('estimated_hours')})."
                    )
                    effort = 1.0

            milestone_key = str(raw_task.get("milestone_key") or "M1").strip() or "M1"
            raw_deps = raw_task.get("dependencies") or []
            deps = [str(d).strip() for d in raw_deps] if isinstance(raw_deps, list) else []

            try:
                exec_order = int(raw_task.get("execution_order", idx))
            except (TypeError, ValueError):
                exec_order = idx

            subtasks: list[PlannerSubtask] = []
            for st in raw_task.get("subtasks") or []:
                if isinstance(st, dict) and str(st.get("title") or "").strip():
                    st_hours = float(st.get("estimated_hours", 1.0) or 1.0)
                    if st_hours <= 0:
                        if repair:
                            st_hours = 1.0
                        else:
                            errors.append(
                                f"Subtask '{st.get('title')}' in '{temp_id}' has non-positive effort."
                            )
                            st_hours = 1.0
                    subtasks.append(
                        PlannerSubtask(
                            title=str(st["title"]).strip(),
                            description=str(st.get("description") or st["title"]).strip(),
                            estimated_hours=st_hours,
                        )
                    )

            if title:
                normalized_tasks.append(
                    PlannerTask(
                        temp_id=temp_id,
                        title=title[:200],
                        description=description,
                        priority=raw_priority,  # type: ignore[arg-type]
                        estimated_hours=round(effort, 2),
                        milestone_key=milestone_key,
                        dependencies=deps,
                        execution_order=max(1, exec_order),
                        requires_human_approval=bool(raw_task.get("requires_human_approval", False)),
                        subtasks=subtasks,
                    )
                )

        if errors:
            return None, PlanValidationReport(
                is_valid=False,
                status="INVALID",
                errors=errors,
                warnings=warnings,
                repaired_issues=repaired_issues,
            )

        # Validate DAG & topological ordering
        try:
            ordered_tasks, ordered_ids = self._dep_analyzer.analyze_and_order(normalized_tasks)
        except (InvalidDependencyError, DependencyCycleError) as exc:
            errors.append(str(exc))
            return None, PlanValidationReport(
                is_valid=False,
                status="INVALID",
                errors=errors,
                warnings=warnings,
                repaired_issues=repaired_issues,
            )

        # If strict mode (repair=False) and caller supplied explicit out-of-order execution_order, report error.
        if not repair and any("execution_order" in raw for raw in raw_tasks if isinstance(raw, dict)):
            order_violations = self._dep_analyzer.verify_prerequisite_order(normalized_tasks)
            if order_violations:
                errors.extend(order_violations)
                return None, PlanValidationReport(
                    is_valid=False,
                    status="INVALID",
                    errors=errors,
                    warnings=warnings,
                    repaired_issues=repaired_issues,
                )
        elif repair:
            before_orders = {t.temp_id: t.execution_order for t in normalized_tasks}
            after_orders = {t.temp_id: t.execution_order for t in ordered_tasks}
            if before_orders != after_orders:
                repaired_issues.append("Reordered tasks into valid topological execution sequence.")

        raw_milestones = data.get("milestones") or []
        milestones: list[PlannerMilestone] = []
        if isinstance(raw_milestones, list) and raw_milestones:
            for seq, m in enumerate(raw_milestones, start=1):
                if isinstance(m, dict) and str(m.get("title") or "").strip():
                    milestones.append(
                        PlannerMilestone(
                            milestone_key=str(m.get("milestone_key") or f"M{seq}").strip(),
                            title=str(m["title"]).strip()[:200],
                            description=str(m.get("description") or m["title"]).strip(),
                            sequence_order=int(m.get("sequence_order") or seq),
                        )
                    )
        if not milestones:
            seen_mkeys = list(dict.fromkeys(t.milestone_key for t in ordered_tasks))
            milestones = [
                PlannerMilestone(
                    milestone_key=mkey,
                    title=f"Milestone {mkey}",
                    description=f"Tasks grouped under {mkey}.",
                    sequence_order=seq,
                )
                for seq, mkey in enumerate(seen_mkeys, start=1)
            ]

        raw_ga = data.get("goal_analysis")
        goal_text = str(data.get("objective") or data.get("plan_title") or "Project Plan").strip()
        if isinstance(raw_ga, dict):
            goal_analysis = GoalAnalysis(
                main_objective=str(raw_ga.get("main_objective") or goal_text),
                domain=str(raw_ga.get("domain") or "Software Engineering"),
                functional_requirements=list(raw_ga.get("functional_requirements") or []),
                technical_requirements=list(raw_ga.get("technical_requirements") or []),
                constraints=list(raw_ga.get("constraints") or []),
                missing_information=list(raw_ga.get("missing_information") or []),
                assumptions=list(raw_ga.get("assumptions") or []),
            )
        else:
            goal_analysis = GoalAnalysis(main_objective=goal_text, domain="Software Engineering")

        total_hours = round(sum(t.estimated_hours for t in ordered_tasks), 1)
        if total_hours > 200:
            warnings.append(
                f"Total approximate effort ({total_hours}h) is high; consider splitting into smaller phases."
            )

        plan_title = str(data.get("plan_title") or goal_text[:120]).strip()[:200]
        plan_summary = str(
            data.get("plan_summary") or f"Execution plan for: {goal_text}"
        ).strip()

        validated_plan = GeneratedPlanData(
            plan_title=plan_title,
            plan_summary=plan_summary,
            objective=goal_text,
            goal_analysis=goal_analysis,
            milestones=milestones,
            tasks=ordered_tasks,
            execution_sequence=ordered_ids,
            risks=[str(r) for r in (data.get("risks") or []) if str(r).strip()],
            assumptions=[str(a) for a in (data.get("assumptions") or []) if str(a).strip()],
            total_estimated_hours=total_hours,
        )

        status: str = "REPAIRED" if repaired_issues else "VALID"
        return validated_plan, PlanValidationReport(
            is_valid=True,
            status=status,  # type: ignore[arg-type]
            errors=[],
            warnings=warnings,
            repaired_issues=repaired_issues,
        )
