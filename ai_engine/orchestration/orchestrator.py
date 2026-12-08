"""MultiAgentOrchestrator facade managing workflow start, HITL pause/resume, and retries."""

from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.types import Command

from ai_engine.orchestration.checkpoint import build_checkpointer
from ai_engine.orchestration.graph import build_orchestration_graph
from ai_engine.orchestration.nodes import OrchestrationServiceAdapter
from ai_engine.orchestration.state import OrchestrationState


class MultiAgentOrchestrator:
    """High-level LangGraph workflow runner supporting interrupt/resume checkpoints."""

    def __init__(
        self,
        services: OrchestrationServiceAdapter,
        *,
        checkpointer: BaseCheckpointSaver | None = None,
    ) -> None:
        self._checkpointer = checkpointer or build_checkpointer()
        self._graph = build_orchestration_graph(services, checkpointer=self._checkpointer)

    @staticmethod
    def _thread_config(workflow_id: str) -> RunnableConfig:
        return {"configurable": {"thread_id": str(workflow_id)}}

    @staticmethod
    def _normalize_result(workflow_id: str, raw_state: dict[str, Any]) -> dict[str, Any]:
        """Extract clean state and detect active LangGraph __interrupt__ pauses."""
        interrupts = raw_state.get("__interrupt__")
        cleaned = dict(raw_state)
        if interrupts:
            cleaned["workflow_status"] = "AWAITING_APPROVAL"
            stage = "HUMAN_APPROVAL"
            first = interrupts[0]
            val = getattr(first, "value", None)
            if isinstance(val, dict) and isinstance(val.get("stage"), str):
                stage = str(val["stage"])
            cleaned["current_stage"] = stage
            cleaned["human_approval_required"] = True
        cleaned.setdefault("workflow_id", workflow_id)
        return cleaned

    def start(self, initial_state: OrchestrationState) -> dict[str, Any]:
        """Start a workflow from initial state until completion, failure, or HITL pause."""
        workflow_id = str(initial_state["workflow_id"])
        raw = self._graph.invoke(initial_state, config=self._thread_config(workflow_id))
        return self._normalize_result(workflow_id, raw)

    def resume_from_approval(
        self,
        workflow_id: str,
        *,
        decision: str,
        reason: str | None = None,
        task_overrides: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Resume a workflow paused at the human_approval LangGraph interrupt."""
        resume_payload: dict[str, Any] = {"decision": decision}
        if reason:
            resume_payload["reason"] = reason
        if task_overrides is not None:
            self._graph.update_state(
                self._thread_config(workflow_id),
                {"task_overrides": task_overrides},
            )
        raw = self._graph.invoke(
            Command(resume=resume_payload),
            config=self._thread_config(workflow_id),
        )
        return self._normalize_result(workflow_id, raw)

    def retry_execution(
        self,
        workflow_id: str,
        *,
        task_overrides: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Re-run execution -> result_verification -> final_response using updated state."""
        config = self._thread_config(workflow_id)
        patch: dict[str, Any] = {
            "workflow_status": "RUNNING",
            "errors": [],
        }
        if task_overrides is not None:
            patch["task_overrides"] = task_overrides
        self._graph.update_state(config, patch, as_node="human_approval")
        raw = self._graph.invoke(None, config=config)
        return self._normalize_result(workflow_id, raw)
