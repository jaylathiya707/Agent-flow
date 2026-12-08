"""LangGraph node implementations integrating Research, Planner, HITL, Execution, and Verification."""

from datetime import datetime, timezone
import inspect
from typing import Any, Callable, Protocol

from langgraph.types import interrupt

from ai_engine.orchestration.state import OrchestrationState
from ai_engine.tools.schemas import redact_sensitive_text

_ALLOWED_PERMISSIONS: frozenset[str] = frozenset(
    {"COMPUTE", "TRANSFORM", "READ", "WRITE", "DESTRUCTIVE"}
)


def _safe_error_text(exc: Exception) -> str:
    """Format an exception with redacted URL/token secrets and bounded length."""
    cleaned = redact_sensitive_text(str(exc) or "").strip()
    type_name = type(exc).__name__
    if not cleaned:
        return type_name
    return f"{type_name}: {cleaned[:400]}"


def _filter_supported_kwargs(fn: Callable[..., Any], kwargs: dict[str, Any]) -> dict[str, Any]:
    """Pass optional Phase 8 args only when target adapter accepts them."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return kwargs
    params = sig.parameters
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return kwargs
    return {k: v for k, v in kwargs.items() if k in params}


class OrchestrationServiceAdapter(Protocol):
    """Service-layer contract invoked by LangGraph nodes without internal HTTP requests."""

    def run_research(
        self,
        *,
        owner_id: str,
        goal: str,
        constraints: str | None,
        preferred_tech_stack: str | None,
    ) -> dict[str, Any]:
        """Generate and persist a ResearchReport; return summary dict with `id`."""

    def run_planner(
        self,
        *,
        owner_id: str,
        goal: str,
        constraints: str | None,
        preferred_tech_stack: str | None,
        max_tasks: int,
        research_report_id: str | None,
    ) -> dict[str, Any]:
        """Generate and persist a DRAFT PlanningSession; return serialized plan dict."""

    def validate_plan(
        self,
        *,
        plan_payload: dict[str, Any],
        max_tasks: int,
    ) -> dict[str, Any]:
        """Run strict PlanValidator checks without creating Project/Tasks."""

    def get_plan_state(
        self,
        *,
        owner_id: str,
        planning_session_id: str,
    ) -> dict[str, Any]:
        """Load persisted plan status, approved_project_id, and serialized payload."""

    def run_execution(
        self,
        *,
        owner_id: str,
        planning_session_id: str,
        granted_permissions: list[str],
        max_retries: int,
        task_overrides: list[dict[str, Any]] | None,
        human_approved: bool,
    ) -> dict[str, Any]:
        """Start execution for an APPROVED planning session."""

    def retry_execution(
        self,
        *,
        owner_id: str,
        execution_session_id: str,
        human_approved: bool,
        task_overrides: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        """Retry an existing failed execution session within max_retries."""

    def get_execution_details(
        self,
        *,
        owner_id: str,
        execution_session_id: str,
    ) -> dict[str, Any]:
        """Retrieve persisted ExecutionSession status, attempts, and error details."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _stage_entry(stage: str, status: str, message: str) -> list[dict[str, Any]]:
    return [
        {
            "stage": stage,
            "status": status,
            "message": message,
            "timestamp": _now_iso(),
        }
    ]


def _msg_entry(stage: str, role: str, content: str) -> list[dict[str, Any]]:
    return [
        {
            "stage": stage,
            "role": role,
            "content": content,
            "timestamp": _now_iso(),
        }
    ]


class OrchestrationNodes:
    """Factory binding LangGraph workflow node callables to an OrchestrationServiceAdapter."""

    def __init__(self, services: OrchestrationServiceAdapter) -> None:
        self._services = services

    def input_validation(self, state: OrchestrationState) -> dict[str, Any]:
        """Validate workflow inputs and reject secrets, empty goals, or invalid permissions."""
        goal = str(state.get("original_goal") or "").strip()
        max_tasks = int(state.get("max_tasks", 10))
        permissions = [str(p).upper() for p in (state.get("granted_permissions") or [])]

        errors: list[str] = []
        if len(goal) < 10:
            errors.append("Project goal must contain at least 10 non-whitespace characters.")
        elif len(goal) > 2000:
            errors.append("Project goal cannot exceed 2000 characters.")

        if max_tasks < 1 or max_tasks > 30:
            errors.append("max_tasks must be between 1 and 30.")

        invalid_perms = [p for p in permissions if p not in _ALLOWED_PERMISSIONS]
        if invalid_perms:
            errors.append(f"Disallowed tool permission(s): {', '.join(invalid_perms)}.")

        if errors:
            return {
                "current_stage": "INPUT_VALIDATION",
                "workflow_status": "FAILED",
                "input_valid": False,
                "errors": errors,
                "stage_history": _stage_entry(
                    "INPUT_VALIDATION", "FAILED", "; ".join(errors)
                ),
                "messages": _msg_entry(
                    "INPUT_VALIDATION", "validator", f"Validation failed: {'; '.join(errors)}"
                ),
            }

        return {
            "current_stage": "INPUT_VALIDATION",
            "workflow_status": "RUNNING",
            "input_valid": True,
            "granted_permissions": permissions or ["COMPUTE", "TRANSFORM", "READ"],
            "stage_history": _stage_entry(
                "INPUT_VALIDATION", "COMPLETED", "Workflow inputs validated."
            ),
            "messages": _msg_entry(
                "INPUT_VALIDATION", "validator", "Validated goal, limits, and tool permissions."
            ),
        }

    def tool_preparation(self, state: OrchestrationState) -> dict[str, Any]:
        """Identify external tool needs, validate schemas/permissions, and detect HITL gates."""
        owner_id = str(state["user_id"])
        workflow_id = str(state["workflow_id"])
        permissions = list(state.get("granted_permissions") or ["COMPUTE", "TRANSFORM", "READ"])
        requests = [dict(r) for r in (state.get("tool_requests") or [])]
        if state.get("use_web_search") and not any(r.get("tool_id") == "web_search" for r in requests):
            requests.insert(
                0,
                {
                    "tool_id": "web_search",
                    "arguments": {"query": str(state.get("original_goal") or "")[:400], "max_results": 5},
                },
            )

        if not requests or not hasattr(self._services, "prepare_external_tools"):
            return {
                "current_stage": "TOOL_PREPARATION",
                "workflow_status": "RUNNING",
                "tool_validation_passed": True,
                "tool_approval_required": False,
                "tool_approval_granted": True,
                "pending_tool_executions": [],
                "stage_history": _stage_entry(
                    "TOOL_PREPARATION", "SKIPPED", "No external tool execution requested."
                ),
            }

        try:
            prep = self._services.prepare_external_tools(
                owner_id=owner_id,
                workflow_id=workflow_id,
                tool_requests=requests,
                granted_permissions=permissions,
            )
        except Exception as exc:
            err = f"External tool validation failed: {_safe_error_text(exc)}"
            return {
                "current_stage": "TOOL_PREPARATION",
                "workflow_status": "FAILED",
                "tool_validation_passed": False,
                "errors": [err],
                "stage_history": _stage_entry("TOOL_PREPARATION", "FAILED", err),
                "messages": _msg_entry("TOOL_PREPARATION", "tools", err),
            }

        needs_approval = bool(prep.get("approval_required", False))
        pending_items = list(prep.get("pending_items") or [])
        return {
            "current_stage": "TOOL_PREPARATION",
            "workflow_status": "RUNNING",
            "tool_validation_passed": True,
            "tool_approval_required": needs_approval,
            "tool_approval_granted": not needs_approval,
            "pending_tool_executions": pending_items,
            "stage_history": _stage_entry(
                "TOOL_PREPARATION",
                "COMPLETED",
                (
                    f"Prepared {len(pending_items)} tool call(s); human approval required for restricted action(s)."
                    if needs_approval
                    else f"Validated {len(pending_items)} READ tool call(s)."
                ),
            ),
            "messages": _msg_entry(
                "TOOL_PREPARATION",
                "tools",
                f"Prepared {len(pending_items)} external tool request(s).",
            ),
        }

    def tool_human_approval(self, state: OrchestrationState) -> dict[str, Any]:
        """Pause workflow at HITL gate before running WRITE/DESTRUCTIVE external tools."""
        if state.get("cancel_requested"):
            return {
                "current_stage": "TOOL_APPROVAL",
                "workflow_status": "CANCELLED",
                "tool_approval_granted": False,
                "stage_history": _stage_entry(
                    "TOOL_APPROVAL", "CANCELLED", "Cancelled prior to restricted tool approval."
                ),
            }

        resume_data = interrupt(
            {
                "stage": "TOOL_APPROVAL",
                "type": "tool_approval",
                "workflow_id": state.get("workflow_id"),
                "pending_tools": state.get("pending_tool_executions", []),
                "message": "Explicit human approval is required before executing restricted external tool(s).",
            }
        )
        decision = "REJECTED"
        reason = None
        if isinstance(resume_data, dict):
            decision = str(resume_data.get("decision") or "REJECTED").strip().upper()
            reason = resume_data.get("reason")

        if decision in ("APPROVED", "APPROVE"):
            return {
                "current_stage": "TOOL_APPROVAL",
                "workflow_status": "RUNNING",
                "tool_approval_required": False,
                "tool_approval_granted": True,
                "human_approval_required": False,
                "stage_history": _stage_entry(
                    "TOOL_APPROVAL",
                    "APPROVED",
                    "Human approved restricted external tool invocation(s).",
                ),
                "messages": _msg_entry(
                    "TOOL_APPROVAL",
                    "approval",
                    "User approved restricted external tool execution.",
                ),
            }

        reject_msg = reason or "Restricted external tool execution rejected by user."
        return {
            "current_stage": "TOOL_APPROVAL",
            "workflow_status": "REJECTED",
            "tool_approval_granted": False,
            "approval_decision": "REJECTED",
            "rejection_reason": reject_msg,
            "stage_history": _stage_entry("TOOL_APPROVAL", "REJECTED", reject_msg),
            "messages": _msg_entry("TOOL_APPROVAL", "approval", reject_msg),
        }

    def tool_execution(self, state: OrchestrationState) -> dict[str, Any]:
        """Execute validated/authorized external tools and pass structured outputs to agents."""
        owner_id = str(state["user_id"])
        workflow_id = str(state["workflow_id"])
        pending_items = list(state.get("pending_tool_executions") or [])
        if not pending_items or not hasattr(self._services, "execute_prepared_tools"):
            return {
                "current_stage": "TOOL_EXECUTION",
                "workflow_status": "RUNNING",
                "tool_results": [],
            }

        try:
            results = self._services.execute_prepared_tools(
                owner_id=owner_id,
                workflow_id=workflow_id,
                pending_items=pending_items,
                human_approved=bool(state.get("tool_approval_granted", False)),
            )
            return {
                "current_stage": "TOOL_EXECUTION",
                "workflow_status": "RUNNING",
                "tool_results": results,
                "stage_history": _stage_entry(
                    "TOOL_EXECUTION",
                    "COMPLETED",
                    f"Executed {len(results)} external tool call(s) safely.",
                ),
                "messages": _msg_entry(
                    "TOOL_EXECUTION",
                    "tools",
                    f"Completed {len(results)} external tool invocation(s); passing results downstream.",
                ),
            }
        except Exception as exc:
            err = f"External tool execution failed: {_safe_error_text(exc)}"
            return {
                "current_stage": "TOOL_EXECUTION",
                "workflow_status": "FAILED",
                "errors": [err],
                "stage_history": _stage_entry("TOOL_EXECUTION", "FAILED", err),
                "messages": _msg_entry("TOOL_EXECUTION", "tools", err),
            }

    def research_agent(self, state: OrchestrationState) -> dict[str, Any]:
        """Run Research Agent with controlled single retry before reporting failure."""
        owner_id = str(state["user_id"])
        goal = str(state["original_goal"])
        constraints = state.get("constraints")
        preferred_stack = state.get("preferred_tech_stack")
        project_id = state.get("project_id")
        use_rag = bool(state.get("use_rag", True))

        last_err: str | None = None
        for attempt in range(2):
            try:
                research_kwargs = _filter_supported_kwargs(
                    self._services.run_research,
                    {
                        "owner_id": owner_id,
                        "goal": goal,
                        "constraints": constraints,
                        "preferred_tech_stack": preferred_stack,
                        "project_id": project_id,
                        "use_rag": use_rag,
                        "use_web_search": bool(state.get("use_web_search", False)),
                    },
                )
                report = self._services.run_research(**research_kwargs)
                summary = {
                    "id": str(report["id"]),
                    "report_title": report["report_title"],
                    "domain": report["domain"],
                    "executive_summary": report["executive_summary"],
                    "is_fallback": bool(report.get("is_fallback", True)),
                    "validation_status": report.get("validation_status", "VALID"),
                    "recommendation_count": len(report.get("technology_recommendations", [])),
                    "risk_count": len(report.get("technical_risks", [])),
                }
                mode_label = (
                    "offline deterministic fallback"
                    if summary["is_fallback"]
                    else "configured LLM provider"
                )
                return {
                    "current_stage": "RESEARCH",
                    "workflow_status": "RUNNING",
                    "research_report_id": summary["id"],
                    "research_summary": summary,
                    "research_succeeded": True,
                    "stage_history": _stage_entry(
                        "RESEARCH",
                        "COMPLETED",
                        f"Generated research report '{summary['report_title']}' ({mode_label}).",
                    ),
                    "messages": _msg_entry(
                        "RESEARCH",
                        "research",
                        f"Completed research in domain '{summary['domain']}' using {mode_label}.",
                    ),
                }
            except Exception as exc:
                last_err = _safe_error_text(exc)

        err_msg = f"Research Agent failed: {last_err}"
        return {
            "current_stage": "RESEARCH",
            "workflow_status": "FAILED",
            "research_succeeded": False,
            "errors": [err_msg],
            "stage_history": _stage_entry("RESEARCH", "FAILED", err_msg),
            "messages": _msg_entry("RESEARCH", "research", err_msg),
        }

    def planner_agent(self, state: OrchestrationState) -> dict[str, Any]:
        """Run Intelligent Planner Agent grounded in the Research Report."""
        owner_id = str(state["user_id"])
        goal = str(state["original_goal"])
        constraints = state.get("constraints")
        preferred_stack = state.get("preferred_tech_stack")
        max_tasks = int(state.get("max_tasks", 10))
        research_id = state.get("research_report_id")
        project_id = state.get("project_id")
        use_rag = bool(state.get("use_rag", True))

        try:
            planner_kwargs = _filter_supported_kwargs(
                self._services.run_planner,
                {
                    "owner_id": owner_id,
                    "goal": goal,
                    "constraints": constraints,
                    "preferred_tech_stack": preferred_stack,
                    "max_tasks": max_tasks,
                    "research_report_id": research_id,
                    "project_id": project_id,
                    "use_rag": use_rag,
                    "tool_execution_ids": [
                        r["execution_id"]
                        for r in (state.get("tool_results") or [])
                        if isinstance(r, dict) and r.get("execution_id")
                    ],
                },
            )
            plan = self._services.run_planner(**planner_kwargs)
            summary = {
                "id": str(plan["id"]),
                "plan_title": plan["plan_title"],
                "plan_summary": plan["plan_summary"],
                "status": plan["status"],
                "validation_status": plan["validation_status"],
                "task_count": len(plan.get("tasks", [])),
                "total_estimated_hours": float(plan.get("total_estimated_hours", 0.0)),
                "is_fallback": bool(plan.get("is_fallback", True)),
            }
            return {
                "current_stage": "PLANNING",
                "workflow_status": "RUNNING",
                "planning_session_id": summary["id"],
                "plan_summary": summary,
                "plan_status": str(plan["status"]),
                "stage_history": _stage_entry(
                    "PLANNING",
                    "COMPLETED",
                    f"Generated {summary['task_count']}-task DRAFT plan '{summary['plan_title']}'.",
                ),
                "messages": _msg_entry(
                    "PLANNING",
                    "planner",
                    f"Created DRAFT plan '{summary['plan_title']}' ({summary['task_count']} tasks).",
                ),
            }
        except Exception as exc:
            err_msg = f"Planner Agent failed: {_safe_error_text(exc)}"
            return {
                "current_stage": "PLANNING",
                "workflow_status": "FAILED",
                "errors": [err_msg],
                "stage_history": _stage_entry("PLANNING", "FAILED", err_msg),
                "messages": _msg_entry("PLANNING", "planner", err_msg),
            }

    def plan_validation(self, state: OrchestrationState) -> dict[str, Any]:
        """Validate the generated plan DAG, priorities, effort estimates, and max task limit."""
        owner_id = str(state["user_id"])
        planning_id = state.get("planning_session_id")
        max_tasks = int(state.get("max_tasks", 10))
        if not planning_id:
            err = "Cannot validate plan: missing planning_session_id."
            return {
                "current_stage": "PLAN_VALIDATION",
                "workflow_status": "FAILED",
                "plan_valid": False,
                "plan_validation_exhausted": True,
                "errors": [err],
                "stage_history": _stage_entry("PLAN_VALIDATION", "FAILED", err),
            }

        plan_state = self._services.get_plan_state(
            owner_id=owner_id,
            planning_session_id=str(planning_id),
        )
        validation = self._services.validate_plan(
            plan_payload=plan_state["plan_payload"],
            max_tasks=max_tasks,
        )

        if not validation.get("is_valid", False):
            retry_count = int(state.get("retry_count", 0))
            max_retries = int(state.get("max_retries", 2))
            err_list = [str(e) for e in validation.get("errors", [])] or [
                "Plan failed structural validation."
            ]
            if retry_count < max_retries:
                next_retry = retry_count + 1
                msg = (
                    f"Plan validation failed ({'; '.join(err_list)}); "
                    f"triggering controlled regeneration {next_retry}/{max_retries}."
                )
                return {
                    "current_stage": "PLAN_VALIDATION",
                    "workflow_status": "RUNNING",
                    "plan_valid": False,
                    "plan_validation_exhausted": False,
                    "retry_count": next_retry,
                    "stage_history": _stage_entry("PLAN_VALIDATION", "RETRYING", msg),
                    "messages": _msg_entry("PLAN_VALIDATION", "validator", msg),
                }

            return {
                "current_stage": "PLAN_VALIDATION",
                "workflow_status": "FAILED",
                "plan_valid": False,
                "plan_validation_exhausted": True,
                "errors": err_list,
                "stage_history": _stage_entry(
                    "PLAN_VALIDATION", "FAILED", "; ".join(err_list)
                ),
                "messages": _msg_entry(
                    "PLAN_VALIDATION", "validator", f"Plan rejected by validator: {'; '.join(err_list)}"
                ),
            }

        return {
            "current_stage": "PLAN_VALIDATION",
            "workflow_status": "RUNNING",
            "plan_valid": True,
            "plan_validation_exhausted": True,
            "plan_status": plan_state["status"],
            "human_approval_required": plan_state["status"] != "APPROVED",
            "stage_history": _stage_entry(
                "PLAN_VALIDATION", "COMPLETED", f"Plan validated ({validation.get('status', 'VALID')})."
            ),
            "messages": _msg_entry(
                "PLAN_VALIDATION", "validator", "Plan passed DAG, priority, effort, and task-count validation."
            ),
        }

    def human_approval(self, state: OrchestrationState) -> dict[str, Any]:
        """Pause workflow at real LangGraph checkpoint until user approves or rejects."""
        owner_id = str(state["user_id"])
        planning_id = str(state["planning_session_id"])

        plan_state = self._services.get_plan_state(
            owner_id=owner_id,
            planning_session_id=planning_id,
        )

        # Pause using real LangGraph interrupt() while plan is still DRAFT / awaiting user decision
        resume_input = interrupt(
            {
                "workflow_id": state.get("workflow_id"),
                "planning_session_id": planning_id,
                "plan_status": plan_state["status"],
                "message": "Human approval required before creating Project/Task records and executing.",
            }
        )

        decision_raw = (
            resume_input.get("decision")
            if isinstance(resume_input, dict)
            else str(resume_input or "")
        )
        decision = str(decision_raw).strip().upper()
        rejection_reason = (
            resume_input.get("reason") if isinstance(resume_input, dict) else None
        )

        # Re-read authoritative DB plan state after human action
        refreshed_plan = self._services.get_plan_state(
            owner_id=owner_id,
            planning_session_id=planning_id,
        )
        db_status = str(refreshed_plan["status"]).upper()

        if decision in ("REJECTED", "REJECT") or db_status == "REJECTED":
            return {
                "current_stage": "HUMAN_APPROVAL",
                "workflow_status": "REJECTED",
                "human_approval_required": False,
                "approval_decision": "REJECTED",
                "plan_status": "REJECTED",
                "rejection_reason": rejection_reason,
                "stage_history": _stage_entry(
                    "HUMAN_APPROVAL",
                    "REJECTED",
                    "Workflow rejected by user; execution skipped.",
                ),
                "messages": _msg_entry(
                    "HUMAN_APPROVAL", "approval", "Plan rejected by user. Execution prevented."
                ),
            }

        if decision in ("CANCELLED", "CANCEL") or state.get("cancel_requested"):
            return {
                "current_stage": "HUMAN_APPROVAL",
                "workflow_status": "CANCELLED",
                "cancel_requested": True,
                "human_approval_required": False,
                "stage_history": _stage_entry(
                    "HUMAN_APPROVAL", "CANCELLED", "Workflow cancelled at approval checkpoint."
                ),
            }

        if decision not in ("APPROVED", "APPROVE") or db_status != "APPROVED":
            err = (
                f"Cannot execute plan in status '{db_status}'. "
                "Explicit approval creating an APPROVED plan is mandatory."
            )
            return {
                "current_stage": "HUMAN_APPROVAL",
                "workflow_status": "FAILED",
                "human_approval_required": True,
                "plan_status": db_status,
                "errors": [err],
                "stage_history": _stage_entry("HUMAN_APPROVAL", "BLOCKED", err),
                "messages": _msg_entry("HUMAN_APPROVAL", "approval", err),
            }

        # Mandatory re-validation of the approved plan before Execution Agent starts
        revalidation = self._services.validate_plan(
            plan_payload=refreshed_plan["plan_payload"],
            max_tasks=int(state.get("max_tasks", 10)),
        )
        if not revalidation.get("is_valid", False):
            errs = [str(e) for e in revalidation.get("errors", [])] or [
                "Approved plan failed pre-execution revalidation."
            ]
            return {
                "current_stage": "HUMAN_APPROVAL",
                "workflow_status": "FAILED",
                "plan_valid": False,
                "human_approval_required": True,
                "errors": errs,
                "stage_history": _stage_entry("HUMAN_APPROVAL", "FAILED", "; ".join(errs)),
            }

        return {
            "current_stage": "HUMAN_APPROVAL",
            "workflow_status": "RUNNING",
            "human_approval_required": False,
            "approval_decision": "APPROVED",
            "plan_status": "APPROVED",
            "approved_project_id": refreshed_plan.get("approved_project_id"),
            "stage_history": _stage_entry(
                "HUMAN_APPROVAL",
                "APPROVED",
                "Plan approved and revalidated cleanly; handing off to Execution Agent.",
            ),
            "messages": _msg_entry(
                "HUMAN_APPROVAL",
                "approval",
                "Human approval recorded and plan revalidated before execution.",
            ),
        }

    def execution_agent(self, state: OrchestrationState) -> dict[str, Any]:
        """Run or retry the Execution Agent strictly for the APPROVED plan."""
        owner_id = str(state["user_id"])
        planning_id = str(state["planning_session_id"])

        if state.get("cancel_requested"):
            return {
                "current_stage": "EXECUTION",
                "workflow_status": "CANCELLED",
                "stage_history": _stage_entry(
                    "EXECUTION", "CANCELLED", "Execution skipped due to cancellation."
                ),
            }

        if state.get("plan_status") != "APPROVED" or state.get("approval_decision") != "APPROVED":
            err = "Execution blocked: plan has not been explicitly approved."
            return {
                "current_stage": "EXECUTION",
                "workflow_status": "FAILED",
                "errors": [err],
                "stage_history": _stage_entry("EXECUTION", "BLOCKED", err),
            }

        max_retries = int(state.get("max_retries", 2))
        existing_exec_id = state.get("execution_session_id")
        permissions = list(state.get("granted_permissions") or ["COMPUTE", "TRANSFORM", "READ"])
        overrides = state.get("task_overrides")

        try:
            if existing_exec_id and state.get("execution_status") == "FAILED":
                exec_kwargs = _filter_supported_kwargs(
                    self._services.retry_execution,
                    {
                        "owner_id": owner_id,
                        "execution_session_id": str(existing_exec_id),
                        "human_approved": True,
                        "task_overrides": overrides,
                        "workflow_id": str(state.get("workflow_id") or ""),
                    },
                )
                exec_data = self._services.retry_execution(**exec_kwargs)
            else:
                exec_kwargs = _filter_supported_kwargs(
                    self._services.run_execution,
                    {
                        "owner_id": owner_id,
                        "planning_session_id": planning_id,
                        "granted_permissions": permissions,
                        "max_retries": max_retries,
                        "task_overrides": overrides,
                        "human_approved": True,
                        "workflow_id": str(state.get("workflow_id") or ""),
                    },
                )
                exec_data = self._services.run_execution(**exec_kwargs)
        except Exception as exc:
            err = f"Execution Agent error: {_safe_error_text(exc)}"
            return {
                "current_stage": "EXECUTION",
                "workflow_status": "FAILED",
                "execution_status": "FAILED",
                "errors": [err],
                "stage_history": _stage_entry("EXECUTION", "FAILED", err),
                "messages": _msg_entry("EXECUTION", "execution", err),
            }

        exec_status = str(exec_data["status"])
        summary = {
            "id": str(exec_data["id"]),
            "status": exec_status,
            "completed_tasks": int(exec_data.get("completed_tasks", 0)),
            "total_tasks": int(exec_data.get("total_tasks", 0)),
            "retry_count": int(exec_data.get("retry_count", 0)),
            "max_retries": int(exec_data.get("max_retries", max_retries)),
            "error_message": exec_data.get("error_message"),
            "structured_output": exec_data.get("structured_output", {}),
        }

        if exec_status != "SUCCEEDED":
            err = exec_data.get("error_message") or f"Execution ended with status {exec_status}."
            return {
                "current_stage": "EXECUTION",
                "workflow_status": "CANCELLED" if exec_status == "CANCELLED" else "FAILED",
                "execution_session_id": summary["id"],
                "execution_status": exec_status,
                "execution_summary": summary,
                "retry_count": summary["retry_count"],
                "errors": [err] if exec_status != "CANCELLED" else [],
                "stage_history": _stage_entry("EXECUTION", exec_status, err),
                "messages": _msg_entry("EXECUTION", "execution", err),
            }

        return {
            "current_stage": "EXECUTION",
            "workflow_status": "RUNNING",
            "execution_session_id": summary["id"],
            "execution_status": "SUCCEEDED",
            "execution_summary": summary,
            "retry_count": summary["retry_count"],
            "stage_history": _stage_entry(
                "EXECUTION",
                "SUCCEEDED",
                f"Executed {summary['completed_tasks']}/{summary['total_tasks']} task(s) cleanly.",
            ),
            "messages": _msg_entry(
                "EXECUTION",
                "execution",
                f"Execution succeeded across {summary['completed_tasks']} task(s).",
            ),
        }

    def result_verification(self, state: OrchestrationState) -> dict[str, Any]:
        """Verify execution outcome integrity before reporting workflow completion."""
        owner_id = str(state["user_id"])
        execution_id = state.get("execution_session_id")
        if not execution_id:
            err = "Verification failed: missing execution_session_id."
            return {
                "current_stage": "RESULT_VERIFICATION",
                "workflow_status": "FAILED",
                "verification_passed": False,
                "errors": [err],
                "stage_history": _stage_entry("RESULT_VERIFICATION", "FAILED", err),
            }

        details = self._services.get_execution_details(
            owner_id=owner_id,
            execution_session_id=str(execution_id),
        )
        exec_status = str(details.get("status", ""))
        total_tasks = int(details.get("total_tasks", 0))
        completed_tasks = int(details.get("completed_tasks", 0))
        attempts = list(details.get("attempts", []))
        latest_failed = [
            att for att in attempts if str(att.get("status")) in ("FAILED", "CANCELLED")
            and int(att.get("attempt_number", 1)) == int(details.get("retry_count", 0)) + 1
        ]

        issues: list[str] = []
        if exec_status != "SUCCEEDED":
            issues.append(f"Execution status is '{exec_status}', expected 'SUCCEEDED'.")
        if total_tasks <= 0 or completed_tasks != total_tasks:
            issues.append(
                f"Task completion mismatch: {completed_tasks}/{total_tasks} completed."
            )
        if latest_failed:
            issues.append(
                f"{len(latest_failed)} attempt(s) reported FAILED/CANCELLED in final run."
            )
        if details.get("error_message"):
            issues.append(f"Execution reported error: {details['error_message']}")

        if issues:
            msg = "; ".join(issues)
            return {
                "current_stage": "RESULT_VERIFICATION",
                "workflow_status": "FAILED",
                "verification_passed": False,
                "verification_summary": {"passed": False, "issues": issues},
                "errors": issues,
                "stage_history": _stage_entry("RESULT_VERIFICATION", "FAILED", msg),
                "messages": _msg_entry(
                    "RESULT_VERIFICATION", "verifier", f"Verification failed: {msg}"
                ),
            }

        verification_summary = {
            "passed": True,
            "verified_tasks": completed_tasks,
            "total_tasks": total_tasks,
            "execution_status": exec_status,
        }
        return {
            "current_stage": "RESULT_VERIFICATION",
            "workflow_status": "RUNNING",
            "verification_passed": True,
            "verification_summary": verification_summary,
            "stage_history": _stage_entry(
                "RESULT_VERIFICATION",
                "COMPLETED",
                f"Verified all {completed_tasks} executed task outputs.",
            ),
            "messages": _msg_entry(
                "RESULT_VERIFICATION",
                "verifier",
                f"Result verification passed ({completed_tasks}/{total_tasks} tasks).",
            ),
        }

    def final_response(self, state: OrchestrationState) -> dict[str, Any]:
        """Assemble non-secret final workflow summary and authoritative terminal status."""
        if state.get("cancel_requested") or state.get("workflow_status") == "CANCELLED":
            terminal_status = "CANCELLED"
        elif (
            state.get("approval_decision") == "REJECTED"
            or state.get("plan_status") == "REJECTED"
            or state.get("workflow_status") == "REJECTED"
        ):
            terminal_status = "REJECTED"
        elif (
            state.get("verification_passed") is True
            and state.get("execution_status") == "SUCCEEDED"
            and state.get("plan_status") == "APPROVED"
        ):
            terminal_status = "COMPLETED"
        else:
            terminal_status = "FAILED"

        final_result = {
            "workflow_id": state.get("workflow_id"),
            "status": terminal_status,
            "research_report_id": state.get("research_report_id"),
            "planning_session_id": state.get("planning_session_id"),
            "approved_project_id": state.get("approved_project_id"),
            "execution_session_id": state.get("execution_session_id"),
            "tool_results": list(state.get("tool_results") or []),
            "verification": state.get("verification_summary"),
            "execution_summary": state.get("execution_summary"),
            "rejection_reason": state.get("rejection_reason"),
            "errors": list(state.get("errors") or []),
        }
        return {
            "current_stage": "FINAL_RESPONSE",
            "workflow_status": terminal_status,
            "final_result": final_result,
            "stage_history": _stage_entry(
                "FINAL_RESPONSE",
                terminal_status,
                f"Workflow finished with status {terminal_status}.",
            ),
            "messages": _msg_entry(
                "FINAL_RESPONSE",
                "system",
                f"Orchestration concluded with status {terminal_status}.",
            ),
        }
