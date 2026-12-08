"""Pre-execution validation enforcing plan approval, retry limits, permissions, and tool safety."""

from dataclasses import dataclass, field
from typing import Any

from ai_engine.execution.execution_protocol import resolve_task_tool
from ai_engine.execution.schemas import ExecutionTaskSpec
from ai_engine.execution.tool_registry import SafeToolRegistry, ToolExecutionError


@dataclass(frozen=True)
class ExecutionValidationResult:
    """Structured pre-flight validation report for an Execution Agent run."""

    is_valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    approval_required_task_titles: list[str] = field(default_factory=list)


class ExecutionValidator:
    """Validates execution targets, retry budgets, task lists, and tool safety."""

    def validate_plan_status_for_execution(self, plan_status: str | None) -> list[str]:
        """Reject execution if linked planning session is DRAFT or REJECTED."""
        if plan_status is None:
            return []
        normalized = plan_status.strip().upper()
        if normalized != "APPROVED":
            return [
                f"Cannot execute planning session with status '{normalized}'. "
                "Only APPROVED plans or explicitly authorized project tasks may execute."
            ]
        return []

    def validate_retry_budget(self, *, retry_count: int, max_retries: int) -> list[str]:
        """Ensure retry attempts do not exceed configured max_retries."""
        if retry_count >= max_retries:
            return [
                f"Maximum retry limit reached ({retry_count}/{max_retries}). "
                "Start a new execution after fixing the underlying issue."
            ]
        return []

    def validate_tasks(
        self,
        tasks: list[ExecutionTaskSpec],
        *,
        tool_registry: SafeToolRegistry,
        granted_permissions: set[str],
        human_approved: bool,
        plan_status: str | None = None,
        external_tool_executor: Any | None = None,
    ) -> ExecutionValidationResult:
        """Validate execution plan status, task count, permissions, and safe tool invocations."""
        errors = self.validate_plan_status_for_execution(plan_status)
        warnings: list[str] = []
        approval_needed: list[str] = []

        if not tasks:
            errors.append("At least one authorized task is required to start execution.")

        seen_orders: set[int] = set()
        for task in tasks:
            if not task.title.strip():
                errors.append("Every task queued for execution must have a non-empty title.")
            if task.execution_order in seen_orders:
                warnings.append(f"Duplicate execution_order {task.execution_order} normalized by list order.")
            seen_orders.add(task.execution_order)

            tool_name, tool_args = resolve_task_tool(task)
            if (
                external_tool_executor is not None
                and tool_name not in tool_registry._tools
                and tool_name in external_tool_executor._registry._tools
            ):
                from ai_engine.tools import ExternalToolError

                try:
                    entry = external_tool_executor._registry.get_entry(tool_name)
                    if task.requires_human_approval or (
                        (entry.definition.requires_approval or entry.definition.permission_level in {"WRITE", "DESTRUCTIVE"})
                        and not human_approved
                    ):
                        approval_needed.append(task.title)
                    perms = set(granted_permissions)
                    if "COMPUTE" in perms or "TRANSFORM" in perms:
                        perms.add("READ")
                    external_tool_executor.validate_and_authorize(
                        tool_name,
                        tool_args,
                        granted_permissions=perms,
                        human_approved=True if (entry.definition.requires_approval and not human_approved) else human_approved,
                    )
                except ExternalToolError as exc:
                    errors.append(f"Task '{task.title}': {exc}")
                continue

            try:
                meta = tool_registry.get_tool_metadata(tool_name)
                if task.requires_human_approval or (meta.requires_approval and not human_approved):
                    if not human_approved:
                        approval_needed.append(task.title)
                # Validate schema & path/permission rules regardless of approval gate when WRITE permission absent vs approval needed:
                tool_registry.validate_invocation(
                    tool_name,
                    tool_args,
                    granted_permissions=granted_permissions,
                    human_approved=True if (meta.requires_approval and not human_approved) else human_approved,
                )
            except ToolExecutionError as exc:
                errors.append(f"Task '{task.title}': {exc}")

        return ExecutionValidationResult(
            is_valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            approval_required_task_titles=approval_needed,
        )
