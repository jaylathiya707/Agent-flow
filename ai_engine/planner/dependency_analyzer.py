"""Directed Acyclic Graph (DAG) dependency validation and topological sorting."""

from collections import deque

from ai_engine.planner.schemas import PlannerTask


class DependencyCycleError(ValueError):
    """Raised when circular task dependencies exist."""


class InvalidDependencyError(ValueError):
    """Raised when a task references a missing or self dependency."""


class DependencyAnalyzer:
    """Validates task dependencies as a DAG and computes topological order."""

    def analyze_and_order(
        self,
        tasks: list[PlannerTask],
    ) -> tuple[list[PlannerTask], list[str]]:
        """Validate DAG invariants and return topologically ordered tasks + IDs."""
        if not tasks:
            return [], []

        task_map: dict[str, PlannerTask] = {}
        original_index: dict[str, int] = {}
        for idx, task in enumerate(tasks):
            if task.temp_id in task_map:
                raise InvalidDependencyError(
                    f"Duplicate task identifier '{task.temp_id}' found."
                )
            task_map[task.temp_id] = task
            original_index[task.temp_id] = idx

        # Validate references & self-dependencies, and build adjacency list (prereq -> dependents).
        adjacency: dict[str, list[str]] = {tid: [] for tid in task_map}
        in_degree: dict[str, int] = {tid: 0 for tid in task_map}
        deduped_deps: dict[str, list[str]] = {}

        for task in tasks:
            seen_deps: list[str] = []
            for dep_id in task.dependencies:
                if dep_id == task.temp_id:
                    raise InvalidDependencyError(
                        f"Task '{task.temp_id}' cannot depend on itself."
                    )
                if dep_id not in task_map:
                    raise InvalidDependencyError(
                        f"Task '{task.temp_id}' references unknown dependency '{dep_id}'."
                    )
                if dep_id not in seen_deps:
                    seen_deps.append(dep_id)
                    adjacency[dep_id].append(task.temp_id)
                    in_degree[task.temp_id] += 1
            deduped_deps[task.temp_id] = seen_deps

        # Kahn's algorithm preserving original input order among zero-in-degree peers.
        queue = deque(
            sorted(
                (tid for tid, deg in in_degree.items() if deg == 0),
                key=lambda tid: original_index[tid],
            )
        )
        ordered_ids: list[str] = []

        while queue:
            current = queue.popleft()
            ordered_ids.append(current)
            newly_ready: list[str] = []
            for neighbor in adjacency[current]:
                in_degree[neighbor] -= 1
                if in_degree[neighbor] == 0:
                    newly_ready.append(neighbor)
            if newly_ready:
                # Re-sort queue deterministically by original index.
                combined = list(queue) + newly_ready
                combined.sort(key=lambda tid: original_index[tid])
                queue = deque(combined)

        if len(ordered_ids) != len(tasks):
            cycle_nodes = [tid for tid, deg in in_degree.items() if deg > 0]
            raise DependencyCycleError(
                f"Circular dependency detected involving tasks: {', '.join(cycle_nodes)}."
            )

        ordered_tasks: list[PlannerTask] = []
        for rank, tid in enumerate(ordered_ids, start=1):
            t = task_map[tid]
            ordered_tasks.append(
                t.model_copy(
                    update={
                        "dependencies": deduped_deps[tid],
                        "execution_order": rank,
                    }
                )
            )

        return ordered_tasks, ordered_ids

    @staticmethod
    def verify_prerequisite_order(tasks: list[PlannerTask]) -> list[str]:
        """Verify that every dependency has a strictly smaller execution_order."""
        order_by_id = {task.temp_id: task.execution_order for task in tasks}
        violations: list[str] = []
        for task in tasks:
            for dep_id in task.dependencies:
                if dep_id not in order_by_id:
                    violations.append(
                        f"Task '{task.temp_id}' depends on missing task '{dep_id}'."
                    )
                elif order_by_id[dep_id] >= task.execution_order:
                    violations.append(
                        f"Task '{task.temp_id}' (order {task.execution_order}) cannot "
                        f"precede or match prerequisite '{dep_id}' (order {order_by_id[dep_id]})."
                    )
        return violations
