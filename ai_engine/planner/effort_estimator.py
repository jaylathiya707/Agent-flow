"""Approximate effort estimation engine for decomposed tasks."""

from ai_engine.planner.schemas import PlannerTask

APPROXIMATION_NOTE = (
    "Effort estimates are approximate planning heuristics (in hours) and should be "
    "calibrated to team experience and scope details."
)


class EffortEstimator:
    """Computes approximate per-task and total effort in hours."""

    def estimate(self, tasks: list[PlannerTask]) -> tuple[list[PlannerTask], float, str]:
        """Return tasks with normalized approximate hours and total hours."""
        updated: list[PlannerTask] = []
        total_hours = 0.0

        for task in tasks:
            if task.subtasks:
                hours = round(sum(max(0.5, st.estimated_hours) for st in task.subtasks), 1)
            else:
                hours = round(max(1.0, task.estimated_hours), 1)
            total_hours += hours
            updated.append(task.model_copy(update={"estimated_hours": hours}))

        return updated, round(total_hours, 1), APPROXIMATION_NOTE
