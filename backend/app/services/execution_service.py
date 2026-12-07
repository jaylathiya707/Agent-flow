"""Persistence, authorization, lifecycle, cancellation, retry, and tool services for Executions."""

from datetime import datetime, timezone
import logging
from pathlib import Path
import sys
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

# Ensure repository root (`ai_engine/`) is importable regardless of working directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.execution import (  # noqa: E402
    ExecutionAgent,
    ExecutionTaskSpec,
    SafeToolRegistry,
    ToolExecutionError,
    ToolPermissionError,
    ToolSecurityError,
)
from app.core.config import get_settings  # noqa: E402
from app.models.enums import ExecutionStatus, PlanStatus  # noqa: E402
from app.models.execution import (  # noqa: E402
    ExecutionEvent,
    ExecutionSession,
    ExecutionTaskAttempt,
    ToolExecutionRecord,
)
from app.models.planner import PlanningSession  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.task import Task  # noqa: E402
from app.schemas.execution import (  # noqa: E402
    ExecutionEventRead,
    ExecutionEventsResponse,
    ExecutionHistoryClearResponse,
    ExecutionListResponse,
    ExecutionRetryRequest,
    ExecutionSessionRead,
    ExecutionSessionSummary,
    ExecutionStartRequest,
    ExecutionTaskAttemptRead,
    ExecutionTaskOverride,
    ToolExecutionRecordRead,
)
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)
from app.services.project_service import _get_owned_project_or_raise  # noqa: E402
from app.services.task_service import _get_owned_task_or_raise  # noqa: E402

logger = logging.getLogger(__name__)

_ACTIVE_EXECUTION_STATUSES: tuple[ExecutionStatus, ...] = (
    ExecutionStatus.QUEUED,
    ExecutionStatus.RUNNING,
    ExecutionStatus.AWAITING_APPROVAL,
)

_TERMINAL_EXECUTION_STATUSES: tuple[ExecutionStatus, ...] = (
    ExecutionStatus.SUCCEEDED,
    ExecutionStatus.FAILED,
    ExecutionStatus.CANCELLED,
)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolve_user_workspace(owner_id: uuid.UUID) -> Path:
    settings = get_settings()
    base = (
        Path(settings.execution_workspace_root).resolve()
        if settings.execution_workspace_root
        else (REPO_ROOT / "execution_workspaces").resolve()
    )
    user_root = (base / str(owner_id)).resolve()
    user_root.mkdir(parents=True, exist_ok=True)
    return user_root


def build_execution_agent_for_user(owner_id: uuid.UUID) -> ExecutionAgent:
    """Build an ExecutionAgent strictly sandboxed to `owner_id`'s workspace."""
    settings = get_settings()
    return ExecutionAgent(
        workspace_root=_resolve_user_workspace(owner_id),
        max_file_bytes=settings.execution_max_file_bytes,
    )


def _get_owned_execution_or_raise(
    db: Session,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ExecutionSession:
    """Load an ExecutionSession with child relations and verify ownership."""
    stmt = (
        select(ExecutionSession)
        .options(
            selectinload(ExecutionSession.project),
            selectinload(ExecutionSession.attempts),
            selectinload(ExecutionSession.events),
            selectinload(ExecutionSession.tool_records),
        )
        .where(ExecutionSession.id == execution_id)
        .execution_options(populate_existing=True)
    )
    execution = db.scalar(stmt)
    if execution is None:
        raise ResourceNotFoundError(f"Execution session '{execution_id}' was not found.")
    if execution.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this execution session.")
    return execution


def _serialize_event(ev: ExecutionEvent) -> ExecutionEventRead:
    return ExecutionEventRead(
        id=ev.id,
        execution_id=ev.execution_id,
        attempt_id=ev.attempt_id,
        sequence_no=ev.sequence_no,
        level=ev.level,
        event_type=ev.event_type,
        message=ev.message,
        details=dict(ev.details_json or {}),
        created_at=_as_utc(ev.created_at) or datetime.now(timezone.utc),
    )


def _serialize_execution_session(
    execution: ExecutionSession,
    *,
    agent: ExecutionAgent | None = None,
) -> ExecutionSessionRead:
    resolved_agent = agent or build_execution_agent_for_user(execution.owner_id)
    attempts = [
        ExecutionTaskAttemptRead(
            id=att.id,
            execution_id=att.execution_id,
            task_id=att.task_id,
            task_title=att.task_title,
            attempt_number=att.attempt_number,
            execution_order=att.execution_order,
            status=att.status,
            tool_name=att.tool_name,
            tool_input=dict(att.tool_input_json or {}),
            tool_output=dict(att.tool_output_json or {}),
            structured_output=dict(att.structured_output_json or {}),
            error_message=att.error_message,
            started_at=_as_utc(att.started_at),
            completed_at=_as_utc(att.completed_at),
            created_at=_as_utc(att.created_at) or datetime.now(timezone.utc),
            updated_at=_as_utc(att.updated_at) or datetime.now(timezone.utc),
        )
        for att in execution.attempts
    ]
    events = [_serialize_event(ev) for ev in execution.events]
    tool_records = [
        ToolExecutionRecordRead(
            id=rec.id,
            execution_id=rec.execution_id,
            attempt_id=rec.attempt_id,
            tool_name=rec.tool_name,
            permission=rec.permission,
            requires_approval=rec.requires_approval,
            human_approved=rec.human_approved,
            success=rec.success,
            arguments=dict(rec.arguments_json or {}),
            output=dict(rec.output_json or {}),
            error_message=rec.error_message,
            duration_ms=rec.duration_ms,
            created_at=_as_utc(rec.created_at) or datetime.now(timezone.utc),
        )
        for rec in execution.tool_records
    ]

    return ExecutionSessionRead(
        id=execution.id,
        owner_id=execution.owner_id,
        project_id=execution.project_id,
        project_name=execution.project.name if execution.project else None,
        planning_session_id=execution.planning_session_id,
        task_id=execution.task_id,
        status=execution.status,
        granted_permissions=list(execution.granted_permissions_json or []),
        human_approved=execution.human_approved,
        cancel_requested=execution.cancel_requested,
        retry_count=execution.retry_count,
        max_retries=execution.max_retries,
        total_tasks=execution.total_tasks,
        completed_tasks=execution.completed_tasks,
        structured_output=dict(execution.structured_output_json or {}),
        error_message=execution.error_message,
        started_at=_as_utc(execution.started_at),
        completed_at=_as_utc(execution.completed_at),
        created_at=_as_utc(execution.created_at) or datetime.now(timezone.utc),
        updated_at=_as_utc(execution.updated_at) or datetime.now(timezone.utc),
        attempts=attempts,
        events=events,
        tool_records=tool_records,
        available_tools=resolved_agent.list_available_tools(),
    )


def _validate_tool_specs_pre_flight(
    specs: list[ExecutionTaskSpec],
    *,
    agent: ExecutionAgent,
    granted_permissions: set[str],
    human_approved: bool,
    plan_status: str | None = None,
) -> None:
    """Validate authorization, tool schemas, permissions, and paths before running."""
    registry: SafeToolRegistry = agent._tool_registry
    from ai_engine.execution import resolve_task_tool

    plan_errors = agent._validator.validate_plan_status_for_execution(plan_status)
    if plan_errors:
        raise ConflictError("; ".join(plan_errors))
    if not specs:
        raise HTTPException(
            status_code=422,
            detail="At least one authorized task is required to start execution.",
        )

    for spec in specs:
        tool_name, tool_args = resolve_task_tool(spec)
        try:
            meta = registry.get_tool_metadata(tool_name)
            # Validate permission & argument schema + path security upfront;
            # allow human_approved=False for requires_approval tools so the run enters AWAITING_APPROVAL cleanly.
            registry.validate_invocation(
                tool_name,
                tool_args,
                granted_permissions=granted_permissions,
                human_approved=True if meta.requires_approval else human_approved,
            )
        except (ToolPermissionError, ToolSecurityError) as exc:
            raise ForbiddenError(str(exc)) from exc
        except ToolExecutionError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


def _apply_task_overrides(
    base_specs: list[ExecutionTaskSpec],
    overrides: list[ExecutionTaskOverride] | None,
) -> list[ExecutionTaskSpec]:
    if not overrides:
        return base_specs

    specs_by_id = {s.task_id: s for s in base_specs if s.task_id}
    updated = [s.model_copy(deep=True) for s in base_specs]

    for idx, ov in enumerate(overrides):
        if ov.task_id is not None:
            key = str(ov.task_id)
            if key not in specs_by_id:
                raise HTTPException(
                    status_code=422,
                    detail=f"Task override '{ov.task_id}' does not belong to the authorized execution target.",
                )
            for target in updated:
                if target.task_id == key:
                    if ov.tool_name is not None:
                        target.tool_name = ov.tool_name
                    target.tool_arguments = dict(ov.tool_arguments)
                    if ov.requires_human_approval is not None:
                        target.requires_human_approval = ov.requires_human_approval
        else:
            if idx >= len(updated):
                raise HTTPException(
                    status_code=422,
                    detail="Task override index exceeds authorized task list.",
                )
            if ov.tool_name is not None:
                updated[idx].tool_name = ov.tool_name
            updated[idx].tool_arguments = dict(ov.tool_arguments)
            if ov.requires_human_approval is not None:
                updated[idx].requires_human_approval = ov.requires_human_approval

    return updated


def _resolve_target_and_tasks(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: ExecutionStartRequest,
) -> tuple[Project, uuid.UUID | None, uuid.UUID | None, list[ExecutionTaskSpec], str | None]:
    """Verify ownership and approval state, returning Project, link IDs, and ExecutionTaskSpecs."""
    if (
        payload.planning_session_id is None
        and payload.project_id is None
        and payload.task_id is None
    ):
        raise HTTPException(
            status_code=422,
            detail="Provide planning_session_id, project_id, or task_id to start execution.",
        )

    plan_status_str: str | None = None
    planning_session_id: uuid.UUID | None = payload.planning_session_id
    root_task_id: uuid.UUID | None = payload.task_id

    if payload.planning_session_id is not None:
        stmt = (
            select(PlanningSession)
            .options(selectinload(PlanningSession.tasks))
            .where(PlanningSession.id == payload.planning_session_id)
        )
        plan = db.scalar(stmt)
        if plan is None:
            raise ResourceNotFoundError(
                f"Planning session '{payload.planning_session_id}' was not found."
            )
        if plan.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to execute this planning session.")
        plan_status_str = plan.status.value
        if plan.status != PlanStatus.APPROVED or plan.approved_project_id is None:
            raise ConflictError(
                f"Cannot execute planning session with status '{plan.status.value}'. "
                "Only APPROVED plans can be executed."
            )

        project = _get_owned_project_or_raise(db, plan.approved_project_id, owner_id)
        ordered_plan_tasks = sorted(plan.tasks, key=lambda t: t.execution_order)
        approved_task_ids = [t.approved_task_id for t in ordered_plan_tasks if t.approved_task_id]
        tasks_by_id = {
            t.id: t
            for t in db.scalars(select(Task).where(Task.id.in_(approved_task_ids))).all()
        } if approved_task_ids else {}

        specs: list[ExecutionTaskSpec] = []
        for pt in ordered_plan_tasks:
            linked_task = tasks_by_id.get(pt.approved_task_id) if pt.approved_task_id else None
            specs.append(
                ExecutionTaskSpec(
                    task_id=str(linked_task.id) if linked_task else None,
                    title=(linked_task.title if linked_task else pt.title),
                    description=(linked_task.description if linked_task else pt.description),
                    execution_order=pt.execution_order,
                    requires_human_approval=(
                        linked_task.requires_human_approval
                        if linked_task
                        else pt.requires_human_approval
                    ),
                )
            )
        specs = _apply_task_overrides(specs, payload.task_overrides)
        return project, planning_session_id, None, specs, plan_status_str

    if payload.task_id is not None:
        task, project = _get_owned_task_or_raise(db, payload.task_id, owner_id)
        if payload.project_id is not None and payload.project_id != project.id:
            raise HTTPException(
                status_code=422,
                detail="task_id does not belong to the specified project_id.",
            )
        specs = [
            ExecutionTaskSpec(
                task_id=str(task.id),
                title=task.title,
                description=task.description,
                execution_order=1,
                requires_human_approval=task.requires_human_approval,
            )
        ]
        specs = _apply_task_overrides(specs, payload.task_overrides)
        return project, None, root_task_id, specs, None

    assert payload.project_id is not None
    project = _get_owned_project_or_raise(db, payload.project_id, owner_id)
    project_tasks = list(
        db.scalars(
            select(Task)
            .where(Task.project_id == project.id)
            .order_by(Task.created_at.asc())
        ).all()
    )
    specs = [
        ExecutionTaskSpec(
            task_id=str(t.id),
            title=t.title,
            description=t.description,
            execution_order=idx + 1,
            requires_human_approval=t.requires_human_approval,
        )
        for idx, t in enumerate(project_tasks)
    ]
    specs = _apply_task_overrides(specs, payload.task_overrides)
    return project, None, None, specs, None


def _ensure_no_duplicate_active_execution(
    db: Session,
    *,
    owner_id: uuid.UUID,
    project_id: uuid.UUID,
    planning_session_id: uuid.UUID | None,
    task_id: uuid.UUID | None,
) -> None:
    """Prevent duplicate active executions for the exact same plan, task, or project scope."""
    filters = [
        ExecutionSession.owner_id == owner_id,
        ExecutionSession.status.in_(_ACTIVE_EXECUTION_STATUSES),
    ]
    if planning_session_id is not None:
        filters.append(ExecutionSession.planning_session_id == planning_session_id)
    elif task_id is not None:
        filters.append(ExecutionSession.task_id == task_id)
    else:
        filters.extend(
            [
                ExecutionSession.project_id == project_id,
                ExecutionSession.planning_session_id.is_(None),
                ExecutionSession.task_id.is_(None),
            ]
        )

    existing = db.scalar(select(ExecutionSession.id).where(*filters))
    if existing is not None:
        raise ConflictError(
            f"An active execution session ('{existing}') is already in progress or awaiting approval for this target."
        )


def _persist_engine_outcome(
    db: Session,
    *,
    execution: ExecutionSession,
    agent: ExecutionAgent,
    specs: list[ExecutionTaskSpec],
    attempt_number: int,
    starting_event_seq: int,
    should_cancel: bool = False,
) -> None:
    """Run ExecutionEngine and stage attempts, events, and tool records on `execution`."""
    now_start = datetime.now(timezone.utc)
    if execution.started_at is None:
        execution.started_at = now_start
    execution.status = ExecutionStatus.RUNNING

    result = agent.execute(
        specs,
        attempt_number=attempt_number,
        granted_permissions=set(execution.granted_permissions_json or []),
        human_approved=execution.human_approved,
        should_cancel=(lambda: should_cancel or execution.cancel_requested),
    )
    now_end = datetime.now(timezone.utc)

    execution.status = ExecutionStatus(result.status)
    execution.total_tasks = result.total_tasks
    execution.completed_tasks = result.completed_tasks
    execution.structured_output_json = result.structured_output
    execution.error_message = result.error_message
    if execution.status in _TERMINAL_EXECUTION_STATUSES:
        execution.completed_at = now_end
    else:
        execution.completed_at = None

    attempt_id_by_task_str: dict[str, uuid.UUID] = {}
    for att in result.task_attempts:
        att_row = ExecutionTaskAttempt(
            execution_id=execution.id,
            task_id=uuid.UUID(att.task_id) if att.task_id else None,
            task_title=att.task_title[:200],
            attempt_number=att.attempt_number,
            execution_order=att.execution_order,
            status=ExecutionStatus(att.status),
            tool_name=att.tool_name,
            tool_input_json=att.tool_input,
            tool_output_json=att.tool_output,
            structured_output_json=att.structured_output,
            error_message=att.error_message,
            started_at=now_start,
            completed_at=now_end,
        )
        db.add(att_row)
        db.flush()
        if att.task_id:
            attempt_id_by_task_str[att.task_id] = att_row.id

        if att.tool_record is not None:
            db.add(
                ToolExecutionRecord(
                    execution_id=execution.id,
                    attempt_id=att_row.id,
                    owner_id=execution.owner_id,
                    tool_name=att.tool_record.tool_name,
                    permission=att.tool_record.permission,
                    requires_approval=att.tool_record.requires_approval,
                    human_approved=att.tool_record.human_approved,
                    success=att.tool_record.success,
                    arguments_json=att.tool_record.arguments,
                    output_json=att.tool_record.output,
                    error_message=att.tool_record.error_message,
                    duration_ms=att.tool_record.duration_ms,
                )
            )

    for ev in result.events:
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                attempt_id=attempt_id_by_task_str.get(ev.task_id) if ev.task_id else None,
                sequence_no=starting_event_seq + ev.sequence_no,
                level=ev.level,
                event_type=ev.event_type,
                message=ev.message,
                details_json=ev.details,
            )
        )


def start_execution(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: ExecutionStartRequest,
    agent: ExecutionAgent | None = None,
) -> ExecutionSessionRead:
    """Validate ownership/approval/safety and start (or queue) a new ExecutionSession."""
    project, planning_session_id, task_id, specs, plan_status = _resolve_target_and_tasks(
        db,
        owner_id=owner_id,
        payload=payload,
    )
    _ensure_no_duplicate_active_execution(
        db,
        owner_id=owner_id,
        project_id=project.id,
        planning_session_id=planning_session_id,
        task_id=task_id,
    )

    execution_agent = agent or build_execution_agent_for_user(owner_id)
    granted_perms = list(dict.fromkeys(payload.granted_permissions))
    _validate_tool_specs_pre_flight(
        specs,
        agent=execution_agent,
        granted_permissions=set(granted_perms),
        human_approved=payload.human_approved,
        plan_status=plan_status,
    )

    execution = ExecutionSession(
        owner_id=owner_id,
        project_id=project.id,
        planning_session_id=planning_session_id,
        task_id=task_id,
        status=ExecutionStatus.QUEUED,
        granted_permissions_json=granted_perms,
        human_approved=payload.human_approved,
        cancel_requested=False,
        retry_count=0,
        max_retries=payload.max_retries,
        total_tasks=len(specs),
        completed_tasks=0,
        task_specs_json=[s.model_dump() for s in specs],
        structured_output_json={},
    )

    try:
        db.add(execution)
        db.flush()

        if payload.queue_only:
            db.add(
                ExecutionEvent(
                    execution_id=execution.id,
                    attempt_id=None,
                    sequence_no=1,
                    level="INFO",
                    event_type="execution_queued",
                    message=f"Queued execution across {len(specs)} authorized task(s).",
                    details_json={"total_tasks": len(specs)},
                )
            )
        else:
            _persist_engine_outcome(
                db,
                execution=execution,
                agent=execution_agent,
                specs=specs,
                attempt_number=1,
                starting_event_seq=0,
            )

        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to persist execution start: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to start and save execution session.") from exc

    refreshed = _get_owned_execution_or_raise(db, execution.id, owner_id)
    return _serialize_execution_session(refreshed, agent=execution_agent)


def _ensure_execution_deletable(execution: ExecutionSession) -> None:
    """Reject deleting active, running, or cancelling executions."""
    if execution.status == ExecutionStatus.RUNNING:
        raise ConflictError("Cannot delete an execution while it is RUNNING.")
    if execution.cancel_requested and execution.status != ExecutionStatus.CANCELLED:
        raise ConflictError(
            "Cannot delete an execution while cancellation is still being processed."
        )
    if execution.status not in _TERMINAL_EXECUTION_STATUSES:
        raise ConflictError(
            f"Only terminal executions (SUCCEEDED, FAILED, CANCELLED) can be deleted (current status: {execution.status.value})."
        )


def _delete_executions_in_transaction(
    db: Session,
    execution_ids: list[uuid.UUID],
    *,
    error_message: str,
) -> int:
    """Delete execution sessions and dependent execution records in one transaction.

    Never deletes Projects, Tasks, PlanningSessions, ResearchReports, or Users.
    """
    if not execution_ids:
        return 0

    try:
        db.execute(
            delete(ToolExecutionRecord).where(
                ToolExecutionRecord.execution_id.in_(execution_ids)
            )
        )
        db.execute(
            delete(ExecutionEvent).where(ExecutionEvent.execution_id.in_(execution_ids))
        )
        db.execute(
            delete(ExecutionTaskAttempt).where(
                ExecutionTaskAttempt.execution_id.in_(execution_ids)
            )
        )
        result = db.execute(
            delete(ExecutionSession).where(ExecutionSession.id.in_(execution_ids))
        )
        db.commit()
        return int(result.rowcount or len(execution_ids))
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete execution sessions: %s", type(exc).__name__)
        raise ServiceDatabaseError(error_message) from exc


def delete_execution_session(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete one owned terminal ExecutionSession and its dependent attempts/events/tool records."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    _ensure_execution_deletable(execution)
    _delete_executions_in_transaction(
        db,
        [execution.id],
        error_message="Unable to delete execution session.",
    )


def clear_execution_history(
    db: Session,
    *,
    owner_id: uuid.UUID,
) -> ExecutionHistoryClearResponse:
    """Delete all eligible terminal ExecutionSessions owned by `owner_id`."""
    eligible_ids = list(
        db.scalars(
            select(ExecutionSession.id).where(
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.status.in_(_TERMINAL_EXECUTION_STATUSES),
            )
        ).all()
    )
    skipped_active = int(
        db.scalar(
            select(func.count(ExecutionSession.id)).where(
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.status.notin_(_TERMINAL_EXECUTION_STATUSES),
            )
        )
        or 0
    )

    deleted_count = _delete_executions_in_transaction(
        db,
        eligible_ids,
        error_message="Unable to clear execution history.",
    )
    if deleted_count > 0:
        detail = f"Cleared {deleted_count} completed execution record(s)."
        if skipped_active > 0:
            detail += f" Skipped {skipped_active} active/non-terminal execution(s)."
    else:
        detail = (
            "No eligible terminal executions to clear."
            if skipped_active > 0
            else "Execution history is already empty."
        )

    return ExecutionHistoryClearResponse(
        deleted_count=deleted_count,
        skipped_active_count=skipped_active,
        detail=detail,
    )


def list_executions(
    db: Session,
    *,
    owner_id: uuid.UUID,
    status_filter: ExecutionStatus | None = None,
    project_id: uuid.UUID | None = None,
    limit: int = 20,
    offset: int = 0,
) -> ExecutionListResponse:
    """List paginated ExecutionSessions owned by `owner_id`."""
    filters = [ExecutionSession.owner_id == owner_id]
    if status_filter is not None:
        filters.append(ExecutionSession.status == status_filter)
    if project_id is not None:
        filters.append(ExecutionSession.project_id == project_id)

    total = db.scalar(select(func.count(ExecutionSession.id)).where(*filters)) or 0

    stmt = (
        select(ExecutionSession)
        .options(selectinload(ExecutionSession.project))
        .where(*filters)
        .order_by(ExecutionSession.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = list(db.scalars(stmt).all())
    items = [
        ExecutionSessionSummary(
            id=row.id,
            owner_id=row.owner_id,
            project_id=row.project_id,
            project_name=row.project.name if row.project else None,
            planning_session_id=row.planning_session_id,
            task_id=row.task_id,
            status=row.status,
            retry_count=row.retry_count,
            max_retries=row.max_retries,
            total_tasks=row.total_tasks,
            completed_tasks=row.completed_tasks,
            human_approved=row.human_approved,
            error_message=row.error_message,
            started_at=_as_utc(row.started_at),
            completed_at=_as_utc(row.completed_at),
            created_at=_as_utc(row.created_at) or datetime.now(timezone.utc),
            updated_at=_as_utc(row.updated_at) or datetime.now(timezone.utc),
        )
        for row in rows
    ]
    return ExecutionListResponse(items=items, total=int(total), limit=limit, offset=offset)


def get_execution_session(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> ExecutionSessionRead:
    """Retrieve one owned ExecutionSession with attempts, events, and tool records."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    return _serialize_execution_session(execution)


def get_execution_events(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> ExecutionEventsResponse:
    """Return ordered execution logs/events for an owned ExecutionSession."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    events = [_serialize_event(ev) for ev in execution.events]
    return ExecutionEventsResponse(
        execution_id=execution.id,
        status=execution.status,
        events=events,
        total=len(events),
    )


def cancel_execution(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> ExecutionSessionRead:
    """Safely cancel a QUEUED, RUNNING, or AWAITING_APPROVAL execution session."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    if execution.status in _TERMINAL_EXECUTION_STATUSES:
        raise ConflictError(
            f"Execution '{execution_id}' cannot be cancelled in '{execution.status.value}' status."
        )

    next_seq = max((ev.sequence_no for ev in execution.events), default=0) + 1
    now_utc = datetime.now(timezone.utc)
    execution.cancel_requested = True
    execution.status = ExecutionStatus.CANCELLED
    execution.completed_at = now_utc
    execution.error_message = "Execution was cancelled by user."

    for att in execution.attempts:
        if att.status in _ACTIVE_EXECUTION_STATUSES:
            att.status = ExecutionStatus.CANCELLED
            att.completed_at = now_utc
            att.error_message = "Cancelled by user."

    try:
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                attempt_id=None,
                sequence_no=next_seq,
                level="WARNING",
                event_type="execution_cancelled",
                message="Execution session cancelled safely by authenticated owner.",
                details_json={},
            )
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to cancel execution %s: %s", execution_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to cancel execution session.") from exc

    refreshed = _get_owned_execution_or_raise(db, execution.id, owner_id)
    return _serialize_execution_session(refreshed)


def retry_execution(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: ExecutionRetryRequest | None = None,
    agent: ExecutionAgent | None = None,
) -> ExecutionSessionRead:
    """Retry a FAILED or resume an AWAITING_APPROVAL / QUEUED execution respecting retry limits."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    if execution.status in (ExecutionStatus.SUCCEEDED, ExecutionStatus.CANCELLED):
        raise ConflictError(
            f"Execution '{execution_id}' in '{execution.status.value}' status cannot be retried."
        )

    execution_agent = agent or build_execution_agent_for_user(owner_id)
    is_resuming_queued_or_approval = execution.status in (
        ExecutionStatus.QUEUED,
        ExecutionStatus.AWAITING_APPROVAL,
    )

    if execution.status == ExecutionStatus.FAILED:
        budget_errors = execution_agent._validator.validate_retry_budget(
            retry_count=execution.retry_count,
            max_retries=execution.max_retries,
        )
        if budget_errors:
            raise ConflictError("; ".join(budget_errors))
        execution.retry_count += 1
        attempt_number = execution.retry_count + 1
    else:
        attempt_number = execution.retry_count + 1

    if payload and payload.human_approved is not None:
        execution.human_approved = payload.human_approved

    specs = [
        ExecutionTaskSpec.model_validate(item)
        for item in (execution.task_specs_json or [])
    ]
    if payload and payload.task_overrides:
        specs = _apply_task_overrides(specs, payload.task_overrides)
        execution.task_specs_json = [s.model_dump() for s in specs]

    _validate_tool_specs_pre_flight(
        specs,
        agent=execution_agent,
        granted_permissions=set(execution.granted_permissions_json or []),
        human_approved=execution.human_approved,
    )

    next_seq = max((ev.sequence_no for ev in execution.events), default=0)

    try:
        if not is_resuming_queued_or_approval:
            next_seq += 1
            db.add(
                ExecutionEvent(
                    execution_id=execution.id,
                    attempt_id=None,
                    sequence_no=next_seq,
                    level="INFO",
                    event_type="execution_retry_started",
                    message=f"Retrying failed execution (retry {execution.retry_count}/{execution.max_retries}).",
                    details_json={
                        "retry_count": execution.retry_count,
                        "max_retries": execution.max_retries,
                    },
                )
            )
        _persist_engine_outcome(
            db,
            execution=execution,
            agent=execution_agent,
            specs=specs,
            attempt_number=attempt_number,
            starting_event_seq=next_seq,
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to retry execution %s: %s", execution_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to retry execution session.") from exc

    refreshed = _get_owned_execution_or_raise(db, execution.id, owner_id)
    return _serialize_execution_session(refreshed, agent=execution_agent)


def _ensure_execution_deletable(execution: ExecutionSession) -> None:
    """Reject deleting active, running, or cancelling executions."""
    if execution.status == ExecutionStatus.RUNNING:
        raise ConflictError("Cannot delete an execution while it is RUNNING.")
    if execution.cancel_requested and execution.status != ExecutionStatus.CANCELLED:
        raise ConflictError(
            "Cannot delete an execution while cancellation is still being processed."
        )
    if execution.status not in _TERMINAL_EXECUTION_STATUSES:
        raise ConflictError(
            f"Only terminal executions (SUCCEEDED, FAILED, CANCELLED) can be deleted (current status: {execution.status.value})."
        )


def _delete_executions_in_transaction(
    db: Session,
    execution_ids: list[uuid.UUID],
    *,
    error_message: str,
) -> int:
    """Delete execution sessions and dependent execution records in one transaction.

    Never deletes Projects, Tasks, PlanningSessions, ResearchReports, or Users.
    """
    if not execution_ids:
        return 0

    try:
        db.execute(
            delete(ToolExecutionRecord).where(
                ToolExecutionRecord.execution_id.in_(execution_ids)
            )
        )
        db.execute(
            delete(ExecutionEvent).where(ExecutionEvent.execution_id.in_(execution_ids))
        )
        db.execute(
            delete(ExecutionTaskAttempt).where(
                ExecutionTaskAttempt.execution_id.in_(execution_ids)
            )
        )
        result = db.execute(
            delete(ExecutionSession).where(ExecutionSession.id.in_(execution_ids))
        )
        db.commit()
        return int(result.rowcount or len(execution_ids))
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete execution sessions: %s", type(exc).__name__)
        raise ServiceDatabaseError(error_message) from exc


def delete_execution_session(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete one owned terminal ExecutionSession and its dependent attempts/events/tool records."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    _ensure_execution_deletable(execution)
    _delete_executions_in_transaction(
        db,
        [execution.id],
        error_message="Unable to delete execution session.",
    )


def clear_execution_history(
    db: Session,
    *,
    owner_id: uuid.UUID,
) -> ExecutionHistoryClearResponse:
    """Delete all eligible terminal ExecutionSessions owned by `owner_id`."""
    eligible_ids = list(
        db.scalars(
            select(ExecutionSession.id).where(
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.status.in_(_TERMINAL_EXECUTION_STATUSES),
            )
        ).all()
    )
    skipped_active = int(
        db.scalar(
            select(func.count(ExecutionSession.id)).where(
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.status.notin_(_TERMINAL_EXECUTION_STATUSES),
            )
        )
        or 0
    )

    deleted_count = _delete_executions_in_transaction(
        db,
        eligible_ids,
        error_message="Unable to clear execution history.",
    )
    if deleted_count > 0:
        detail = f"Cleared {deleted_count} completed execution record(s)."
        if skipped_active > 0:
            detail += f" Skipped {skipped_active} active/non-terminal execution(s)."
    else:
        detail = (
            "No eligible terminal executions to clear."
            if skipped_active > 0
            else "Execution history is already empty."
        )

    return ExecutionHistoryClearResponse(
        deleted_count=deleted_count,
        skipped_active_count=skipped_active,
        detail=detail,
    )
