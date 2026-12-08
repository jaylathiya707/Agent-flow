"""Conditional edge routing functions for the Phase 7 LangGraph StateGraph."""

from ai_engine.orchestration.state import OrchestrationState


def route_after_input_validation(state: OrchestrationState) -> str:
    """Route invalid inputs to final_response, tool requests to tool_preparation, else research."""
    if state.get("cancel_requested"):
        return "final_response"
    if not state.get("input_valid", False):
        return "final_response"
    if state.get("tool_requests") or state.get("use_web_search"):
        return "tool_preparation"
    return "research_agent"


def route_after_tool_preparation(state: OrchestrationState) -> str:
    """Pause for human approval if restricted tools exist, else run or terminate."""
    if state.get("cancel_requested"):
        return "final_response"
    if not state.get("tool_validation_passed", False):
        return "final_response"
    if state.get("tool_approval_required", False) and not state.get("tool_approval_granted", False):
        return "tool_human_approval"
    return "tool_execution"


def route_after_tool_human_approval(state: OrchestrationState) -> str:
    """Execute restricted tools ONLY after explicit human approval; never allow agent self-approval."""
    if state.get("cancel_requested"):
        return "final_response"
    if state.get("approval_decision") == "REJECTED" or state.get("workflow_status") == "REJECTED":
        return "final_response"
    if state.get("tool_approval_granted", False):
        return "tool_execution"
    return "final_response"


def route_after_tool_execution(state: OrchestrationState) -> str:
    """Proceed to Research Agent once requested external tools finish cleanly, else fail."""
    if state.get("cancel_requested"):
        return "final_response"
    if state.get("workflow_status") == "FAILED":
        return "final_response"
    return "research_agent"


def route_after_research(state: OrchestrationState) -> str:
    """Proceed to planner on research success, else terminate cleanly."""
    if state.get("cancel_requested"):
        return "final_response"
    if not state.get("research_succeeded", False) or not state.get("research_report_id"):
        return "final_response"
    return "planner_agent"


def route_after_planner(state: OrchestrationState) -> str:
    """Proceed to plan validation when a draft plan was generated, else terminate."""
    if state.get("cancel_requested"):
        return "final_response"
    if not state.get("planning_session_id"):
        return "final_response"
    return "plan_validation"


def route_after_plan_validation(state: OrchestrationState) -> str:
    """Route valid DRAFT plans to human approval; retry boundedly or terminate if invalid."""
    if state.get("cancel_requested"):
        return "final_response"
    if not state.get("plan_valid", False):
        if not state.get("plan_validation_exhausted", False):
            return "planner_agent"
        return "final_response"
    return "human_approval"


def route_after_human_approval(state: OrchestrationState) -> str:
    """Never bypass human approval: execute ONLY when explicitly approved and DB plan is APPROVED."""
    if state.get("cancel_requested"):
        return "final_response"
    if state.get("approval_decision") == "REJECTED" or state.get("plan_status") == "REJECTED":
        return "final_response"
    if (
        state.get("approval_decision") == "APPROVED"
        and state.get("plan_status") == "APPROVED"
        and not state.get("human_approval_required", True)
    ):
        return "execution_agent"
    return "final_response"


def route_after_execution(state: OrchestrationState) -> str:
    """Verify execution when SUCCEEDED; terminate cleanly on cancellation or failure."""
    if state.get("cancel_requested"):
        return "final_response"
    if state.get("execution_status") == "SUCCEEDED":
        return "result_verification"
    return "final_response"


def route_after_verification(state: OrchestrationState) -> str:
    """Always finish with final_response (reporting either verified success or verification failure)."""
    return "final_response"
