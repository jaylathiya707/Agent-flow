"""Deterministic step-by-step ExecutionEngine running validated task sequences."""

from collections.abc import Callable
from typing import Any

from ai_engine.execution.execution_protocol import resolve_task_tool
from ai_engine.execution.schemas import (
    ExecutionEngineResult,
    ExecutionEventRecord,
    ExecutionTaskSpec,
    TaskAttemptResult,
    ToolInvocationResult,
)
from ai_engine.execution.tool_registry import (
    SafeToolRegistry,
    ToolApprovalRequiredError,
    ToolExecutionError,
)
from ai_engine.tools.schemas import redact_sensitive_data, redact_sensitive_text


def _execute_via_external_tool(
    executor: Any,
    tool_name: str,
    tool_args: dict[str, Any],
    *,
    granted_permissions: set[str],
    human_approved: bool,
    should_cancel: Callable[[], bool] | None,
) -> ToolInvocationResult:
    """Bridge Phase 9 external tool execution cleanly into ExecutionEngine ToolInvocationResult."""
    from ai_engine.tools import ExternalToolApprovalRequiredError, ExternalToolError

    perms = set(granted_permissions)
    if "COMPUTE" in perms or "TRANSFORM" in perms:
        perms.add("READ")
    try:
        res = executor.execute(
            tool_name,
            tool_args,
            granted_permissions=perms,
            human_approved=human_approved,
            should_cancel=should_cancel,
        )
    except ExternalToolApprovalRequiredError as exc:
        raise ToolApprovalRequiredError(str(exc)) from exc
    except ExternalToolError as exc:
        raise ToolExecutionError(str(exc)) from exc

    mapped_perm = "WRITE" if "WRITE" in perms and not res.success else "READ"
    entry = executor._registry._tools.get(tool_name)
    requires_app = entry.definition.requires_approval if entry else False
    raw_perm = entry.definition.permission_level if entry else mapped_perm
    exec_perm = "WRITE" if raw_perm in {"WRITE", "DESTRUCTIVE"} else "READ"
    if not res.success:
        raise ToolExecutionError(res.error_message or f"External tool '{tool_name}' failed.")
    return ToolInvocationResult(
        tool_name=tool_name,
        permission=exec_perm,  # type: ignore[arg-type]
        requires_approval=requires_app,
        human_approved=human_approved,
        success=True,
        arguments=res.redacted_arguments,
        output=res.output,
        error_message=None,
        duration_ms=res.duration_ms,
    )


class ExecutionEngine:
    """Executes authorized tasks sequentially via SafeToolRegistry with cancellation and HITL checks."""

    def __init__(
        self,
        tool_registry: SafeToolRegistry,
        *,
        external_tool_executor: Any | None = None,
    ) -> None:
        self._tool_registry = tool_registry
        self._external_tool_executor = external_tool_executor

    def run(
        self,
        tasks: list[ExecutionTaskSpec],
        *,
        attempt_number: int = 1,
        granted_permissions: set[str],
        human_approved: bool = False,
        should_cancel: Callable[[], bool] | None = None,
        prior_completed_tasks: dict[int, dict[str, Any]] | None = None,
        on_heartbeat: Callable[[], None] | None = None,
    ) -> ExecutionEngineResult:
        """Execute validated tasks deterministically and capture attempts, logs, and outputs."""
        sorted_tasks = sorted(tasks, key=lambda t: t.execution_order)
        events: list[ExecutionEventRecord] = []
        attempts: list[TaskAttemptResult] = []
        tool_records: list[ToolInvocationResult] = []
        seq = 0

        def _emit(
            level: str,
            event_type: str,
            message: str,
            *,
            task_id: str | None = None,
            details: dict[str, Any] | None = None,
        ) -> None:
            nonlocal seq
            seq += 1
            events.append(
                ExecutionEventRecord(
                    sequence_no=seq,
                    level=level,  # type: ignore[arg-type]
                    event_type=event_type,
                    message=message,
                    task_id=task_id,
                    details=details or {},
                )
            )

        _emit(
            "INFO",
            "execution_started",
            f"Started execution attempt #{attempt_number} across {len(sorted_tasks)} task(s).",
            details={"attempt_number": attempt_number, "total_tasks": len(sorted_tasks)},
        )

        completed_count = 0
        outputs_by_task: list[dict[str, Any]] = []
        skipped_map = prior_completed_tasks or {}

        for task in sorted_tasks:
            if should_cancel is not None and should_cancel():
                _emit(
                    "WARNING",
                    "execution_cancelled",
                    f"Execution cancelled before starting task '{task.title}'.",
                    task_id=task.task_id,
                )
                attempts.append(
                    TaskAttemptResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        execution_order=task.execution_order,
                        attempt_number=attempt_number,
                        status="CANCELLED",
                        tool_name=task.tool_name,
                        tool_input=task.tool_arguments,
                        error_message="Cancelled prior to task execution.",
                    )
                )
                return ExecutionEngineResult(
                    status="CANCELLED",
                    total_tasks=len(sorted_tasks),
                    completed_tasks=completed_count,
                    task_attempts=attempts,
                    tool_records=tool_records,
                    events=events,
                    structured_output={
                        "completed_tasks": completed_count,
                        "total_tasks": len(sorted_tasks),
                        "task_results": outputs_by_task,
                    },
                    error_message="Execution was cancelled by user request.",
                )

            if task.execution_order in skipped_map:
                completed_count += 1
                prior_summary = redact_sensitive_data(skipped_map[task.execution_order])
                if isinstance(prior_summary, dict):
                    outputs_by_task.append(prior_summary)
                _emit(
                    "INFO",
                    "task_skipped_already_succeeded",
                    f"Skipped task '{task.title}' (already SUCCEEDED in prior attempt).",
                    task_id=task.task_id,
                    details={"execution_order": task.execution_order, "reused": True},
                )
                continue

            if on_heartbeat is not None:
                on_heartbeat()

            tool_name, tool_args = resolve_task_tool(task)
            safe_tool_args = redact_sensitive_data(tool_args)
            if not isinstance(safe_tool_args, dict):
                safe_tool_args = {}
            _emit(
                "INFO",
                "task_started",
                f"Running task '{task.title}' with tool '{tool_name}'.",
                task_id=task.task_id,
                details={"tool_name": tool_name, "execution_order": task.execution_order},
            )

            # Check task-level human-in-the-loop requirement
            if task.requires_human_approval and not human_approved:
                msg = (
                    f"Task '{task.title}' requires explicit human approval before tool execution."
                )
                _emit(
                    "WARNING",
                    "awaiting_human_approval",
                    msg,
                    task_id=task.task_id,
                    details={"tool_name": tool_name},
                )
                attempts.append(
                    TaskAttemptResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        execution_order=task.execution_order,
                        attempt_number=attempt_number,
                        status="AWAITING_APPROVAL",
                        tool_name=tool_name,
                        tool_input=safe_tool_args,
                        error_message=msg,
                    )
                )
                return ExecutionEngineResult(
                    status="AWAITING_APPROVAL",
                    total_tasks=len(sorted_tasks),
                    completed_tasks=completed_count,
                    task_attempts=attempts,
                    tool_records=tool_records,
                    events=events,
                    structured_output={
                        "completed_tasks": completed_count,
                        "total_tasks": len(sorted_tasks),
                        "pending_approval_task": task.title,
                        "task_results": outputs_by_task,
                    },
                    error_message=msg,
                )

            try:
                if (
                    self._external_tool_executor is not None
                    and tool_name not in self._tool_registry._tools
                    and tool_name in self._external_tool_executor._registry._tools
                ):
                    tool_res = _execute_via_external_tool(
                        self._external_tool_executor,
                        tool_name,
                        tool_args,
                        granted_permissions=granted_permissions,
                        human_approved=human_approved,
                        should_cancel=should_cancel,
                    )
                else:
                    tool_res = self._tool_registry.execute(
                        tool_name,
                        tool_args,
                        granted_permissions=granted_permissions,
                        human_approved=human_approved,
                    )
                tool_records.append(tool_res)
                completed_count += 1
                safe_output = redact_sensitive_data(tool_res.output)
                if not isinstance(safe_output, dict):
                    safe_output = {"result": safe_output}
                tool_res.arguments = dict(safe_tool_args)
                tool_res.output = safe_output
                task_summary = {
                    "task_id": task.task_id,
                    "task_title": task.title,
                    "tool_name": tool_res.tool_name,
                    "output": safe_output,
                }
                outputs_by_task.append(task_summary)
                attempts.append(
                    TaskAttemptResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        execution_order=task.execution_order,
                        attempt_number=attempt_number,
                        status="SUCCEEDED",
                        tool_name=tool_res.tool_name,
                        tool_input=safe_tool_args,
                        tool_output=safe_output,
                        structured_output=task_summary,
                        tool_record=tool_res,
                    )
                )
                _emit(
                    "INFO",
                    "task_succeeded",
                    f"Completed task '{task.title}' via '{tool_res.tool_name}' ({tool_res.duration_ms} ms).",
                    task_id=task.task_id,
                    details={"duration_ms": tool_res.duration_ms},
                )
            except ToolApprovalRequiredError as exc:
                safe_msg = redact_sensitive_text(str(exc))
                _emit(
                    "WARNING",
                    "awaiting_human_approval",
                    safe_msg,
                    task_id=task.task_id,
                    details={"tool_name": tool_name},
                )
                attempts.append(
                    TaskAttemptResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        execution_order=task.execution_order,
                        attempt_number=attempt_number,
                        status="AWAITING_APPROVAL",
                        tool_name=tool_name,
                        tool_input=safe_tool_args,
                        error_message=safe_msg,
                    )
                )
                return ExecutionEngineResult(
                    status="AWAITING_APPROVAL",
                    total_tasks=len(sorted_tasks),
                    completed_tasks=completed_count,
                    task_attempts=attempts,
                    tool_records=tool_records,
                    events=events,
                    structured_output={
                        "completed_tasks": completed_count,
                        "total_tasks": len(sorted_tasks),
                        "pending_approval_task": task.title,
                        "task_results": outputs_by_task,
                    },
                    error_message=safe_msg,
                )
            except ToolExecutionError as exc:
                err_msg = redact_sensitive_text(str(exc))
                meta = self._tool_registry._tools.get(tool_name)
                failed_record = ToolInvocationResult(
                    tool_name=tool_name,
                    permission=meta.metadata.permission if meta else "COMPUTE",
                    requires_approval=meta.metadata.requires_approval if meta else False,
                    human_approved=human_approved,
                    success=False,
                    arguments=safe_tool_args,
                    output={},
                    error_message=err_msg,
                    duration_ms=0.0,
                )
                tool_records.append(failed_record)
                _emit(
                    "ERROR",
                    "task_failed",
                    f"Task '{task.title}' failed: {err_msg}",
                    task_id=task.task_id,
                    details={"tool_name": tool_name},
                )
                attempts.append(
                    TaskAttemptResult(
                        task_id=task.task_id,
                        task_title=task.title,
                        execution_order=task.execution_order,
                        attempt_number=attempt_number,
                        status="FAILED",
                        tool_name=tool_name,
                        tool_input=safe_tool_args,
                        error_message=err_msg,
                        tool_record=failed_record,
                    )
                )
                return ExecutionEngineResult(
                    status="FAILED",
                    total_tasks=len(sorted_tasks),
                    completed_tasks=completed_count,
                    task_attempts=attempts,
                    tool_records=tool_records,
                    events=events,
                    structured_output={
                        "completed_tasks": completed_count,
                        "total_tasks": len(sorted_tasks),
                        "failed_task": task.title,
                        "task_results": outputs_by_task,
                    },
                    error_message=err_msg,
                )

        _emit(
            "INFO",
            "execution_succeeded",
            f"All {completed_count} task(s) executed cleanly.",
            details={"completed_tasks": completed_count},
        )
        return ExecutionEngineResult(
            status="SUCCEEDED",
            total_tasks=len(sorted_tasks),
            completed_tasks=completed_count,
            task_attempts=attempts,
            tool_records=tool_records,
            events=events,
            structured_output={
                "completed_tasks": completed_count,
                "total_tasks": len(sorted_tasks),
                "task_results": outputs_by_task,
            },
            error_message=None,
        )
