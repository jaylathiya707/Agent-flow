"""Persistence, authorization, lifecycle, cancellation, retry, and tool services for Executions."""

from datetime import datetime, timedelta, timezone
import logging
from pathlib import Path
import sys
from typing import Any
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, update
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
from ai_engine.orchestration.secret_crypto import (  # noqa: E402
    WorkflowEncryptionKeyError,
    WorkflowSecretIntegrityError,
    canonical_sha256,
    decrypt_json_payload,
    encrypt_json_payload,
)
from ai_engine.tools import (  # noqa: E402
    ExternalToolConfigurationError,
    ExternalToolDisabledError,
    ExternalToolError,
    ExternalToolPermissionError,
    ExternalToolSecurityError,
    ReliableToolExecutor,
    redact_sensitive_data,
    redact_sensitive_text,
)
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalEntityType,
    ApprovalStatus,
    ExecutionStatus,
    FailureCategory,
    PlanStatus,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
    RiskLevel,
)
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
from app.services.approval_policy_service import (  # noqa: E402
    evaluate_approval_policy,
    resolve_applicable_policy,
)
from app.services.approval_service import ApprovalService  # noqa: E402
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
    WorkflowIntegrityError,
    WorkflowSecurityConfigurationError,
)
from app.services.project_service import _get_owned_project_or_raise  # noqa: E402
from app.services.reliability_telemetry import (  # noqa: E402
    record_event_with_factory,
    record_reliability_alert,
    record_reliability_event,
)
from app.services.risk_classifier import classify_action_risk  # noqa: E402
from app.services.task_service import _get_owned_task_or_raise  # noqa: E402
from app.services import tool_service  # noqa: E402

logger = logging.getLogger(__name__)

DEFAULT_EXECUTION_CLAIM_LEASE_SECONDS = 300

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
    ext_registry = tool_service.build_external_tool_registry_for_user(owner_id)
    return ExecutionAgent(
        workspace_root=_resolve_user_workspace(owner_id),
        max_file_bytes=settings.execution_max_file_bytes,
        external_tool_executor=ReliableToolExecutor(ext_registry),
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
        if (
            agent._external_tool_executor is not None
            and tool_name not in registry._tools
            and tool_name in agent._external_tool_executor._registry._tools
        ):
            ext_exec = agent._external_tool_executor
            entry = ext_exec._registry.get_entry(tool_name)
            defn = entry.definition
            expanded_perms = {str(p).upper() for p in granted_permissions}
            if "COMPUTE" in expanded_perms or "TRANSFORM" in expanded_perms:
                expanded_perms.add("READ")
            needs_hitl = defn.requires_approval or defn.permission_level in {"WRITE", "DESTRUCTIVE"}
            try:
                ext_exec.validate_and_authorize(
                    tool_name,
                    tool_args,
                    granted_permissions=expanded_perms,
                    human_approved=True if needs_hitl else human_approved,
                )
            except (ExternalToolPermissionError, ExternalToolSecurityError) as exc:
                raise ForbiddenError(redact_sensitive_text(str(exc))) from exc
            except (ExternalToolConfigurationError, ExternalToolDisabledError) as exc:
                raise ConflictError(redact_sensitive_text(str(exc))) from exc
            except ExternalToolError as exc:
                raise HTTPException(
                    status_code=422, detail=redact_sensitive_text(str(exc))
                ) from exc
            continue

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
            raise ForbiddenError(redact_sensitive_text(str(exc))) from exc
        except ToolExecutionError as exc:
            raise HTTPException(
                status_code=422, detail=redact_sensitive_text(str(exc))
            ) from exc


def _specs_require_restricted_tool_approval(
    specs: list[ExecutionTaskSpec], *, agent: ExecutionAgent
) -> bool:
    """Return True if any task resolves to a WRITE, DESTRUCTIVE, or tool-approval-gated tool."""
    from ai_engine.execution import resolve_task_tool

    for spec in specs:
        tool_name, _ = resolve_task_tool(spec)
        if tool_name in agent._tool_registry._tools:
            meta = agent._tool_registry.get_tool_metadata(tool_name)
            if meta.requires_approval or meta.permission == "WRITE":
                return True
        elif (
            agent._external_tool_executor is not None
            and tool_name in agent._external_tool_executor._registry._tools
        ):
            defn = agent._external_tool_executor._registry.get_entry(tool_name).definition
            if defn.requires_approval or defn.permission_level in {"WRITE", "DESTRUCTIVE"}:
                return True
    return False


def _build_execution_classifier_specs(
    specs: list[ExecutionTaskSpec],
    *,
    agent: ExecutionAgent,
) -> list[dict[str, object]]:
    """Build resolved task specification descriptors for server-side risk classification."""
    from ai_engine.execution import resolve_task_tool

    descriptors: list[dict[str, object]] = []
    for spec in specs:
        tool_name, tool_args = resolve_task_tool(spec)
        perm_level: str | None = None
        req_app = bool(spec.requires_human_approval)
        if tool_name in agent._tool_registry._tools:
            meta = agent._tool_registry.get_tool_metadata(tool_name)
            perm_level = meta.permission
            req_app = req_app or bool(meta.requires_approval)
        elif (
            agent._external_tool_executor is not None
            and tool_name in agent._external_tool_executor._registry._tools
        ):
            defn = agent._external_tool_executor._registry.get_entry(tool_name).definition
            perm_level = defn.permission_level
            req_app = req_app or bool(defn.requires_approval)
        descriptors.append(
            {
                "task_id": spec.task_id,
                "title": spec.title,
                "tool_name": tool_name,
                "tool_arguments": dict(tool_args),
                "permission_level": perm_level,
                "requires_human_approval": req_app,
            }
        )
    return descriptors


def _stage_execution_approval_request(
    db: Session,
    *,
    execution: ExecutionSession,
    specs: list[ExecutionTaskSpec],
    granted_permissions: list[str] | set[str],
    agent: ExecutionAgent,
    spec_hash: str,
    requested_by_agent: str = "execution_agent",
    commit: bool = False,
):
    classifier_specs = _build_execution_classifier_specs(specs, agent=agent)
    return ApprovalService.ensure_pending_request_for_entity(
        db,
        owner_id=execution.owner_id,
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        entity_id=execution.id,
        requested_by_agent=requested_by_agent,
        action_spec_hash=spec_hash,
        redacted_payload={
            "execution_id": str(execution.id),
            "total_tasks": len(specs),
            "granted_permissions": sorted({str(p).upper() for p in granted_permissions}),
        },
        task_specs=classifier_specs,
        granted_permissions=granted_permissions,
        retry_count=execution.retry_count,
        task_count=len(specs),
        requires_approval_hint=True,
        commit=commit,
    )


def _require_execution_encryption_key() -> str:
    """Validate and return configured AES-256-GCM key for execution specs (fail-closed)."""
    try:
        return get_settings().require_workflow_encryption_key()
    except ValueError as exc:
        raise WorkflowSecurityConfigurationError(str(exc)) from exc


def _encrypt_execution_task_specs(
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    specs: list[ExecutionTaskSpec],
) -> str:
    """Encrypt full ExecutionTaskSpec payloads at rest with AAD bound to execution and owner."""
    enc_key = _require_execution_encryption_key()
    raw_list = [s.model_dump(mode="json") for s in specs]
    try:
        return encrypt_json_payload(
            raw_list,
            encryption_key=enc_key,
            aad=f"exec:{execution_id}:{owner_id}:task_specs",
        )
    except WorkflowEncryptionKeyError as exc:
        raise WorkflowSecurityConfigurationError(str(exc)) from exc


def _decrypt_execution_task_specs(execution: ExecutionSession) -> list[ExecutionTaskSpec]:
    """Authenticate and decrypt ExecutionSession task specs inside trusted owner-checked paths."""
    if not execution.encrypted_task_specs:
        raise WorkflowIntegrityError(
            "Execution session is missing encrypted task specifications and cannot be safely resumed."
        )
    enc_key = _require_execution_encryption_key()
    try:
        raw_list = decrypt_json_payload(
            execution.encrypted_task_specs,
            encryption_key=enc_key,
            aad=f"exec:{execution.id}:{execution.owner_id}:task_specs",
        )
    except WorkflowEncryptionKeyError as exc:
        raise WorkflowSecurityConfigurationError(str(exc)) from exc
    except WorkflowSecretIntegrityError as exc:
        raise WorkflowIntegrityError(
            "Encrypted execution task specifications failed integrity verification."
        ) from exc

    if not isinstance(raw_list, list):
        raise WorkflowIntegrityError("Decrypted execution task specifications payload is malformed.")
    try:
        return [ExecutionTaskSpec.model_validate(item) for item in raw_list]
    except Exception as exc:
        raise WorkflowIntegrityError(
            "Decrypted execution task specifications failed schema validation."
        ) from exc


def _compute_execution_spec_hash(
    specs: list[ExecutionTaskSpec],
    granted_permissions: list[str] | set[str],
) -> str:
    """Bind approval decisions to canonical task tools, full arguments & permissions."""
    from ai_engine.execution import resolve_task_tool

    normalized_tasks = []
    for s in sorted(specs, key=lambda item: item.execution_order):
        tool_name, resolved_args = resolve_task_tool(s)
        normalized_tasks.append(
            {
                "task_id": str(s.task_id or ""),
                "execution_order": int(s.execution_order),
                "title": s.title,
                "tool_name": tool_name,
                "tool_arguments": dict(resolved_args),
                "requires_human_approval": bool(s.requires_human_approval),
            }
        )
    return canonical_sha256(
        {
            "tasks": normalized_tasks,
            "granted_permissions": sorted({str(p).upper() for p in granted_permissions}),
        }
    )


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
    prior_completed_tasks: dict[int, dict[str, Any]] | None = None,
    active_claim_id: str | None = None,
) -> None:
    """Run ExecutionEngine and stage attempts, events, timing, and tool records on `execution`."""
    now_start = datetime.now(timezone.utc)
    if execution.started_at is None:
        execution.started_at = now_start
    execution.status = ExecutionStatus.RUNNING
    db.flush()

    def _heartbeat() -> None:
        if active_claim_id:
            try:
                renew_execution_claim(
                    db,
                    execution_id=execution.id,
                    owner_id=execution.owner_id,
                    claim_id=active_claim_id,
                    commit=False,
                )
            except ConflictError:
                raise

    result = agent.execute(
        specs,
        attempt_number=attempt_number,
        granted_permissions=set(execution.granted_permissions_json or []),
        human_approved=execution.human_approved,
        should_cancel=(lambda: should_cancel or execution.cancel_requested),
        prior_completed_tasks=prior_completed_tasks,
        on_heartbeat=_heartbeat if active_claim_id else None,
    )
    now_end = datetime.now(timezone.utc)

    execution.status = ExecutionStatus(result.status)
    execution.total_tasks = result.total_tasks
    execution.completed_tasks = result.completed_tasks
    execution.duration_ms = round(max(0.0, (now_end - now_start).total_seconds() * 1000.0), 3)
    if execution.status == ExecutionStatus.SUCCEEDED:
        execution.error_code = None
    elif execution.status == ExecutionStatus.CANCELLED:
        execution.error_code = "CANCELLED"
    elif execution.status == ExecutionStatus.AWAITING_APPROVAL:
        execution.error_code = "APPROVAL_REQUIRED"
    else:
        execution.error_code = "EXECUTION_TASK_FAILED"
    execution.claim_id = None
    execution.claim_expires_at = None

    safe_exec_output = redact_sensitive_data(result.structured_output)
    execution.structured_output_json = safe_exec_output if isinstance(safe_exec_output, dict) else {}
    execution.error_message = (
        redact_sensitive_text(result.error_message) if result.error_message else None
    )
    if execution.status in _TERMINAL_EXECUTION_STATUSES:
        execution.completed_at = now_end
    else:
        execution.completed_at = None

    attempt_id_by_task_str: dict[str, uuid.UUID] = {}
    for att in result.task_attempts:
        redacted_input = redact_sensitive_data(att.tool_input)
        redacted_output = redact_sensitive_data(att.tool_output)
        redacted_struct = redact_sensitive_data(att.structured_output)
        att_row = ExecutionTaskAttempt(
            execution_id=execution.id,
            task_id=uuid.UUID(att.task_id) if att.task_id else None,
            task_title=att.task_title[:200],
            attempt_number=att.attempt_number,
            execution_order=att.execution_order,
            status=ExecutionStatus(att.status),
            tool_name=att.tool_name,
            tool_input_json=redacted_input if isinstance(redacted_input, dict) else {},
            tool_output_json=redacted_output if isinstance(redacted_output, dict) else {},
            structured_output_json=redacted_struct if isinstance(redacted_struct, dict) else {},
            error_message=redact_sensitive_text(att.error_message) if att.error_message else None,
            started_at=now_start,
            completed_at=now_end,
        )
        db.add(att_row)
        db.flush()
        if att.task_id:
            attempt_id_by_task_str[att.task_id] = att_row.id

        if att.tool_record is not None:
            rec_args = redact_sensitive_data(att.tool_record.arguments)
            rec_out = redact_sensitive_data(att.tool_record.output)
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
                    arguments_json=rec_args if isinstance(rec_args, dict) else {},
                    output_json=rec_out if isinstance(rec_out, dict) else {},
                    error_message=(
                        redact_sensitive_text(att.tool_record.error_message)
                        if att.tool_record.error_message
                        else None
                    ),
                    duration_ms=att.tool_record.duration_ms,
                )
            )

    for ev in result.events:
        safe_details = redact_sensitive_data(ev.details)
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                attempt_id=attempt_id_by_task_str.get(ev.task_id) if ev.task_id else None,
                sequence_no=starting_event_seq + ev.sequence_no,
                level=ev.level,
                event_type=ev.event_type,
                message=redact_sensitive_text(ev.message),
                details_json=safe_details if isinstance(safe_details, dict) else {},
            )
        )


def start_execution(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: ExecutionStartRequest,
    agent: ExecutionAgent | None = None,
    allow_workflow_approved: bool = False,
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
    classifier_specs = _build_execution_classifier_specs(specs, agent=execution_agent)
    risk_assessment = classify_action_risk(
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        task_specs=classifier_specs,
        granted_permissions=granted_perms,
        retry_count=0,
        task_count=len(specs),
    )
    explicit_policy = resolve_applicable_policy(db, owner_id=owner_id)
    policy_eval = evaluate_approval_policy(
        db,
        owner_id=owner_id,
        risk_assessment=risk_assessment,
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        granted_permissions=granted_perms,
    )
    policy_requires_hitl = explicit_policy is not None and policy_eval.requires_human_approval

    # Never let initial /executions/start bypass approval for restricted WRITE/DESTRUCTIVE/HITL tools
    # or explicit user-configured policy gates via body flag.
    requires_restricted_approval = (
        _specs_require_restricted_tool_approval(specs, agent=execution_agent)
        or policy_requires_hitl
    )
    effective_human_approved = (
        payload.human_approved
        if (allow_workflow_approved or not requires_restricted_approval)
        else False
    )

    _validate_tool_specs_pre_flight(
        specs,
        agent=execution_agent,
        granted_permissions=set(granted_perms),
        human_approved=effective_human_approved,
        plan_status=plan_status,
    )

    sanitized_specs = [
        {
            **s.model_dump(),
            "tool_arguments": redact_sensitive_data(s.tool_arguments),
        }
        for s in specs
    ]
    execution_id = uuid.uuid4()
    encrypted_specs = _encrypt_execution_task_specs(execution_id, owner_id, specs)
    spec_hash = _compute_execution_spec_hash(specs, granted_perms)
    initial_claim_id = None if payload.queue_only else uuid.uuid4().hex
    initial_claim_expires_at = (
        None
        if payload.queue_only
        else datetime.now(timezone.utc) + timedelta(seconds=DEFAULT_EXECUTION_CLAIM_LEASE_SECONDS)
    )

    execution = ExecutionSession(
        id=execution_id,
        owner_id=owner_id,
        project_id=project.id,
        planning_session_id=planning_session_id,
        task_id=task_id,
        status=ExecutionStatus.QUEUED,
        granted_permissions_json=granted_perms,
        human_approved=effective_human_approved,
        approved_spec_hash=spec_hash if effective_human_approved else None,
        cancel_requested=False,
        retry_count=0,
        max_retries=payload.max_retries,
        total_tasks=len(specs),
        completed_tasks=0,
        claim_id=initial_claim_id,
        claim_expires_at=initial_claim_expires_at,
        task_specs_json=sanitized_specs,
        encrypted_task_specs=encrypted_specs,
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
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=ReliabilityComponent.EXECUTION,
                operation="queue_execution",
                entity_id=execution.id,
                status=ExecutionStatus.QUEUED.value,
                failure_category=FailureCategory.NONE,
                metadata={"total_tasks": len(specs)},
                commit=False,
            )
        else:
            _persist_engine_outcome(
                db,
                execution=execution,
                agent=execution_agent,
                specs=specs,
                attempt_number=1,
                starting_event_seq=0,
                active_claim_id=initial_claim_id,
            )
            execution.claim_id = None
            execution.claim_expires_at = None
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=ReliabilityComponent.EXECUTION,
                operation="start_execution",
                entity_id=execution.id,
                status=execution.status.value,
                error_code=execution.error_code,
                failure_category=(
                    FailureCategory.NONE
                    if execution.status == ExecutionStatus.SUCCEEDED
                    else None
                ),
                duration_ms=float(execution.duration_ms or 0.0),
                metadata={"total_tasks": execution.total_tasks, "completed_tasks": execution.completed_tasks},
                commit=False,
            )

        if execution.status == ExecutionStatus.AWAITING_APPROVAL and not allow_workflow_approved:
            _stage_execution_approval_request(
                db,
                execution=execution,
                specs=specs,
                granted_permissions=granted_perms,
                agent=execution_agent,
                spec_hash=spec_hash,
                commit=False,
            )

        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to persist execution start: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to start and save execution session.") from exc
    except Exception:
        db.rollback()
        raise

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
        pending_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.EXECUTION_SESSION,
            entity_id=execution.id,
            statuses=(ApprovalStatus.PENDING,),
        )
        if pending_req is not None:
            ApprovalService.cancel_request(
                db,
                request_id=pending_req.id,
                owner_id=owner_id,
                reason="Execution session cancelled by authenticated owner.",
                now=now_utc,
                commit=False,
            )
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
    except ConflictError:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to cancel execution %s: %s", execution_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to cancel execution session.") from exc

    refreshed = _get_owned_execution_or_raise(db, execution.id, owner_id)
    return _serialize_execution_session(refreshed)


def acquire_execution_claim(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    allowed_statuses: tuple[ExecutionStatus, ...],
    lease_seconds: int = DEFAULT_EXECUTION_CLAIM_LEASE_SECONDS,
    now: datetime | None = None,
    commit: bool = True,
) -> str:
    """Atomically acquire an exclusive lease on ExecutionSession via CAS update."""
    now_utc = _as_utc(now) or datetime.now(timezone.utc)
    claim_id = uuid.uuid4().hex
    lease_exp = now_utc + timedelta(seconds=max(1, int(lease_seconds)))

    try:
        res = db.execute(
            update(ExecutionSession)
            .where(
                ExecutionSession.id == execution_id,
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.status.in_(allowed_statuses),
                or_(
                    ExecutionSession.claim_id.is_(None),
                    ExecutionSession.claim_expires_at.is_(None),
                    ExecutionSession.claim_expires_at <= now_utc,
                ),
            )
            .values(
                status=ExecutionStatus.RUNNING,
                claim_id=claim_id,
                claim_expires_at=lease_exp,
                started_at=func.coalesce(ExecutionSession.started_at, now_utc),
                updated_at=now_utc,
            )
            .execution_options(synchronize_session=False)
        )
        if res.rowcount != 1:
            if commit:
                db.rollback()
            record_event_with_factory(
                get_session_factory(),
                owner_id=owner_id,
                component=ReliabilityComponent.EXECUTION,
                operation="acquire_execution_claim",
                entity_id=execution_id,
                status="CLAIM_CONFLICT",
                error_code="EXECUTION_CLAIM_CONFLICT",
                failure_category=FailureCategory.APPROVAL,
            )
            raise ConflictError(
                f"Execution '{execution_id}' is currently claimed or not eligible for execution."
            )
        record_reliability_event(
            db,
            owner_id=owner_id,
            component=ReliabilityComponent.EXECUTION,
            operation="acquire_execution_claim",
            entity_id=execution_id,
            status="CLAIMED",
            metadata={"claim_id_prefix": claim_id[:8], "lease_seconds": int(lease_seconds)},
            commit=False,
        )
        if commit:
            db.commit()
        return claim_id
    except ConflictError:
        raise
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        raise ServiceDatabaseError("Unable to acquire execution lease.") from exc


def renew_execution_claim(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    claim_id: str,
    lease_seconds: int = DEFAULT_EXECUTION_CLAIM_LEASE_SECONDS,
    now: datetime | None = None,
    commit: bool = True,
) -> datetime:
    """Extend an active, unexpired execution lease matching `claim_id` and `owner_id`."""
    now_utc = _as_utc(now) or datetime.now(timezone.utc)
    new_exp = now_utc + timedelta(seconds=max(1, int(lease_seconds)))

    try:
        res = db.execute(
            update(ExecutionSession)
            .where(
                ExecutionSession.id == execution_id,
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.status == ExecutionStatus.RUNNING,
                ExecutionSession.claim_id == claim_id,
                ExecutionSession.claim_expires_at.is_not(None),
                ExecutionSession.claim_expires_at > now_utc,
            )
            .values(claim_expires_at=new_exp, updated_at=now_utc)
            .execution_options(synchronize_session=False)
        )
        if res.rowcount != 1:
            if commit:
                db.rollback()
            raise ConflictError(
                f"Execution '{execution_id}' heartbeat failed; lease expired or superseded."
            )
        if commit:
            db.commit()
        return new_exp
    except ConflictError:
        raise
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        raise ServiceDatabaseError("Unable to renew execution lease.") from exc


def release_execution_claim(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    claim_id: str,
    commit: bool = True,
) -> bool:
    """Release an execution lease only if the caller still owns the active `claim_id`."""
    now_utc = datetime.now(timezone.utc)
    try:
        res = db.execute(
            update(ExecutionSession)
            .where(
                ExecutionSession.id == execution_id,
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.claim_id == claim_id,
            )
            .values(claim_id=None, claim_expires_at=None, updated_at=now_utc)
            .execution_options(synchronize_session=False)
        )
        released = int(res.rowcount or 0) == 1
        if released:
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=ReliabilityComponent.EXECUTION,
                operation="release_execution_claim",
                entity_id=execution_id,
                status="RELEASED",
                metadata={"claim_id_prefix": claim_id[:8]},
                commit=False,
            )
        if commit:
            db.commit()
        return released
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        raise ServiceDatabaseError("Unable to release execution lease.") from exc


def _build_prior_succeeded_tasks_map(execution: ExecutionSession) -> dict[int, dict[str, Any]]:
    """Return previously SUCCEEDED task structured outputs by execution_order."""
    prior_map: dict[int, dict[str, Any]] = {}
    by_order_latest: dict[int, ExecutionTaskAttempt] = {}
    for att in execution.attempts:
        existing = by_order_latest.get(att.execution_order)
        if existing is None or att.attempt_number >= existing.attempt_number:
            by_order_latest[att.execution_order] = att
    for order, att in by_order_latest.items():
        if att.status == ExecutionStatus.SUCCEEDED:
            prior_map[order] = dict(
                att.structured_output_json
                or {
                    "task_id": str(att.task_id) if att.task_id else None,
                    "task_title": att.task_title,
                    "tool_name": att.tool_name,
                    "output": dict(att.tool_output_json or {}),
                }
            )
    return prior_map


def _detect_uncertain_in_flight_task(execution: ExecutionSession) -> str | None:
    """Return task title if persisted state shows an in-flight task with an uncertain outcome."""
    for att in reversed(execution.attempts):
        if att.status in (ExecutionStatus.RUNNING, ExecutionStatus.QUEUED):
            return att.task_title

    started_orders: dict[str, int] = {}
    terminal_orders: dict[str, int] = {}
    title_by_key: dict[str, str] = {}
    for ev in execution.events:
        details = ev.details_json if isinstance(ev.details_json, dict) else {}
        key = str(ev.attempt_id or details.get("execution_order") or details.get("tool_name") or ev.message)
        if ev.event_type == "task_started":
            started_orders[key] = started_orders.get(key, 0) + 1
            title_by_key[key] = ev.message
        elif ev.event_type in (
            "task_succeeded",
            "task_failed",
            "execution_cancelled",
            "awaiting_human_approval",
        ):
            terminal_orders[key] = terminal_orders.get(key, 0) + 1

    for key, s_cnt in started_orders.items():
        if s_cnt > terminal_orders.get(key, 0):
            return title_by_key.get(key, "in-flight task")

    # If execution entered RUNNING with no terminal or clean pause record and has uncompleted
    # restricted tasks, treat in-flight progress as uncertain rather than blindly replaying.
    return None


def detect_stale_executions(
    db: Session,
    *,
    owner_id: uuid.UUID,
    now: datetime | None = None,
) -> list[ExecutionSession]:
    """Find owner-scoped RUNNING ExecutionSessions whose claim lease is missing or expired."""
    now_utc = _as_utc(now) or datetime.now(timezone.utc)
    return list(
        db.scalars(
            select(ExecutionSession)
            .where(
                ExecutionSession.owner_id == owner_id,
                ExecutionSession.status == ExecutionStatus.RUNNING,
                or_(
                    ExecutionSession.claim_expires_at.is_(None),
                    ExecutionSession.claim_expires_at <= now_utc,
                ),
            )
            .order_by(ExecutionSession.created_at.asc())
        ).all()
    )


def recover_stale_execution(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    resume: bool = False,
    agent: ExecutionAgent | None = None,
    now: datetime | None = None,
) -> ExecutionSessionRead:
    """Safely recover a stale RUNNING ExecutionSession without replaying uncertain or consumed steps."""
    now_utc = _as_utc(now) or datetime.now(timezone.utc)
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    if execution.status != ExecutionStatus.RUNNING:
        raise ConflictError(
            f"Execution '{execution_id}' is not RUNNING (current status: {execution.status.value})."
        )
    lease_exp = _as_utc(execution.claim_expires_at)
    if lease_exp is not None and now_utc < lease_exp:
        raise ConflictError(
            f"Execution '{execution_id}' has an active lease expiring at {lease_exp.isoformat()}."
        )

    recovery_claim_id = acquire_execution_claim(
        db,
        execution_id=execution.id,
        owner_id=owner_id,
        allowed_statuses=(ExecutionStatus.RUNNING,),
        now=now_utc,
        commit=True,
    )
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    record_reliability_event(
        db,
        owner_id=owner_id,
        component=ReliabilityComponent.EXECUTION,
        operation="detect_stale_execution",
        entity_id=execution.id,
        status="STALE_DETECTED",
        error_code="STALE_LEASE_EXPIRED",
        failure_category=FailureCategory.TIMEOUT,
        commit=True,
    )

    execution_agent = agent or build_execution_agent_for_user(owner_id)
    next_seq = max((ev.sequence_no for ev in execution.events), default=0) + 1

    # 1. Respect pending user cancellation cleanly.
    if execution.cancel_requested:
        execution.status = ExecutionStatus.CANCELLED
        execution.error_code = "CANCELLED"
        execution.completed_at = now_utc
        execution.claim_id = None
        execution.claim_expires_at = None
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                sequence_no=next_seq,
                level="WARNING",
                event_type="execution_stale_cancelled",
                message="Recovered stale execution into CANCELLED state per pending cancel request.",
                details_json={},
            )
        )
        record_reliability_event(
            db,
            owner_id=owner_id,
            component=ReliabilityComponent.EXECUTION,
            operation="recover_stale_execution",
            entity_id=execution.id,
            status="CANCELLED",
            error_code="CANCELLED",
            failure_category=FailureCategory.CANCELLED,
            commit=False,
        )
        db.commit()
        return _serialize_execution_session(_get_owned_execution_or_raise(db, execution.id, owner_id), agent=execution_agent)

    # 2. Decrypt specs and check uncertain in-flight task or consumed Phase 10 approval.
    specs = _decrypt_execution_task_specs(execution)
    uncertain_task = _detect_uncertain_in_flight_task(execution)
    requires_restricted = _specs_require_restricted_tool_approval(specs, agent=execution_agent)
    latest_req = ApprovalService.find_latest_request_for_entity(
        db,
        owner_id=owner_id,
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        entity_id=execution.id,
    )
    approval_already_consumed = bool(
        (requires_restricted and latest_req is None)
        or (
            latest_req is not None
            and (latest_req.consumed_at is not None or latest_req.status != ApprovalStatus.APPROVED)
        )
    )

    if uncertain_task is not None or approval_already_consumed:
        reason_code = (
            "UNCERTAIN_IN_FLIGHT_REQUIRES_REVIEW"
            if uncertain_task is not None
            else "APPROVAL_REPLAY_BLOCKED"
        )
        reason_msg = (
            f"Stale execution requires review: in-flight task '{uncertain_task}' had an uncertain outcome before worker lease expired."
            if uncertain_task is not None
            else "Stale execution halted: consumed or missing Phase 10 approval cannot be replayed automatically."
        )
        execution.status = ExecutionStatus.FAILED
        execution.error_code = reason_code
        execution.error_message = redact_sensitive_text(reason_msg)
        execution.completed_at = now_utc
        execution.claim_id = None
        execution.claim_expires_at = None
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                sequence_no=next_seq,
                level="ERROR",
                event_type="execution_stale_requires_review",
                message=redact_sensitive_text(reason_msg),
                details_json={"error_code": reason_code},
            )
        )
        record_reliability_alert(
            db,
            owner_id=owner_id,
            alert_type="STALE_EXECUTION_REQUIRES_REVIEW",
            severity=ReliabilityAlertSeverity.CRITICAL,
            component=ReliabilityComponent.EXECUTION,
            title="Stale execution requires manual review",
            message=reason_msg,
            commit=False,
        )
        record_reliability_event(
            db,
            owner_id=owner_id,
            component=ReliabilityComponent.EXECUTION,
            operation="recover_stale_execution",
            entity_id=execution.id,
            status="FAILED",
            error_code=reason_code,
            failure_category=FailureCategory.APPROVAL,
            commit=False,
        )
        db.commit()
        return _serialize_execution_session(
            _get_owned_execution_or_raise(db, execution.id, owner_id),
            agent=execution_agent,
        )

    prior_succeeded = _build_prior_succeeded_tasks_map(execution)
    if not resume:
        execution.status = ExecutionStatus.QUEUED
        execution.error_code = "STALE_RECOVERED_TO_QUEUED"
        execution.claim_id = None
        execution.claim_expires_at = None
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                sequence_no=next_seq,
                level="WARNING",
                event_type="execution_stale_recovered",
                message="Recovered stale execution to QUEUED without repeating already-succeeded tasks.",
                details_json={"completed_orders": sorted(prior_succeeded.keys())},
            )
        )
        record_reliability_event(
            db,
            owner_id=owner_id,
            component=ReliabilityComponent.EXECUTION,
            operation="recover_stale_execution",
            entity_id=execution.id,
            status="RECOVERED_QUEUED",
            failure_category=FailureCategory.NONE,
            metadata={"completed_orders": sorted(prior_succeeded.keys())},
            commit=False,
        )
        db.commit()
        return _serialize_execution_session(
            _get_owned_execution_or_raise(db, execution.id, owner_id),
            agent=execution_agent,
        )

    # Safe resume: continue remaining unstarted safe tasks (never repeat prior_succeeded).
    try:
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                sequence_no=next_seq,
                level="INFO",
                event_type="execution_stale_resumed",
                message="Resuming stale execution safely from remaining uncompleted tasks.",
                details_json={"completed_orders": sorted(prior_succeeded.keys())},
            )
        )
        _persist_engine_outcome(
            db,
            execution=execution,
            agent=execution_agent,
            specs=specs,
            attempt_number=execution.retry_count + 1,
            starting_event_seq=next_seq,
            prior_completed_tasks=prior_succeeded,
            active_claim_id=recovery_claim_id,
        )
        record_reliability_event(
            db,
            owner_id=owner_id,
            component=ReliabilityComponent.EXECUTION,
            operation="recover_stale_execution",
            entity_id=execution.id,
            status=execution.status.value,
            error_code=execution.error_code,
            duration_ms=float(execution.duration_ms or 0.0),
            commit=False,
        )
        db.commit()
    except Exception as exc:
        db.rollback()
        err_row = _get_owned_execution_or_raise(db, execution_id, owner_id)
        if err_row.claim_id == recovery_claim_id:
            err_row.status = ExecutionStatus.FAILED
            err_row.error_code = "STALE_RECOVERY_FAILED"
            err_row.error_message = redact_sensitive_text(str(exc))
            err_row.claim_id = None
            err_row.claim_expires_at = None
            err_row.completed_at = datetime.now(timezone.utc)
            db.commit()
        raise

    return _serialize_execution_session(
        _get_owned_execution_or_raise(db, execution.id, owner_id),
        agent=execution_agent,
    )


def _run_staged_execution(
    db: Session,
    *,
    execution: ExecutionSession,
    execution_agent: ExecutionAgent,
    specs: list[ExecutionTaskSpec],
    attempt_number: int,
    add_retry_event: bool,
    error_message: str,
    prior_completed_tasks: dict[int, dict[str, Any]] | None = None,
    commit_claim: bool = True,
) -> ExecutionSessionRead:
    """Atomically claim lease, run execution tasks, release lease, and persist outcome."""
    prior_status = execution.status
    now_utc = datetime.now(timezone.utc)
    claim_id = uuid.uuid4().hex
    claim_exp = now_utc + timedelta(seconds=DEFAULT_EXECUTION_CLAIM_LEASE_SECONDS)

    try:
        cas = db.execute(
            update(ExecutionSession)
            .where(
                ExecutionSession.id == execution.id,
                ExecutionSession.owner_id == execution.owner_id,
                ExecutionSession.status == prior_status,
                or_(
                    ExecutionSession.claim_id.is_(None),
                    ExecutionSession.claim_expires_at.is_(None),
                    ExecutionSession.claim_expires_at <= now_utc,
                ),
            )
            .values(
                status=ExecutionStatus.RUNNING,
                claim_id=claim_id,
                claim_expires_at=claim_exp,
                started_at=func.coalesce(ExecutionSession.started_at, now_utc),
                updated_at=now_utc,
            )
            .execution_options(synchronize_session=False)
        )
        if cas.rowcount != 1:
            db.rollback()
            record_event_with_factory(
                get_session_factory(),
                owner_id=execution.owner_id,
                component=ReliabilityComponent.EXECUTION,
                operation="staged_execution_claim",
                entity_id=execution.id,
                status="CLAIM_CONFLICT",
                error_code="EXECUTION_CLAIM_CONFLICT",
                failure_category=FailureCategory.APPROVAL,
            )
            raise ConflictError(
                f"Execution '{execution.id}' is currently running or already claimed concurrently."
            )
        if commit_claim:
            db.commit()
        else:
            db.flush()
        db.refresh(execution)
    except (ConflictError, ForbiddenError, WorkflowIntegrityError):
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed claiming execution %s: %s", execution.id, type(exc).__name__)
        raise ServiceDatabaseError(error_message) from exc

    next_seq = max((ev.sequence_no for ev in execution.events), default=0)
    try:
        if add_retry_event:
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
            prior_completed_tasks=prior_completed_tasks,
            active_claim_id=claim_id,
        )
        record_reliability_event(
            db,
            owner_id=execution.owner_id,
            component=ReliabilityComponent.EXECUTION,
            operation="execute_session",
            entity_id=execution.id,
            status=execution.status.value,
            error_code=execution.error_code,
            retry_attempt=execution.retry_count,
            duration_ms=float(execution.duration_ms or 0.0),
            commit=False,
        )
        db.commit()
    except (ConflictError, ForbiddenError, WorkflowIntegrityError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to run execution %s: %s", execution.id, type(exc).__name__)
        raise ServiceDatabaseError(error_message) from exc
    except Exception as exc:
        db.rollback()
        try:
            fail_row = _get_owned_execution_or_raise(db, execution.id, execution.owner_id)
            if fail_row.claim_id == claim_id:
                fail_row.status = ExecutionStatus.FAILED
                fail_row.error_code = "EXECUTION_INTERNAL_ERROR"
                fail_row.error_message = redact_sensitive_text(str(exc))
                fail_row.claim_id = None
                fail_row.claim_expires_at = None
                fail_row.completed_at = datetime.now(timezone.utc)
                record_reliability_event(
                    db,
                    owner_id=execution.owner_id,
                    component=ReliabilityComponent.EXECUTION,
                    operation="execute_session",
                    entity_id=execution.id,
                    status="FAILED",
                    error_code="EXECUTION_INTERNAL_ERROR",
                    retry_attempt=fail_row.retry_count,
                    commit=False,
                )
                db.commit()
        except Exception:
            db.rollback()
        raise

    refreshed = _get_owned_execution_or_raise(db, execution.id, execution.owner_id)
    return _serialize_execution_session(refreshed, agent=execution_agent)


def retry_execution(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: ExecutionRetryRequest | None = None,
    agent: ExecutionAgent | None = None,
    allow_workflow_approved: bool = False,
) -> ExecutionSessionRead:
    """Retry a FAILED or QUEUED execution respecting retry limits & central approval binding.

    Retry cannot bypass approval or reuse consumed/expired/rejected approvals.
    """
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    if execution.status == ExecutionStatus.RUNNING:
        lease_exp = _as_utc(execution.claim_expires_at)
        now_utc = datetime.now(timezone.utc)
        if lease_exp is not None and now_utc < lease_exp:
            raise ConflictError(
                f"Execution '{execution_id}' is currently running under an active claim lease."
            )
        raise ConflictError(
            f"Execution '{execution_id}' has a stale RUNNING claim; invoke stale recovery before retrying."
        )
    if execution.status in (ExecutionStatus.SUCCEEDED, ExecutionStatus.CANCELLED):
        raise ConflictError(
            f"Execution '{execution_id}' in '{execution.status.value}' status cannot be retried."
        )

    overrides_supplied = bool(payload and payload.task_overrides)

    # Legacy compatibility: ExecutionView/Phase 6B calls /retry with {"human_approved": True} on
    # AWAITING_APPROVAL with zero overrides -> route strictly through central approve_execution().
    if execution.status == ExecutionStatus.AWAITING_APPROVAL:
        if not overrides_supplied and payload is not None and payload.human_approved is True:
            return approve_execution(db, execution_id, owner_id=owner_id, agent=agent)
        if not overrides_supplied:
            raise ConflictError(
                "Execution is AWAITING_APPROVAL; retry cannot bypass explicit owner approval."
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

    granted_perms = set(execution.granted_permissions_json or [])
    previous_specs = _decrypt_execution_task_specs(execution)
    previous_hash = _compute_execution_spec_hash(previous_specs, granted_perms)

    if overrides_supplied:
        assert payload is not None and payload.task_overrides is not None
        specs = _apply_task_overrides(previous_specs, payload.task_overrides)
        execution.task_specs_json = [
            {**s.model_dump(), "tool_arguments": redact_sensitive_data(s.tool_arguments)}
            for s in specs
        ]
        execution.encrypted_task_specs = _encrypt_execution_task_specs(
            execution.id, owner_id, specs
        )
    else:
        specs = previous_specs

    new_hash = _compute_execution_spec_hash(specs, granted_perms)
    specs_changed = overrides_supplied or (new_hash != previous_hash)

    requires_restricted_approval = _specs_require_restricted_tool_approval(
        specs, agent=execution_agent
    )
    classifier_specs = _build_execution_classifier_specs(specs, agent=execution_agent)
    risk_assessment = classify_action_risk(
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        task_specs=classifier_specs,
        granted_permissions=granted_perms,
        retry_count=execution.retry_count,
        task_count=len(specs),
        parameter_substituted=bool(
            execution.human_approved and specs_changed and requires_restricted_approval
        ),
    )
    explicit_policy = resolve_applicable_policy(db, owner_id=owner_id)
    policy_eval = evaluate_approval_policy(
        db,
        owner_id=owner_id,
        risk_assessment=risk_assessment,
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        granted_permissions=granted_perms,
    )
    any_task_requires_approval = (
        requires_restricted_approval
        or (explicit_policy is not None and policy_eval.requires_human_approval)
    )

    if allow_workflow_approved:
        execution.human_approved = True
        execution.approved_spec_hash = new_hash
    elif any_task_requires_approval:
        # Never allow /retry to implicitly approve restricted or gated tasks!
        if specs_changed:
            execution.human_approved = False
            execution.approved_spec_hash = None
            ApprovalService.invalidate_approvals_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.EXECUTION_SESSION,
                entity_id=execution.id,
                reason="Execution task specifications modified on retry; re-approval required.",
                commit=False,
            )
            _stage_execution_approval_request(
                db,
                execution=execution,
                specs=specs,
                granted_permissions=granted_perms,
                agent=execution_agent,
                spec_hash=new_hash,
                commit=False,
            )
        else:
            latest_req = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.EXECUTION_SESSION,
                entity_id=execution.id,
            )
            if latest_req is not None and latest_req.status == ApprovalStatus.APPROVED and latest_req.consumed_at is None:
                ApprovalService.consume_approved_request(
                    db,
                    request_id=latest_req.id,
                    owner_id=owner_id,
                    expected_action_spec_hash=new_hash,
                    commit=False,
                )
                execution.human_approved = True
                execution.approved_spec_hash = new_hash
            else:
                # Missing, PENDING, EXPIRED, REJECTED, CANCELLED, or already consumed approval cannot authorize retry!
                execution.human_approved = False
                execution.approved_spec_hash = None
                if latest_req is not None and latest_req.status in (
                    ApprovalStatus.REJECTED,
                    ApprovalStatus.EXPIRED,
                ):
                    raise ConflictError(
                        f"Execution approval request is '{latest_req.status.value}' and blocks retry."
                    )
                _stage_execution_approval_request(
                    db,
                    execution=execution,
                    specs=specs,
                    granted_permissions=granted_perms,
                    agent=execution_agent,
                    spec_hash=new_hash,
                    commit=False,
                )
    else:
        # Safe READ / COMPUTE / TRANSFORM tools: preserve normal retry functionality
        if specs_changed:
            execution.approved_spec_hash = None
        if payload and payload.human_approved is not None:
            execution.human_approved = payload.human_approved

    _validate_tool_specs_pre_flight(
        specs,
        agent=execution_agent,
        granted_permissions=granted_perms,
        human_approved=execution.human_approved,
    )

    prior_completed = (
        _build_prior_succeeded_tasks_map(execution)
        if not specs_changed
        else None
    )

    return _run_staged_execution(
        db,
        execution=execution,
        execution_agent=execution_agent,
        specs=specs,
        attempt_number=attempt_number,
        add_retry_event=not is_resuming_queued_or_approval,
        error_message="Unable to retry execution session.",
        prior_completed_tasks=prior_completed,
    )


def approve_execution(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: ExecutionRetryRequest | None = None,
    agent: ExecutionAgent | None = None,
    decision_comment: str | None = None,
) -> ExecutionSessionRead:
    """Explicitly approve an AWAITING_APPROVAL execution session via central ApprovalService and execute."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    if execution.status != ExecutionStatus.AWAITING_APPROVAL:
        raise ConflictError(
            f"Execution '{execution_id}' can only be approved from AWAITING_APPROVAL "
            f"(current status: {execution.status.value})."
        )
    if payload and payload.task_overrides:
        raise HTTPException(
            status_code=422,
            detail="Cannot modify task_overrides inside /approve; apply overrides via /retry before approving.",
        )

    execution_agent = agent or build_execution_agent_for_user(owner_id)
    granted_perms = set(execution.granted_permissions_json or [])
    specs = _decrypt_execution_task_specs(execution)
    spec_hash = _compute_execution_spec_hash(specs, granted_perms)
    now_utc = datetime.now(timezone.utc)

    approval_req = ApprovalService.find_latest_request_for_entity(
        db,
        owner_id=owner_id,
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        entity_id=execution.id,
    )
    if approval_req is None:
        raise ConflictError(
            f"Canonical approval request is missing for execution '{execution_id}'."
        )

    if approval_req.status == ApprovalStatus.PENDING and approval_req.expires_at is not None:
        exp = _as_utc(approval_req.expires_at)
        if exp is not None and now_utc >= exp:
            ApprovalService.expire_overdue_requests(
                db, owner_id=owner_id, now=now_utc, commit=True
            )
            raise ConflictError(
                f"Approval request for execution '{execution_id}' has expired."
            )

    if approval_req.status == ApprovalStatus.APPROVED:
        ApprovalService.consume_approved_request(
            db,
            request_id=approval_req.id,
            owner_id=owner_id,
            expected_action_spec_hash=spec_hash,
            now=now_utc,
            commit=False,
        )
    else:
        ApprovalService.approve_request(
            db,
            request_id=approval_req.id,
            owner_id=owner_id,
            comment=decision_comment or "Approved execution session by authenticated owner.",
            expected_action_spec_hash=spec_hash,
            mark_consumed=True,
            now=now_utc,
            commit=False,
        )

    execution.human_approved = True
    execution.approved_spec_hash = spec_hash
    execution.approved_at = now_utc
    execution.approved_by_user_id = owner_id
    execution.approval_reason = approval_req.decision_comment

    _validate_tool_specs_pre_flight(
        specs,
        agent=execution_agent,
        granted_permissions=granted_perms,
        human_approved=True,
    )

    return _run_staged_execution(
        db,
        execution=execution,
        execution_agent=execution_agent,
        specs=specs,
        attempt_number=execution.retry_count + 1,
        add_retry_event=False,
        error_message="Unable to approve and run execution session.",
        commit_claim=False,
    )


def reject_execution(
    db: Session,
    execution_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    reason: str | None = None,
) -> ExecutionSessionRead:
    """Reject an AWAITING_APPROVAL execution session atomically via central ApprovalService."""
    execution = _get_owned_execution_or_raise(db, execution_id, owner_id)
    if execution.status != ExecutionStatus.AWAITING_APPROVAL:
        raise ConflictError(
            f"Execution '{execution_id}' can only be rejected from AWAITING_APPROVAL "
            f"(current status: {execution.status.value})."
        )

    next_seq = max((ev.sequence_no for ev in execution.events), default=0) + 1
    now_utc = datetime.now(timezone.utc)
    safe_reason = redact_sensitive_text(reason.strip()) if reason and reason.strip() else None

    execution.status = ExecutionStatus.CANCELLED
    execution.completed_at = now_utc
    execution.error_message = safe_reason or "Execution request was rejected by owner."
    execution.approval_reason = safe_reason
    for att in execution.attempts:
        if att.status in _ACTIVE_EXECUTION_STATUSES:
            att.status = ExecutionStatus.CANCELLED
            att.completed_at = now_utc
            att.error_message = "Rejected by owner."

    try:
        pending_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.EXECUTION_SESSION,
            entity_id=execution.id,
            statuses=(ApprovalStatus.PENDING,),
        )
        if pending_req is not None:
            ApprovalService.reject_request(
                db,
                request_id=pending_req.id,
                owner_id=owner_id,
                comment=safe_reason or "Rejected execution session by authenticated owner.",
                now=now_utc,
                commit=False,
            )
        db.add(
            ExecutionEvent(
                execution_id=execution.id,
                attempt_id=None,
                sequence_no=next_seq,
                level="WARNING",
                event_type="execution_rejected",
                message=redact_sensitive_text(
                    safe_reason or "Execution session rejected safely by authenticated owner."
                ),
                details_json={},
            )
        )
        db.commit()
    except ConflictError:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to reject execution %s: %s", execution_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to reject execution session.") from exc

    return _serialize_execution_session(_get_owned_execution_or_raise(db, execution.id, owner_id))
