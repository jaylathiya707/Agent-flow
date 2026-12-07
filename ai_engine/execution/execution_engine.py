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


class ExecutionEngine:
    """Executes authorized tasks sequentially via SafeToolRegistry with cancellation and HITL checks."""

    def __init__(self, tool_registry: SafeToolRegistry) -> None:
        self._tool_registry = tool_registry

    def run(
        self,
        tasks: list[ExecutionTaskSpec],
        *,
        attempt_number: int = 1,
        granted_permissions: set[str],
        human_approved: bool = False,
        should_cancel: Callable[[], bool] | None = None,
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

            tool_name, tool_args = resolve_task_tool(task)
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
                        tool_input=tool_args,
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
                tool_res = self._tool_registry.execute(
                    tool_name,
                    tool_args,
                    granted_permissions=granted_permissions,
                    human_approved=human_approved,
                )
                tool_records.append(tool_res)
                completed_count += 1
                task_summary = {
                    "task_id": task.task_id,
                    "task_title": task.title,
                    "tool_name": tool_res.tool_name,
                    "output": tool_res.output,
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
                        tool_input=tool_args,
                        tool_output=tool_res.output,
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
                _emit(
                    "WARNING",
                    "awaiting_human_approval",
                    str(exc),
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
                        tool_input=tool_args,
                        error_message=str(exc),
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
                    error_message=str(exc),
                )
            except ToolExecutionError as exc:
                err_msg = str(exc)
                meta = self._tool_registry._tools.get(tool_name)
                failed_record = ToolInvocationResult(
                    tool_name=tool_name,
                    permission=meta.metadata.permission if meta else "COMPUTE",
                    requires_approval=meta.metadata.requires_approval if meta else False,
                    human_approved=human_approved,
                    success=False,
                    arguments=tool_args,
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
                        tool_input=tool_args,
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
