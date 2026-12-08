"""Typed shared LangGraph state definition (strictly free of secrets or credentials)."""

from typing import Any, Annotated
from typing_extensions import TypedDict


def _append_unique_or_sequence(
    existing: list[dict[str, Any]] | None,
    new_items: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Reducer that appends incremental log/stage entries safely."""
    base = list(existing or [])
    if not new_items:
        return base
    return base + list(new_items)


def _append_strings(
    existing: list[str] | None,
    new_items: list[str] | None,
) -> list[str]:
    """Reducer that appends error strings without duplicates."""
    base = list(existing or [])
    if not new_items:
        return base
    for item in new_items:
        if item and item not in base:
            base.append(item)
    return base


class OrchestrationState(TypedDict, total=False):
    """Shared typed LangGraph StateGraph state across Research, Planner, and Execution."""

    # Identity & ownership (never store passwords, API keys, or JWTs)
    workflow_id: str
    user_id: str

    # Inputs
    original_goal: str
    constraints: str | None
    preferred_tech_stack: str | None
    max_tasks: int
    project_id: str | None
    use_rag: bool
    save_workflow_memory: bool
    use_web_search: bool
    tool_requests: list[dict[str, Any]]
    granted_permissions: list[str]
    task_overrides: list[dict[str, Any]]

    # Linked persisted entity IDs
    research_report_id: str | None
    planning_session_id: str | None
    execution_session_id: str | None
    approved_project_id: str | None

    # Agent summaries & Phase 9 external tool states
    research_summary: dict[str, Any] | None
    plan_summary: dict[str, Any] | None
    execution_summary: dict[str, Any] | None
    verification_summary: dict[str, Any] | None
    pending_tool_executions: list[dict[str, Any]]
    tool_results: list[dict[str, Any]]
    tool_validation_passed: bool
    tool_approval_required: bool
    tool_approval_granted: bool

    # Control & status tracking
    current_stage: str
    workflow_status: str
    input_valid: bool
    research_succeeded: bool
    plan_valid: bool
    plan_validation_exhausted: bool
    plan_status: str | None
    human_approval_required: bool
    approval_decision: str | None  # "APPROVED" | "REJECTED" | None
    rejection_reason: str | None
    cancel_requested: bool
    execution_status: str | None
    verification_passed: bool

    # Retry accounting
    retry_count: int
    max_retries: int

    # Append-safe logs and stage timeline
    messages: Annotated[list[dict[str, Any]], _append_unique_or_sequence]
    stage_history: Annotated[list[dict[str, Any]], _append_unique_or_sequence]
    errors: Annotated[list[str], _append_strings]

    # Synthesized final output
    final_result: dict[str, Any]
