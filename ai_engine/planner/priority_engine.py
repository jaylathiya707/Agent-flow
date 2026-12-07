"""Priority assignment engine supporting LOW, MEDIUM, HIGH, and URGENT."""

from ai_engine.planner.schemas import PlannerTask, PriorityLiteral


class PriorityEngine:
    """Determines task priorities from criticality, blocking impact, and milestone."""

    _CRITICAL_KEYWORDS = ("auth", "security", "payment", "schema", "database", "migration")
    _HIGH_KEYWORDS = ("api", "cart", "order", "catalog", "admin", "test", "validation")

    def assign_priorities(self, tasks: list[PlannerTask]) -> list[PlannerTask]:
        """Assign consistent priorities across decomposed tasks."""
        dependents_count: dict[str, int] = {t.temp_id: 0 for t in tasks}
        for task in tasks:
            for dep in task.dependencies:
                if dep in dependents_count:
                    dependents_count[dep] += 1

        updated: list[PlannerTask] = []
        for task in tasks:
            text = f"{task.title} {task.description}".lower()
            blocks_many = dependents_count.get(task.temp_id, 0) >= 2
            has_critical_kw = any(kw in text for kw in self._CRITICAL_KEYWORDS)
            has_high_kw = any(kw in text for kw in self._HIGH_KEYWORDS)

            priority: PriorityLiteral
            if (blocks_many and has_critical_kw) or "payment" in text or "auth" in text:
                priority = "URGENT"
            elif has_critical_kw or blocks_many or has_high_kw:
                priority = "HIGH"
            elif task.milestone_key == "M4" and "documentation" in text:
                priority = "LOW"
            else:
                priority = "MEDIUM"

            updated.append(task.model_copy(update={"priority": priority}))
        return updated
