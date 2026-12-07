"""Persistence, ownership, HITL approval, resume, retry, and cancel services for Phase 7 LangGraph Orchestration."""

from datetime import datetime, timezone
import logging
from pathlib import Path
import sys
from typing import Any
import uuid

from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

# Ensure repository root (`ai_engine/`) is importable regardless of working directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.orchestration import (  # noqa: E402
    MultiAgentOrchestrator,
    OrchestrationState,
    SQLAlchemyCheckpointSaver,
)
from app.db.session import get_session_factory  # noqa: E402
from app.models.enums import MemoryScope, WorkflowStatus  # noqa: E402
from app.models.execution import ExecutionSession  # noqa: E402
from app.models.planner import PlanningSession  # noqa: E402
from app.models.workflow import WorkflowCheckpoint, WorkflowRun  # noqa: E402
from app.schemas.execution import (  # noqa: E402
    ExecutionRetryRequest,
    ExecutionStartRequest,
    ExecutionTaskOverride,
)
from app.schemas.memory import AgentMemoryCreate  # noqa: E402
from app.schemas.orchestration import (  # noqa: E402
    WorkflowApproveRequest,
    WorkflowHistoryClearResponse,
    WorkflowListResponse,
    WorkflowRejectRequest,
    WorkflowResumeRequest,
    WorkflowRunRead,
    WorkflowRunSummary,
    WorkflowStartRequest,
)
from app.schemas.planner import (  # noqa: E402
    PlanApproveRequest,
    PlanRejectRequest,
    PlannerGenerateRequest,
    PlannerValidateRequest,
)
from app.schemas.research import ResearchGenerateRequest  # noqa: E402
from app.services import (  # noqa: E402
    execution_service,
    memory_service,
    planner_service,
    research_service,
)
from app.services.memory_service import MemoryValidationError  # noqa: E402
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)

logger = logging.getLogger(__name__)

_ACTIVE_WORKFLOW_STATUSES: tuple[WorkflowStatus, ...] = (
    WorkflowStatus.PENDING,
    WorkflowStatus.RUNNING,
    WorkflowStatus.AWAITING_APPROVAL,
    WorkflowStatus.APPROVED,
)

_TERMINAL_WORKFLOW_STATUSES: tuple[WorkflowStatus, ...] = (
    WorkflowStatus.COMPLETED,
    WorkflowStatus.REJECTED,
    WorkflowStatus.CANCELLED,
)

_DELETABLE_WORKFLOW_STATUSES: tuple[WorkflowStatus, ...] = (
    WorkflowStatus.COMPLETED,
    WorkflowStatus.FAILED,
    WorkflowStatus.REJECTED,
    WorkflowStatus.CANCELLED,
)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class _BackendOrchestrationServiceAdapter:
    """Connects LangGraph nodes directly to AgentFlow backend service modules."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def run_research(
        self,
        *,
        owner_id: str,
        goal: str,
        constraints: str | None,
        preferred_tech_stack: str | None,
        project_id: str | None = None,
        use_rag: bool = True,
    ) -> dict[str, Any]:
        res = research_service.generate_and_save_research(
            self._db,
            owner_id=uuid.UUID(owner_id),
            payload=ResearchGenerateRequest(
                goal=goal,
                constraints=constraints,
                preferred_tech_stack=preferred_tech_stack,
                project_id=uuid.UUID(project_id) if project_id else None,
                use_rag=use_rag,
            ),
        )
        return res.model_dump(mode="json")

    def run_planner(
        self,
        *,
        owner_id: str,
        goal: str,
        constraints: str | None,
        preferred_tech_stack: str | None,
        max_tasks: int,
        research_report_id: str | None,
        project_id: str | None = None,
        use_rag: bool = True,
    ) -> dict[str, Any]:
        plan = planner_service.generate_and_save_plan(
            self._db,
            owner_id=uuid.UUID(owner_id),
            payload=PlannerGenerateRequest(
                goal=goal,
                constraints=constraints,
                preferred_tech_stack=preferred_tech_stack,
                max_tasks=max_tasks,
                research_report_id=(
                    uuid.UUID(research_report_id) if research_report_id else None
                ),
                project_id=uuid.UUID(project_id) if project_id else None,
                use_rag=use_rag,
            ),
        )
        return plan.model_dump(mode="json")

    def validate_plan(
        self,
        *,
        plan_payload: dict[str, Any],
        max_tasks: int,
    ) -> dict[str, Any]:
        req = PlannerValidateRequest(
            plan_title=plan_payload.get("plan_title", "Proposed Plan"),
            plan_summary=plan_payload.get("plan_summary", ""),
            objective=plan_payload.get("objective", ""),
            goal_analysis=plan_payload.get("goal_analysis"),
            milestones=list(plan_payload.get("milestones", [])),
            tasks=list(plan_payload.get("tasks", [])),
            risks=list(plan_payload.get("risks", [])),
            assumptions=list(plan_payload.get("assumptions", [])),
            max_tasks=max_tasks,
        )
        report = planner_service.validate_proposed_plan(req)
        return report.model_dump(mode="json")

    def get_plan_state(
        self,
        *,
        owner_id: str,
        planning_session_id: str,
    ) -> dict[str, Any]:
        plan = planner_service.get_planning_session(
            self._db,
            uuid.UUID(planning_session_id),
            owner_id=uuid.UUID(owner_id),
        )
        dumped = plan.model_dump(mode="json")
        return {
            "status": plan.status.value,
            "approved_project_id": (
                str(plan.approved_project_id) if plan.approved_project_id else None
            ),
            "plan_payload": dumped,
        }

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
        overrides = (
            [ExecutionTaskOverride.model_validate(item) for item in task_overrides]
            if task_overrides
            else None
        )
        exec_read = execution_service.start_execution(
            self._db,
            owner_id=uuid.UUID(owner_id),
            payload=ExecutionStartRequest(
                planning_session_id=uuid.UUID(planning_session_id),
                granted_permissions=granted_permissions,  # type: ignore[arg-type]
                max_retries=max_retries,
                task_overrides=overrides,
                human_approved=human_approved,
            ),
        )
        return exec_read.model_dump(mode="json")

    def retry_execution(
        self,
        *,
        owner_id: str,
        execution_session_id: str,
        human_approved: bool,
        task_overrides: list[dict[str, Any]] | None,
    ) -> dict[str, Any]:
        overrides = (
            [ExecutionTaskOverride.model_validate(item) for item in task_overrides]
            if task_overrides
            else None
        )
        exec_read = execution_service.retry_execution(
            self._db,
            uuid.UUID(execution_session_id),
            owner_id=uuid.UUID(owner_id),
            payload=ExecutionRetryRequest(
                human_approved=human_approved,
                task_overrides=overrides,
            ),
        )
        return exec_read.model_dump(mode="json")

    def get_execution_details(
        self,
        *,
        owner_id: str,
        execution_session_id: str,
    ) -> dict[str, Any]:
        exec_read = execution_service.get_execution_session(
            self._db,
            uuid.UUID(execution_session_id),
            owner_id=uuid.UUID(owner_id),
        )
        return exec_read.model_dump(mode="json")


def _build_orchestrator(
    db: Session,
    *,
    services: Any | None = None,
) -> MultiAgentOrchestrator:
    adapter = services or _BackendOrchestrationServiceAdapter(db)
    checkpointer = SQLAlchemyCheckpointSaver(
        session_factory=get_session_factory(),
        checkpoint_model=WorkflowCheckpoint,
    )
    return MultiAgentOrchestrator(adapter, checkpointer=checkpointer)


def _get_owned_workflow_or_raise(
    db: Session,
    workflow_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> WorkflowRun:
    row = db.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.id == workflow_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise ResourceNotFoundError(f"Workflow '{workflow_id}' was not found.")
    if row.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this workflow.")
    return row


def _serialize_workflow(row: WorkflowRun) -> WorkflowRunRead:
    return WorkflowRunRead(
        id=row.id,
        owner_id=row.owner_id,
        original_goal=row.original_goal,
        constraints=row.constraints,
        preferred_tech_stack=row.preferred_tech_stack,
        max_tasks=row.max_tasks,
        granted_permissions=list(row.granted_permissions_json or []),
        current_stage=row.current_stage,
        workflow_status=row.workflow_status,
        research_report_id=row.research_report_id,
        planning_session_id=row.planning_session_id,
        execution_session_id=row.execution_session_id,
        approved_project_id=row.approved_project_id,
        human_approval_required=row.human_approval_required,
        approval_decision=row.approval_decision,
        rejection_reason=row.rejection_reason,
        cancel_requested=row.cancel_requested,
        retry_count=row.retry_count,
        max_retries=row.max_retries,
        research_summary=row.research_summary_json,
        plan_summary=row.plan_summary_json,
        execution_summary=row.execution_summary_json,
        messages=list(row.messages_json or []),
        errors=list(row.errors_json or []),
        stage_history=list(row.stage_history_json or []),
        final_result=dict(row.final_result_json or {}),
        started_at=_as_utc(row.started_at),
        completed_at=_as_utc(row.completed_at),
        created_at=_as_utc(row.created_at) or _now_utc(),
        updated_at=_as_utc(row.updated_at) or _now_utc(),
    )


def _sync_workflow_from_state(row: WorkflowRun, state: dict[str, Any]) -> None:
    """Persist safe LangGraph output fields back onto `WorkflowRun`."""
    if state.get("research_report_id"):
        row.research_report_id = uuid.UUID(str(state["research_report_id"]))
    if state.get("planning_session_id"):
        row.planning_session_id = uuid.UUID(str(state["planning_session_id"]))
    if state.get("execution_session_id"):
        row.execution_session_id = uuid.UUID(str(state["execution_session_id"]))
    if state.get("approved_project_id"):
        row.approved_project_id = uuid.UUID(str(state["approved_project_id"]))

    if state.get("current_stage"):
        row.current_stage = str(state["current_stage"])
    if state.get("workflow_status"):
        row.workflow_status = WorkflowStatus(str(state["workflow_status"]))

    if "human_approval_required" in state:
        row.human_approval_required = bool(state["human_approval_required"])
    if "approval_decision" in state:
        row.approval_decision = state["approval_decision"]
    if "rejection_reason" in state:
        row.rejection_reason = state["rejection_reason"]
    if "cancel_requested" in state:
        row.cancel_requested = bool(state["cancel_requested"])
    if "retry_count" in state:
        row.retry_count = int(state["retry_count"])

    if "research_summary" in state and state["research_summary"] is not None:
        row.research_summary_json = state["research_summary"]
    if "plan_summary" in state and state["plan_summary"] is not None:
        row.plan_summary_json = state["plan_summary"]
    if "execution_summary" in state and state["execution_summary"] is not None:
        row.execution_summary_json = state["execution_summary"]
    if "messages" in state:
        row.messages_json = list(state["messages"] or [])
    if "errors" in state:
        row.errors_json = list(state["errors"] or [])
    if "stage_history" in state:
        row.stage_history_json = list(state["stage_history"] or [])
    if "final_result" in state and state["final_result"] is not None:
        row.final_result_json = dict(state["final_result"])

    if row.workflow_status in (*_TERMINAL_WORKFLOW_STATUSES, WorkflowStatus.FAILED):
        row.completed_at = _now_utc()
    else:
        row.completed_at = None


def _record_workflow_completion_memory(
    db: Session,
    *,
    owner_id: uuid.UUID,
    row: WorkflowRun,
    state: dict[str, Any],
) -> None:
    """Persist a concise secret-free workflow outcome memory on COMPLETED workflows."""
    if row.workflow_status != WorkflowStatus.COMPLETED:
        return
    if not bool(state.get("save_workflow_memory", True)):
        return
    research_title = (row.research_summary_json or {}).get("report_title") or "N/A"
    plan_title = (row.plan_summary_json or {}).get("plan_title") or "N/A"
    exec_status = (row.execution_summary_json or {}).get("status") or "SUCCEEDED"
    project_id = row.approved_project_id
    if state.get("project_id") and project_id is None:
        try:
            project_id = uuid.UUID(str(state["project_id"]))
        except ValueError:
            project_id = None
    content = (
        f"Completed workflow for goal: {row.original_goal}. "
        f"Research: {research_title}. Plan: {plan_title}. Execution: {exec_status}."
    )
    try:
        memory_service.create_memory(
            db,
            owner_id=owner_id,
            payload=AgentMemoryCreate(
                title=f"Workflow Outcome: {row.original_goal[:140]}",
                content=content,
                scope=MemoryScope.WORKFLOW,
                category="workflow_outcome",
                project_id=project_id,
                source_type="workflow",
                source_id=str(row.id),
                tags=["workflow", "completed"],
            ),
        )
    except (MemoryValidationError, Exception) as exc:
        logger.debug("Skipped workflow completion memory capture: %s", exc)


def start_workflow(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowStartRequest,
    services: Any | None = None,
) -> WorkflowRunRead:
    """Create a persistent WorkflowRun and execute LangGraph until completion or HITL pause."""
    normalized_goal = payload.goal.strip()
    existing_active = db.scalar(
        select(WorkflowRun.id).where(
            WorkflowRun.owner_id == owner_id,
            WorkflowRun.original_goal == normalized_goal,
            WorkflowRun.workflow_status.in_(_ACTIVE_WORKFLOW_STATUSES),
        )
    )
    if existing_active is not None:
        raise ConflictError(
            f"An active workflow ('{existing_active}') for this goal is already running or awaiting approval."
        )

    granted_perms = list(dict.fromkeys(payload.granted_permissions))
    overrides_dump = [ov.model_dump(mode="json") for ov in payload.task_overrides]

    workflow = WorkflowRun(
        id=uuid.uuid4(),
        owner_id=owner_id,
        original_goal=normalized_goal,
        constraints=payload.constraints,
        preferred_tech_stack=payload.preferred_tech_stack,
        max_tasks=payload.max_tasks,
        granted_permissions_json=granted_perms,
        task_overrides_json=overrides_dump,
        current_stage="INPUT_VALIDATION",
        workflow_status=WorkflowStatus.PENDING,
        human_approval_required=True,
        retry_count=0,
        max_retries=payload.max_retries,
        started_at=_now_utc(),
    )

    try:
        db.add(workflow)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to create workflow run: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to initialize orchestration workflow.") from exc

    initial_state: OrchestrationState = {
        "workflow_id": str(workflow.id),
        "user_id": str(owner_id),
        "original_goal": normalized_goal,
        "constraints": payload.constraints,
        "preferred_tech_stack": payload.preferred_tech_stack,
        "max_tasks": payload.max_tasks,
        "project_id": str(payload.project_id) if payload.project_id else None,
        "use_rag": payload.use_rag,
        "save_workflow_memory": payload.save_workflow_memory,
        "granted_permissions": granted_perms,
        "task_overrides": overrides_dump,
        "retry_count": 0,
        "max_retries": payload.max_retries,
        "human_approval_required": True,
        "cancel_requested": False,
        "messages": [],
        "stage_history": [],
        "errors": [],
    }

    orchestrator = _build_orchestrator(db, services=services)
    try:
        final_state = orchestrator.start(initial_state)
        refreshed_row = _get_owned_workflow_or_raise(db, workflow.id, owner_id)
        _sync_workflow_from_state(refreshed_row, final_state)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to persist workflow state %s: %s", workflow.id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to persist workflow state.") from exc

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow.id, owner_id))


def list_workflows(
    db: Session,
    *,
    owner_id: uuid.UUID,
    status_filter: WorkflowStatus | None = None,
    limit: int = 20,
    offset: int = 0,
) -> WorkflowListResponse:
    """List paginated WorkflowRuns owned by `owner_id`."""
    filters = [WorkflowRun.owner_id == owner_id]
    if status_filter is not None:
        filters.append(WorkflowRun.workflow_status == status_filter)

    total = db.scalar(select(func.count(WorkflowRun.id)).where(*filters)) or 0
    rows = list(
        db.scalars(
            select(WorkflowRun)
            .where(*filters)
            .order_by(WorkflowRun.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    items = [
        WorkflowRunSummary(
            id=r.id,
            owner_id=r.owner_id,
            original_goal=r.original_goal,
            current_stage=r.current_stage,
            workflow_status=r.workflow_status,
            research_report_id=r.research_report_id,
            planning_session_id=r.planning_session_id,
            execution_session_id=r.execution_session_id,
            approved_project_id=r.approved_project_id,
            human_approval_required=r.human_approval_required,
            approval_decision=r.approval_decision,
            retry_count=r.retry_count,
            max_retries=r.max_retries,
            started_at=_as_utc(r.started_at),
            completed_at=_as_utc(r.completed_at),
            created_at=_as_utc(r.created_at) or _now_utc(),
            updated_at=_as_utc(r.updated_at) or _now_utc(),
        )
        for r in rows
    ]
    return WorkflowListResponse(items=items, total=int(total), limit=limit, offset=offset)


def get_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> WorkflowRunRead:
    """Retrieve full details for an owned WorkflowRun."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    return _serialize_workflow(row)


def approve_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowApproveRequest | None = None,
    services: Any | None = None,
) -> WorkflowRunRead:
    """Approve & revalidate the paused draft plan, creating Project + Tasks without running execution yet."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    if row.workflow_status != WorkflowStatus.AWAITING_APPROVAL or row.planning_session_id is None:
        raise ConflictError(
            f"Workflow '{workflow_id}' cannot be approved in status '{row.workflow_status.value}'."
        )

    plan_approve_payload = (
        PlanApproveRequest(
            project_name=payload.project_name,
            project_description=payload.project_description,
            tasks=payload.tasks,
        )
        if payload
        else None
    )
    approved_res = planner_service.approve_planning_session(
        db,
        row.planning_session_id,
        owner_id=owner_id,
        payload=plan_approve_payload,
    )

    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    row.workflow_status = WorkflowStatus.APPROVED
    row.approval_decision = "APPROVED"
    row.human_approval_required = False
    row.approved_project_id = approved_res.project_id
    row.plan_summary_json = {
        **(row.plan_summary_json or {}),
        "status": approved_res.plan.status.value,
        "approved_project_id": str(approved_res.project_id),
        "project_name": approved_res.project_name,
        "task_count": approved_res.created_task_count,
    }
    now_iso = _now_utc().isoformat()
    row.stage_history_json = [
        *(row.stage_history_json or []),
        {
            "stage": "HUMAN_APPROVAL",
            "status": "APPROVED",
            "message": f"Approved plan and created project '{approved_res.project_name}' ({approved_res.created_task_count} tasks).",
            "timestamp": now_iso,
        },
    ]
    row.messages_json = [
        *(row.messages_json or []),
        {
            "stage": "HUMAN_APPROVAL",
            "role": "approval",
            "content": f"User approved plan '{approved_res.plan.plan_title}'. Ready to resume execution.",
            "timestamp": now_iso,
        },
    ]

    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to record workflow approval %s: %s", workflow_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to approve workflow.") from exc

    if payload and payload.resume_immediately:
        return resume_workflow(db, workflow_id, owner_id=owner_id, services=services)

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))


def reject_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowRejectRequest | None = None,
    services: Any | None = None,
) -> WorkflowRunRead:
    """Reject a paused workflow and its DRAFT plan, preventing any execution."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    if row.workflow_status not in (WorkflowStatus.AWAITING_APPROVAL, WorkflowStatus.APPROVED):
        raise ConflictError(
            f"Workflow '{workflow_id}' cannot be rejected in status '{row.workflow_status.value}'."
        )
    if row.execution_session_id is not None:
        raise ConflictError("Cannot reject a workflow after execution has started.")

    reason = payload.reason.strip() if payload and payload.reason else None
    if row.planning_session_id is not None:
        plan_row = db.get(PlanningSession, row.planning_session_id)
        if plan_row is not None and plan_row.status.value == "DRAFT":
            planner_service.reject_planning_session(
                db,
                row.planning_session_id,
                owner_id=owner_id,
                payload=PlanRejectRequest(reason=reason),
            )

    orchestrator = _build_orchestrator(db, services=services)
    try:
        final_state = orchestrator.resume_from_approval(
            str(workflow_id),
            decision="rejected",
            reason=reason,
        )
        row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
        _sync_workflow_from_state(row, final_state)
        row.workflow_status = WorkflowStatus.REJECTED
        row.approval_decision = "REJECTED"
        row.rejection_reason = reason
        row.completed_at = _now_utc()
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to reject workflow %s: %s", workflow_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to reject workflow.") from exc

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))


def resume_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowResumeRequest | None = None,
    services: Any | None = None,
) -> WorkflowRunRead:
    """Resume an APPROVED workflow (from LangGraph interrupt) or retry a FAILED execution."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)

    if row.cancel_requested or row.workflow_status == WorkflowStatus.CANCELLED:
        raise ConflictError("Cancelled workflows cannot be resumed.")
    if row.workflow_status == WorkflowStatus.REJECTED or row.approval_decision == "REJECTED":
        raise ConflictError("Rejected workflows cannot be executed or resumed.")
    if row.workflow_status == WorkflowStatus.COMPLETED:
        raise ConflictError("Workflow is already completed.")
    if row.workflow_status == WorkflowStatus.AWAITING_APPROVAL:
        raise ConflictError(
            "Workflow is still awaiting human approval. Approve the draft plan before resuming."
        )

    # Extra defense-in-depth check on underlying persisted PlanningSession
    if row.planning_session_id is not None:
        plan_row = db.get(PlanningSession, row.planning_session_id)
        if plan_row is None or plan_row.status.value != "APPROVED":
            raise ConflictError(
                "Linked planning session is not APPROVED; execution is forbidden."
            )

    overrides_dump = (
        [ov.model_dump(mode="json") for ov in payload.task_overrides]
        if payload and payload.task_overrides is not None
        else None
    )
    if overrides_dump is not None:
        row.task_overrides_json = overrides_dump
        db.commit()

    orchestrator = _build_orchestrator(db, services=services)

    if row.workflow_status == WorkflowStatus.APPROVED:
        try:
            final_state = orchestrator.resume_from_approval(
                str(workflow_id),
                decision="approved",
                task_overrides=overrides_dump,
            )
            row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
            _sync_workflow_from_state(row, final_state)
            db.commit()
            _record_workflow_completion_memory(db, owner_id=owner_id, row=row, state=final_state)
        except SQLAlchemyError as exc:
            db.rollback()
            logger.warning("Failed to resume workflow %s: %s", workflow_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to resume approved workflow.") from exc
        return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))

    if row.workflow_status == WorkflowStatus.FAILED and row.execution_session_id is not None:
        if row.retry_count >= row.max_retries:
            raise ConflictError(
                f"Maximum workflow execution retries exceeded ({row.retry_count}/{row.max_retries})."
            )
        try:
            final_state = orchestrator.retry_execution(
                str(workflow_id),
                task_overrides=overrides_dump,
            )
            row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
            _sync_workflow_from_state(row, final_state)
            db.commit()
            _record_workflow_completion_memory(db, owner_id=owner_id, row=row, state=final_state)
        except SQLAlchemyError as exc:
            db.rollback()
            logger.warning("Failed to retry workflow %s: %s", workflow_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to retry workflow execution.") from exc
        return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))

    raise ConflictError(
        f"Workflow '{workflow_id}' in status '{row.workflow_status.value}' cannot be resumed."
    )


def cancel_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> WorkflowRunRead:
    """Safely cancel an active, awaiting-approval, or approved pre-completion workflow."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    if row.workflow_status in _TERMINAL_WORKFLOW_STATUSES:
        raise ConflictError(
            f"Workflow '{workflow_id}' cannot be cancelled in '{row.workflow_status.value}' status."
        )

    if row.execution_session_id is not None:
        exec_row = db.get(ExecutionSession, row.execution_session_id)
        if exec_row is not None and exec_row.status.value in (
            "QUEUED",
            "RUNNING",
            "AWAITING_APPROVAL",
        ):
            execution_service.cancel_execution(
                db,
                row.execution_session_id,
                owner_id=owner_id,
            )
            row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)

    now_iso = _now_utc().isoformat()
    row.cancel_requested = True
    row.workflow_status = WorkflowStatus.CANCELLED
    row.human_approval_required = False
    row.completed_at = _now_utc()
    row.stage_history_json = [
        *(row.stage_history_json or []),
        {
            "stage": row.current_stage,
            "status": "CANCELLED",
            "message": "Workflow cancelled safely by authenticated owner.",
            "timestamp": now_iso,
        },
    ]
    row.messages_json = [
        *(row.messages_json or []),
        {
            "stage": row.current_stage,
            "role": "system",
            "content": "Workflow cancelled by owner.",
            "timestamp": now_iso,
        },
    ]
    row.final_result_json = {
        "workflow_id": str(row.id),
        "status": "CANCELLED",
        "research_report_id": str(row.research_report_id) if row.research_report_id else None,
        "planning_session_id": str(row.planning_session_id) if row.planning_session_id else None,
        "approved_project_id": str(row.approved_project_id) if row.approved_project_id else None,
        "execution_session_id": (
            str(row.execution_session_id) if row.execution_session_id else None
        ),
        "errors": list(row.errors_json or []),
    }

    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to cancel workflow %s: %s", workflow_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to cancel workflow.") from exc

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))


def _ensure_workflow_deletable(row: WorkflowRun) -> None:
    """Block deletion while a workflow is active, awaiting approval, or still cancelling."""
    if row.workflow_status == WorkflowStatus.AWAITING_APPROVAL:
        raise ConflictError(
            "Cannot delete workflow while it is awaiting human approval."
        )
    if row.cancel_requested and row.workflow_status != WorkflowStatus.CANCELLED:
        raise ConflictError(
            "Cannot delete workflow while cancellation is still being processed."
        )
    if row.workflow_status not in _DELETABLE_WORKFLOW_STATUSES:
        raise ConflictError(
            f"Only terminal workflows (COMPLETED, FAILED, REJECTED, CANCELLED) can be deleted (current status: {row.workflow_status.value})."
        )


def _delete_workflows_in_transaction(
    db: Session,
    workflow_ids: list[uuid.UUID],
    *,
    error_message: str,
) -> int:
    """Delete WorkflowCheckpoint rows (checkpoints + pending writes) and WorkflowRun rows atomically.

    Never deletes Projects, Tasks, ResearchReports, PlanningSessions, ExecutionSessions, or Users.
    """
    if not workflow_ids:
        return 0

    thread_ids = [str(wid) for wid in workflow_ids]
    try:
        db.execute(
            delete(WorkflowCheckpoint).where(
                or_(
                    WorkflowCheckpoint.workflow_id.in_(workflow_ids),
                    WorkflowCheckpoint.thread_id.in_(thread_ids),
                )
            )
        )
        result = db.execute(
            delete(WorkflowRun).where(WorkflowRun.id.in_(workflow_ids))
        )
        db.commit()
        return int(result.rowcount or len(workflow_ids))
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete workflows: %s", type(exc).__name__)
        raise ServiceDatabaseError(error_message) from exc


def delete_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete one owned terminal WorkflowRun and its LangGraph checkpoints/pending writes."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    _ensure_workflow_deletable(row)
    _delete_workflows_in_transaction(
        db,
        [row.id],
        error_message="Unable to delete orchestration workflow.",
    )


def clear_workflow_history(
    db: Session,
    *,
    owner_id: uuid.UUID,
) -> WorkflowHistoryClearResponse:
    """Delete all eligible terminal workflows owned by `owner_id`, preserving active & awaiting ones."""
    eligible_ids = list(
        db.scalars(
            select(WorkflowRun.id).where(
                WorkflowRun.owner_id == owner_id,
                WorkflowRun.workflow_status.in_(_DELETABLE_WORKFLOW_STATUSES),
            )
        ).all()
    )
    skipped_active = int(
        db.scalar(
            select(func.count(WorkflowRun.id)).where(
                WorkflowRun.owner_id == owner_id,
                WorkflowRun.workflow_status.notin_(_DELETABLE_WORKFLOW_STATUSES),
            )
        )
        or 0
    )

    deleted_count = _delete_workflows_in_transaction(
        db,
        eligible_ids,
        error_message="Unable to clear workflow history.",
    )
    if deleted_count > 0:
        detail = f"Cleared {deleted_count} completed/terminal workflow record(s)."
        if skipped_active > 0:
            detail += f" Skipped {skipped_active} active or awaiting-approval workflow(s)."
    else:
        detail = (
            "No eligible terminal workflows to clear."
            if skipped_active > 0
            else "Workflow history is already empty."
        )

    return WorkflowHistoryClearResponse(
        deleted_count=deleted_count,
        skipped_active_count=skipped_active,
        detail=detail,
    )
