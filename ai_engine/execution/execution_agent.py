"""ExecutionAgent coordinating pre-flight safety validation and deterministic execution."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ai_engine.execution.execution_engine import ExecutionEngine
from ai_engine.execution.execution_validator import (
    ExecutionValidationResult,
    ExecutionValidator,
)
from ai_engine.execution.schemas import (
    ExecutionEngineResult,
    ExecutionTaskSpec,
    ToolDefinitionMetadata,
)
from ai_engine.execution.tool_registry import SafeToolRegistry


class ExecutionAgent:
    """Orchestrates authorized task validation and deterministic tool execution."""

    def __init__(
        self,
        *,
        workspace_root: Path | str,
        max_file_bytes: int = 65536,
        tool_registry: SafeToolRegistry | None = None,
        validator: ExecutionValidator | None = None,
        external_tool_executor: Any | None = None,
    ) -> None:
        self._tool_registry = tool_registry or SafeToolRegistry(
            workspace_root=workspace_root,
            max_file_bytes=max_file_bytes,
        )
        self._validator = validator or ExecutionValidator()
        self._external_tool_executor = external_tool_executor
        self._engine = ExecutionEngine(
            self._tool_registry,
            external_tool_executor=external_tool_executor,
        )

    @property
    def tool_registry(self) -> SafeToolRegistry:
        return self._tool_registry

    def list_available_tools(self) -> list[ToolDefinitionMetadata]:
        """Return safe tools registered for execution."""
        return self._tool_registry.list_tools()

    def validate(
        self,
        tasks: list[ExecutionTaskSpec],
        *,
        granted_permissions: set[str],
        human_approved: bool = False,
        plan_status: str | None = None,
    ) -> ExecutionValidationResult:
        """Run pre-flight checks before creating/starting an execution."""
        return self._validator.validate_tasks(
            tasks,
            tool_registry=self._tool_registry,
            granted_permissions=granted_permissions,
            human_approved=human_approved,
            plan_status=plan_status,
            external_tool_executor=self._external_tool_executor,
        )

    def execute(
        self,
        tasks: list[ExecutionTaskSpec],
        *,
        attempt_number: int = 1,
        granted_permissions: set[str] | None = None,
        human_approved: bool = False,
        plan_status: str | None = None,
        should_cancel: Callable[[], bool] | None = None,
        prior_completed_tasks: dict[int, dict[str, Any]] | None = None,
        on_heartbeat: Callable[[], None] | None = None,
    ) -> ExecutionEngineResult:
        """Validate authorization and execute tasks via ExecutionEngine."""
        perms = granted_permissions if granted_permissions is not None else {
            "COMPUTE",
            "TRANSFORM",
            "READ",
        }
        plan_errors = self._validator.validate_plan_status_for_execution(plan_status)
        if plan_errors:
            raise ValueError("; ".join(plan_errors))
        if not tasks:
            raise ValueError("At least one authorized task is required to execute.")

        return self._engine.run(
            tasks,
            attempt_number=attempt_number,
            granted_permissions=perms,
            human_approved=human_approved,
            should_cancel=should_cancel,
            prior_completed_tasks=prior_completed_tasks,
            on_heartbeat=on_heartbeat,
        )
