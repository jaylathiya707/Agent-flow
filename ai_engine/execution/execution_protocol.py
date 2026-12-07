"""Execution protocol: status state machine and deterministic task-to-tool mapping."""

from typing import Any

from ai_engine.execution.schemas import ExecutionStatusLiteral, ExecutionTaskSpec

ALLOWED_STATUS_TRANSITIONS: dict[ExecutionStatusLiteral, frozenset[ExecutionStatusLiteral]] = {
    "QUEUED": frozenset({"RUNNING", "AWAITING_APPROVAL", "CANCELLED", "FAILED"}),
    "RUNNING": frozenset({"SUCCEEDED", "FAILED", "CANCELLED", "AWAITING_APPROVAL"}),
    "AWAITING_APPROVAL": frozenset({"RUNNING", "SUCCEEDED", "FAILED", "CANCELLED"}),
    "FAILED": frozenset({"QUEUED", "RUNNING", "CANCELLED"}),
    "SUCCEEDED": frozenset(),
    "CANCELLED": frozenset(),
}


def can_transition(current: ExecutionStatusLiteral, target: ExecutionStatusLiteral) -> bool:
    """Return True when transitioning from `current` to `target` is valid."""
    return target in ALLOWED_STATUS_TRANSITIONS.get(current, frozenset())


def resolve_task_tool(task: ExecutionTaskSpec) -> tuple[str, dict[str, Any]]:
    """Return the explicit tool+args or synthesize a safe deterministic task verification call."""
    if task.tool_name:
        return task.tool_name, dict(task.tool_arguments)

    summary_payload = {
        "task_id": task.task_id or f"order-{task.execution_order}",
        "title": task.title,
        "execution_order": task.execution_order,
        "has_description": bool(task.description and task.description.strip()),
        "requires_human_approval": task.requires_human_approval,
    }
    return "json_process", {
        "operation": "summarize",
        "data": summary_payload,
    }
