"""Compiled LangGraph StateGraph wiring all 8 orchestration nodes and conditional edges."""

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from ai_engine.orchestration.nodes import OrchestrationNodes, OrchestrationServiceAdapter
from ai_engine.orchestration.routing import (
    route_after_execution,
    route_after_human_approval,
    route_after_input_validation,
    route_after_plan_validation,
    route_after_planner,
    route_after_research,
    route_after_tool_execution,
    route_after_tool_human_approval,
    route_after_tool_preparation,
    route_after_verification,
)
from ai_engine.orchestration.state import OrchestrationState


def build_orchestration_graph(
    services: OrchestrationServiceAdapter,
    *,
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph:
    """Build and compile the AgentFlow LangGraph StateGraph with optional checkpointer."""
    nodes = OrchestrationNodes(services)
    builder = StateGraph(OrchestrationState)

    builder.add_node("input_validation", nodes.input_validation)
    builder.add_node("tool_preparation", nodes.tool_preparation)
    builder.add_node("tool_human_approval", nodes.tool_human_approval)
    builder.add_node("tool_execution", nodes.tool_execution)
    builder.add_node("research_agent", nodes.research_agent)
    builder.add_node("planner_agent", nodes.planner_agent)
    builder.add_node("plan_validation", nodes.plan_validation)
    builder.add_node("human_approval", nodes.human_approval)
    builder.add_node("execution_agent", nodes.execution_agent)
    builder.add_node("result_verification", nodes.result_verification)
    builder.add_node("final_response", nodes.final_response)

    builder.add_edge(START, "input_validation")

    builder.add_conditional_edges(
        "input_validation",
        route_after_input_validation,
        {
            "tool_preparation": "tool_preparation",
            "research_agent": "research_agent",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "tool_preparation",
        route_after_tool_preparation,
        {
            "tool_human_approval": "tool_human_approval",
            "tool_execution": "tool_execution",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "tool_human_approval",
        route_after_tool_human_approval,
        {
            "tool_execution": "tool_execution",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "tool_execution",
        route_after_tool_execution,
        {
            "research_agent": "research_agent",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "research_agent",
        route_after_research,
        {
            "planner_agent": "planner_agent",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "planner_agent",
        route_after_planner,
        {
            "plan_validation": "plan_validation",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "plan_validation",
        route_after_plan_validation,
        {
            "planner_agent": "planner_agent",
            "human_approval": "human_approval",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "human_approval",
        route_after_human_approval,
        {
            "execution_agent": "execution_agent",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "execution_agent",
        route_after_execution,
        {
            "result_verification": "result_verification",
            "final_response": "final_response",
        },
    )
    builder.add_conditional_edges(
        "result_verification",
        route_after_verification,
        {
            "final_response": "final_response",
        },
    )
    builder.add_edge("final_response", END)

    return builder.compile(checkpointer=checkpointer)
