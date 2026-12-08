"""Persistence, permissions, HITL approval, reliability, and audit services for Phase 9 external tools."""

from datetime import datetime, timezone
import logging
from pathlib import Path
import sys
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

# Ensure repository root (`ai_engine/`) is importable regardless of working directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.tools import (  # noqa: E402
    ControlledHttpClient,
    ExternalToolApprovalRequiredError,
    ExternalToolConfigurationError,
    ExternalToolDefinition,
    ExternalToolDisabledError,
    ExternalToolNotFoundError,
    ExternalToolPermissionError,
    ExternalToolRegistry,
    ExternalToolSecurityError,
    ExternalToolValidationError,
    ReliableToolExecutor,
    WebSearchProvider,
    build_web_search_provider,
    redact_sensitive_data,
    redact_sensitive_text,
)
from app.core.config import get_settings  # noqa: E402
from app.models.enums import ExternalToolExecutionStatus  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.models.tools import ExternalToolConfig, ExternalToolExecution  # noqa: E402
from app.models.workflow import WorkflowRun  # noqa: E402
from app.schemas.tools import (  # noqa: E402
    ExternalToolDecisionRequest,
    ExternalToolExecuteRequest,
    ExternalToolExecutionListResponse,
    ExternalToolExecutionRead,
    ExternalToolListResponse,
)
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)

logger = logging.getLogger(__name__)

_TERMINAL_STATUSES: tuple[ExternalToolExecutionStatus, ...] = (
    ExternalToolExecutionStatus.SUCCEEDED,
    ExternalToolExecutionStatus.FAILED,
    ExternalToolExecutionStatus.CANCELLED,
    ExternalToolExecutionStatus.REJECTED,
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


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


def build_external_tool_registry_for_user(
    owner_id: uuid.UUID,
    *,
    web_search_provider: WebSearchProvider | None = None,
    http_client: ControlledHttpClient | None = None,
) -> ExternalToolRegistry:
    """Build an isolated, env-configured ExternalToolRegistry for `owner_id`."""
    settings = get_settings()
    search_prov = web_search_provider or build_web_search_provider(
        provider=settings.web_search_provider,
        api_key=settings.web_search_api_key,
        base_url=settings.web_search_base_url,
    )
    http_cli = http_client or ControlledHttpClient(
        allowed_hosts=settings.http_tool_allowed_hosts,
        allowed_ports=settings.http_tool_allowed_ports,
        max_response_bytes=settings.http_tool_max_response_bytes,
        default_timeout_seconds=settings.external_tool_timeout_seconds,
    )
    return ExternalToolRegistry(
        workspace_root=_resolve_user_workspace(owner_id),
        max_file_bytes=settings.execution_max_file_bytes,
        web_search_provider=search_prov,
        http_client=http_cli,
        default_timeout_seconds=settings.external_tool_timeout_seconds,
    )


def _load_user_overrides(db: Session, owner_id: uuid.UUID) -> dict[str, bool]:
    rows = db.scalars(
        select(ExternalToolConfig).where(ExternalToolConfig.owner_id == owner_id)
    ).all()
    return {row.tool_id: bool(row.enabled) for row in rows}


def _validate_optional_links(
    db: Session,
    *,
    owner_id: uuid.UUID,
    project_id: uuid.UUID | None,
    workflow_run_id: uuid.UUID | None,
) -> None:
    if project_id is not None:
        proj = db.get(Project, project_id)
        if proj is None:
            raise ResourceNotFoundError(f"Project '{project_id}' was not found.")
        if proj.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to reference this project.")
    if workflow_run_id is not None:
        wf = db.get(WorkflowRun, workflow_run_id)
        if wf is None:
            raise ResourceNotFoundError(f"Workflow '{workflow_run_id}' was not found.")
        if wf.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to reference this workflow.")


def get_owned_tool_execution_or_raise(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ExternalToolExecution:
    """Load an ExternalToolExecution record and enforce strict owner isolation."""
    row = db.get(ExternalToolExecution, execution_id)
    if row is None:
        raise ResourceNotFoundError(f"Tool execution '{execution_id}' was not found.")
    if row.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this tool execution.")
    return row


def _serialize_execution(row: ExternalToolExecution) -> ExternalToolExecutionRead:
    return ExternalToolExecutionRead(
        id=row.id,
        owner_id=row.owner_id,
        project_id=row.project_id,
        workflow_run_id=row.workflow_run_id,
        tool_id=row.tool_id,
        tool_name=row.tool_name,
        category=row.category,
        permission_level=row.permission_level,
        requires_approval=row.requires_approval,
        status=row.status,
        idempotency_key=row.idempotency_key,
        requested_by_agent=row.requested_by_agent,
        granted_permissions=list(row.granted_permissions_json or []),
        arguments=redact_sensitive_data(dict(row.arguments_json or {})),
        output=redact_sensitive_data(dict(row.output_json or {})),
        error_message=row.error_message,
        error_code=row.error_code,
        is_live_data=row.is_live_data,
        attempts_made=row.attempts_made,
        max_attempts=row.max_attempts,
        duration_ms=row.duration_ms,
        approved_by_user_id=row.approved_by_user_id,
        approval_decision=row.approval_decision,
        approval_reason=row.approval_reason,
        approved_at=row.approved_at,
        cancel_requested=row.cancel_requested,
        started_at=row.started_at,
        completed_at=row.completed_at,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def list_tools(
    db: Session,
    *,
    owner_id: uuid.UUID,
    category: str | None = None,
    registry: ExternalToolRegistry | None = None,
) -> ExternalToolListResponse:
    """Return all available registered tools with user enable/disable overrides applied."""
    reg = registry or build_external_tool_registry_for_user(owner_id)
    overrides = _load_user_overrides(db, owner_id)
    items = reg.list_tools(overrides=overrides, category=category)
    return ExternalToolListResponse(items=items, total=len(items))


def get_tool_detail(
    db: Session,
    *,
    owner_id: uuid.UUID,
    tool_id: str,
    registry: ExternalToolRegistry | None = None,
) -> ExternalToolDefinition:
    """Return full schema and configuration status for one registered tool."""
    reg = registry or build_external_tool_registry_for_user(owner_id)
    overrides = _load_user_overrides(db, owner_id)
    try:
        return reg.get_entry(tool_id, overrides=overrides).definition
    except ExternalToolNotFoundError as exc:
        raise ResourceNotFoundError(str(exc)) from exc


def set_tool_enabled(
    db: Session,
    *,
    owner_id: uuid.UUID,
    tool_id: str,
    enabled: bool,
    registry: ExternalToolRegistry | None = None,
) -> ExternalToolDefinition:
    """Enable or disable a registered tool strictly for the authenticated user."""
    reg = registry or build_external_tool_registry_for_user(owner_id)
    try:
        reg.get_entry(tool_id)
    except ExternalToolNotFoundError as exc:
        raise ResourceNotFoundError(str(exc)) from exc

    cfg = db.scalar(
        select(ExternalToolConfig).where(
            ExternalToolConfig.owner_id == owner_id,
            ExternalToolConfig.tool_id == tool_id,
        )
    )
    try:
        if cfg is None:
            db.add(ExternalToolConfig(owner_id=owner_id, tool_id=tool_id, enabled=enabled))
        else:
            cfg.enabled = enabled
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning(
            "Failed updating tool enabled state for '%s': %s",
            tool_id,
            type(exc).__name__,
        )
        raise ServiceDatabaseError("Unable to update tool status.") from exc

    overrides = _load_user_overrides(db, owner_id)
    return reg.get_entry(tool_id, overrides=overrides).definition


def request_tool_execution(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: ExternalToolExecuteRequest,
    registry: ExternalToolRegistry | None = None,
    executor: ReliableToolExecutor | None = None,
    allow_pre_approved: bool = False,
    approved_by_user_id: uuid.UUID | None = None,
) -> ExternalToolExecutionRead:
    """Validate permissions/args, deduplicate idempotency keys, and execute or queue HITL approval."""
    _validate_optional_links(
        db,
        owner_id=owner_id,
        project_id=payload.project_id,
        workflow_run_id=payload.workflow_run_id,
    )

    if payload.idempotency_key:
        existing = db.scalar(
            select(ExternalToolExecution).where(
                ExternalToolExecution.owner_id == owner_id,
                ExternalToolExecution.tool_id == payload.tool_id,
                ExternalToolExecution.idempotency_key == payload.idempotency_key,
            )
        )
        if existing is not None:
            return _serialize_execution(existing)

    reg = registry or build_external_tool_registry_for_user(owner_id)
    exec_runner = executor or ReliableToolExecutor(reg)
    overrides = _load_user_overrides(db, owner_id)

    try:
        entry = reg.get_entry(payload.tool_id, overrides=overrides)
    except ExternalToolNotFoundError as exc:
        raise ResourceNotFoundError(str(exc)) from exc

    defn = entry.definition
    if not defn.enabled:
        raise ConflictError(f"Tool '{payload.tool_id}' is disabled for your account.")

    granted_set = {str(p).upper() for p in payload.granted_permissions}
    if defn.permission_level not in granted_set:
        raise ForbiddenError(
            f"Permission '{defn.permission_level}' must be granted to invoke '{payload.tool_id}'."
        )

    # Validate arguments against strict Pydantic input schema
    try:
        reg.validate_input(entry, payload.arguments)
    except (ExternalToolValidationError, ExternalToolSecurityError) as exc:
        raise ExternalToolValidationError(redact_sensitive_text(str(exc))) from exc

    if not defn.configured:
        raise ConflictError(
            defn.configuration_note or f"Tool '{payload.tool_id}' is not configured."
        )

    redacted_args = redact_sensitive_data(payload.arguments)
    needs_hitl = defn.requires_approval or defn.permission_level in {"WRITE", "DESTRUCTIVE"}

    # Never allow an agent to approve its own restricted action!
    explicit_human_approval = (
        allow_pre_approved and approved_by_user_id is not None and approved_by_user_id == owner_id
    )
    if needs_hitl and not explicit_human_approval:
        allow_pre_approved = False

    if needs_hitl and not allow_pre_approved:
        row = ExternalToolExecution(
            owner_id=owner_id,
            project_id=payload.project_id,
            workflow_run_id=payload.workflow_run_id,
            tool_id=defn.tool_id,
            tool_name=defn.name,
            category=defn.category,
            permission_level=defn.permission_level,
            requires_approval=True,
            status=ExternalToolExecutionStatus.AWAITING_APPROVAL,
            idempotency_key=payload.idempotency_key,
            requested_by_agent=payload.requested_by_agent,
            granted_permissions_json=sorted(granted_set),
            arguments_json=redacted_args if isinstance(redacted_args, dict) else {},
            output_json={},
            is_live_data=entry.is_live_data,
            max_attempts=defn.retry_policy.max_attempts if defn.retry_policy.retryable else 1,
        )
        try:
            db.add(row)
            db.commit()
            db.refresh(row)
        except SQLAlchemyError as exc:
            db.rollback()
            raise ServiceDatabaseError("Unable to persist pending tool approval record.") from exc
        return _serialize_execution(row)

    # Run immediately (READ tool cleanly authorized, OR explicit owner workflow-level HITL approval)
    now_approved = _now_utc() if (needs_hitl and explicit_human_approval) else None
    row = ExternalToolExecution(
        owner_id=owner_id,
        project_id=payload.project_id,
        workflow_run_id=payload.workflow_run_id,
        tool_id=defn.tool_id,
        tool_name=defn.name,
        category=defn.category,
        permission_level=defn.permission_level,
        requires_approval=needs_hitl,
        status=ExternalToolExecutionStatus.RUNNING,
        idempotency_key=payload.idempotency_key,
        requested_by_agent=payload.requested_by_agent,
        granted_permissions_json=sorted(granted_set),
        arguments_json=redacted_args if isinstance(redacted_args, dict) else {},
        output_json={},
        is_live_data=entry.is_live_data,
        max_attempts=defn.retry_policy.max_attempts if defn.retry_policy.retryable else 1,
        approved_by_user_id=approved_by_user_id if now_approved else None,
        approval_decision="APPROVED" if now_approved else None,
        approval_reason=(
            "Approved via authenticated human workflow gate."
            if now_approved
            else None
        ),
        approved_at=now_approved,
        started_at=_now_utc(),
    )
    try:
        db.add(row)
        db.flush()

        def _should_cancel() -> bool:
            db.refresh(row, attribute_names=["cancel_requested"])
            return bool(row.cancel_requested)

        result = exec_runner.execute(
            payload.tool_id,
            payload.arguments,
            granted_permissions=granted_set,
            human_approved=allow_pre_approved,
            user_overrides=overrides,
            should_cancel=_should_cancel,
        )
        row.status = ExternalToolExecutionStatus(result.status)
        row.output_json = (
            redact_sensitive_data(result.output) if isinstance(result.output, dict) else {}
        )
        row.error_message = (
            redact_sensitive_text(result.error_message) if result.error_message else None
        )
        row.error_code = result.error_code
        row.attempts_made = result.attempts_made
        row.duration_ms = result.duration_ms
        row.completed_at = _now_utc()
        db.commit()
        db.refresh(row)
    except (
        ExternalToolValidationError,
        ExternalToolSecurityError,
        ExternalToolPermissionError,
        ExternalToolApprovalRequiredError,
        ExternalToolConfigurationError,
        ExternalToolDisabledError,
    ) as exc:
        db.rollback()
        raise ExternalToolValidationError(redact_sensitive_text(str(exc))) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed persisting external tool execution record: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to persist tool execution audit record.") from exc

    return _serialize_execution(row)


def approve_and_execute_tool(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: ExternalToolDecisionRequest | None = None,
    registry: ExternalToolRegistry | None = None,
    executor: ReliableToolExecutor | None = None,
) -> ExternalToolExecutionRead:
    """Explicitly approve a restricted AWAITING_APPROVAL tool execution as its human owner and run it."""
    row = get_owned_tool_execution_or_raise(db, execution_id=execution_id, owner_id=owner_id)
    if row.status != ExternalToolExecutionStatus.AWAITING_APPROVAL:
        raise ConflictError(
            f"Tool execution '{execution_id}' cannot be approved in status '{row.status.value}'."
        )

    reg = registry or build_external_tool_registry_for_user(owner_id)
    exec_runner = executor or ReliableToolExecutor(reg)
    overrides = _load_user_overrides(db, owner_id)

    row.approved_by_user_id = owner_id
    row.approval_decision = "APPROVED"
    row.approval_reason = payload.reason.strip() if payload and payload.reason else None
    row.approved_at = _now_utc()
    row.status = ExternalToolExecutionStatus.RUNNING
    row.started_at = _now_utc()

    try:
        db.flush()
        result = exec_runner.execute(
            row.tool_id,
            dict(row.arguments_json or {}),
            granted_permissions=set(row.granted_permissions_json or ["READ", "WRITE"]),
            human_approved=True,
            user_overrides=overrides,
        )
        row.status = ExternalToolExecutionStatus(result.status)
        row.output_json = (
            redact_sensitive_data(result.output) if isinstance(result.output, dict) else {}
        )
        row.error_message = (
            redact_sensitive_text(result.error_message) if result.error_message else None
        )
        row.error_code = result.error_code
        row.attempts_made = result.attempts_made
        row.duration_ms = result.duration_ms
        row.completed_at = _now_utc()
        db.commit()
        db.refresh(row)
    except (ExternalToolValidationError, ExternalToolSecurityError, ExternalToolConfigurationError) as exc:
        row.status = ExternalToolExecutionStatus.FAILED
        row.error_message = redact_sensitive_text(str(exc))
        row.error_code = getattr(exc, "error_code", "TOOL_ERROR")
        row.completed_at = _now_utc()
        db.commit()
        db.refresh(row)
    except SQLAlchemyError as exc:
        db.rollback()
        raise ServiceDatabaseError("Unable to execute approved tool request.") from exc

    return _serialize_execution(row)


def reject_tool_execution(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: ExternalToolDecisionRequest | None = None,
) -> ExternalToolExecutionRead:
    """Reject a restricted AWAITING_APPROVAL tool request cleanly without executing it."""
    row = get_owned_tool_execution_or_raise(db, execution_id=execution_id, owner_id=owner_id)
    if row.status != ExternalToolExecutionStatus.AWAITING_APPROVAL:
        raise ConflictError(
            f"Tool execution '{execution_id}' cannot be rejected in status '{row.status.value}'."
        )
    row.approved_by_user_id = owner_id
    row.approval_decision = "REJECTED"
    row.approval_reason = payload.reason.strip() if payload and payload.reason else "Rejected by user."
    row.approved_at = _now_utc()
    row.status = ExternalToolExecutionStatus.REJECTED
    row.completed_at = _now_utc()
    try:
        db.commit()
        db.refresh(row)
    except SQLAlchemyError as exc:
        db.rollback()
        raise ServiceDatabaseError("Unable to record tool rejection.") from exc
    return _serialize_execution(row)


def cancel_tool_execution(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ExternalToolExecutionRead:
    """Cancel an eligible PENDING, AWAITING_APPROVAL, or RUNNING tool execution."""
    row = get_owned_tool_execution_or_raise(db, execution_id=execution_id, owner_id=owner_id)
    if row.status in _TERMINAL_STATUSES:
        raise ConflictError(
            f"Tool execution '{execution_id}' cannot be cancelled in status '{row.status.value}'."
        )
    row.cancel_requested = True
    row.status = ExternalToolExecutionStatus.CANCELLED
    row.error_message = "Cancelled by authenticated user."
    row.error_code = "CANCELLED"
    row.completed_at = _now_utc()
    try:
        db.commit()
        db.refresh(row)
    except SQLAlchemyError as exc:
        db.rollback()
        raise ServiceDatabaseError("Unable to cancel tool execution.") from exc
    return _serialize_execution(row)


def _ensure_tool_execution_deletable(row: ExternalToolExecution) -> None:
    """Block deleting active, running, awaiting-approval, or still-cancelling tool executions."""
    if row.status == ExternalToolExecutionStatus.RUNNING:
        raise ConflictError("Cannot delete a tool execution while it is RUNNING.")
    if row.cancel_requested and row.status != ExternalToolExecutionStatus.CANCELLED:
        raise ConflictError(
            "Cannot delete a tool execution while cancellation is still being processed."
        )
    if row.status not in _TERMINAL_STATUSES:
        raise ConflictError(
            f"Only terminal tool executions (SUCCEEDED, FAILED, CANCELLED, REJECTED) can be deleted "
            f"(current status: {row.status.value})."
        )


def delete_tool_execution(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> None:
    """Delete one owned terminal ExternalToolExecution inside a transaction without touching related resources."""
    row = get_owned_tool_execution_or_raise(db, execution_id=execution_id, owner_id=owner_id)
    _ensure_tool_execution_deletable(row)
    try:
        db.execute(
            delete(ExternalToolExecution).where(
                ExternalToolExecution.id == row.id,
                ExternalToolExecution.owner_id == owner_id,
            )
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning(
            "Failed deleting tool execution %s: %s",
            execution_id,
            type(exc).__name__,
        )
        raise ServiceDatabaseError("Unable to delete tool execution record.") from exc


def list_tool_executions(
    db: Session,
    *,
    owner_id: uuid.UUID,
    tool_id: str | None = None,
    category: str | None = None,
    status_filter: ExternalToolExecutionStatus | None = None,
    limit: int = 25,
    offset: int = 0,
) -> ExternalToolExecutionListResponse:
    """List paginated external tool audit records owned by the authenticated user."""
    filters = [ExternalToolExecution.owner_id == owner_id]
    if tool_id:
        filters.append(ExternalToolExecution.tool_id == tool_id.strip())
    if category:
        filters.append(ExternalToolExecution.category == category.strip())
    if status_filter is not None:
        filters.append(ExternalToolExecution.status == status_filter)

    total = db.scalar(select(func.count(ExternalToolExecution.id)).where(*filters)) or 0
    rows = list(
        db.scalars(
            select(ExternalToolExecution)
            .where(*filters)
            .order_by(ExternalToolExecution.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return ExternalToolExecutionListResponse(
        items=[_serialize_execution(r) for r in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


def get_tool_execution_detail(
    db: Session,
    *,
    execution_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ExternalToolExecutionRead:
    """Return full redacted detail for a single owned tool execution."""
    row = get_owned_tool_execution_or_raise(db, execution_id=execution_id, owner_id=owner_id)
    return _serialize_execution(row)


__all__ = [
    "approve_and_execute_tool",
    "build_external_tool_registry_for_user",
    "cancel_tool_execution",
    "delete_tool_execution",
    "get_owned_tool_execution_or_raise",
    "get_tool_detail",
    "get_tool_execution_detail",
    "list_tool_executions",
    "list_tools",
    "reject_tool_execution",
    "request_tool_execution",
    "set_tool_enabled",
]
