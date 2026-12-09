"""Service facade for Phase 10 Governance APIs: requests, decisions, policies, audit, notifications."""

from collections.abc import Mapping
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any
import uuid

from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.orchestration.secret_crypto import is_encrypted_envelope  # noqa: E402
from ai_engine.tools.schemas import redact_sensitive_data, redact_sensitive_text  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    GovernanceNotificationType,
    RiskLevel,
)
from app.models.governance import (  # noqa: E402
    ApprovalAuditLog,
    ApprovalPolicy,
    ApprovalRequest,
    GovernanceNotification,
    sanitize_governance_text,
)
from app.schemas.governance import (  # noqa: E402
    ApprovalApproveRequest,
    ApprovalAuditLogListResponse,
    ApprovalAuditLogRead,
    ApprovalDecisionResponse,
    ApprovalPolicyCreateRequest,
    ApprovalPolicyListResponse,
    ApprovalPolicyRead,
    ApprovalPolicyUpdateRequest,
    ApprovalRejectRequest,
    ApprovalRequestListResponse,
    ApprovalRequestRead,
    GovernanceNotificationListResponse,
    GovernanceNotificationRead,
    GovernanceNotificationReadAllResponse,
)
from app.schemas.orchestration import WorkflowApproveRequest, WorkflowRejectRequest  # noqa: E402
from app.schemas.planner import PlanApproveRequest, PlanRejectRequest  # noqa: E402
from app.schemas.tools import ExternalToolDecisionRequest  # noqa: E402
from app.services import (  # noqa: E402
    approval_policy_service,
    execution_service,
    orchestration_service,
    planner_service,
    tool_service,
)
from app.services.approval_service import ApprovalService  # noqa: E402
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
)

_BLOCKED_RESPONSE_KEYS: frozenset[str] = frozenset(
    {
        "encrypted_arguments",
        "encrypted_task_specs",
        "encrypted_task_overrides",
        "plaintext_specs",
        "raw_arguments",
        "raw_headers",
        "password_hash",
        "workflow_encryption_key",
        "jwt_secret_key",
    }
)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _scrub_text(value: str | None) -> str | None:
    if value is None:
        return None
    if is_encrypted_envelope(value):
        return "[REDACTED]"
    return sanitize_governance_text(redact_sensitive_text(str(value)))


def _scrub_governance_value(value: Any) -> Any:
    """Recursively strip ciphertext, blocked credential keys, and secret patterns."""
    if isinstance(value, Mapping):
        cleaned: dict[str, Any] = {}
        for raw_key, raw_val in value.items():
            key_str = str(raw_key)
            if key_str.lower() in _BLOCKED_RESPONSE_KEYS:
                cleaned[key_str] = "[REDACTED]"
            else:
                cleaned[key_str] = _scrub_governance_value(raw_val)
        redacted = redact_sensitive_data(cleaned)
        return redacted if isinstance(redacted, dict) else {}
    if isinstance(value, (list, tuple)):
        return [_scrub_governance_value(item) for item in value]
    if isinstance(value, str):
        if is_encrypted_envelope(value):
            return "[REDACTED]"
        return sanitize_governance_text(redact_sensitive_text(value))
    return value


def _serialize_request(row: ApprovalRequest) -> ApprovalRequestRead:
    raw_payload = row.redacted_payload_json if isinstance(row.redacted_payload_json, dict) else {}
    raw_snapshot = row.policy_snapshot_json if isinstance(row.policy_snapshot_json, dict) else {}
    scrubbed_payload = _scrub_governance_value(raw_payload)
    scrubbed_snapshot = _scrub_governance_value(raw_snapshot)
    return ApprovalRequestRead(
        id=row.id,
        owner_id=row.owner_id,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        workflow_run_id=row.workflow_run_id,
        status=row.status,
        risk_level=row.risk_level,
        risk_score=int(row.risk_score),
        risk_factors=[str(item) for item in (row.risk_factors_json or [])],
        policy_id=row.policy_id,
        policy_snapshot=scrubbed_snapshot if isinstance(scrubbed_snapshot, dict) else {},
        requested_by_agent=row.requested_by_agent,
        action_spec_hash=row.action_spec_hash,
        redacted_payload=scrubbed_payload if isinstance(scrubbed_payload, dict) else {},
        expires_at=_as_utc(row.expires_at),
        decided_by_user_id=row.decided_by_user_id,
        decision_comment=_scrub_text(row.decision_comment),
        decided_at=_as_utc(row.decided_at),
        consumed_at=_as_utc(row.consumed_at),
        created_at=_as_utc(row.created_at) or _now_utc(),
        updated_at=_as_utc(row.updated_at) or _now_utc(),
    )


def _serialize_policy(row: ApprovalPolicy) -> ApprovalPolicyRead:
    return ApprovalPolicyRead(
        id=row.id,
        owner_id=row.owner_id,
        is_system=row.owner_id is None,
        scope_type=row.scope_type,
        scope_key=row.scope_key,
        auto_approve_max_risk=row.auto_approve_max_risk,
        require_comment_on_reject=bool(row.require_comment_on_reject),
        require_comment_on_critical_approve=bool(row.require_comment_on_critical_approve),
        default_ttl_seconds=int(row.default_ttl_seconds),
        enabled=bool(row.enabled),
        policy_version=int(row.policy_version),
        created_at=_as_utc(row.created_at) or _now_utc(),
        updated_at=_as_utc(row.updated_at) or _now_utc(),
    )


def _serialize_audit(row: ApprovalAuditLog) -> ApprovalAuditLogRead:
    raw_details = row.details_json if isinstance(row.details_json, dict) else {}
    scrubbed_details = _scrub_governance_value(raw_details)
    return ApprovalAuditLogRead(
        id=row.id,
        owner_id=row.owner_id,
        approval_request_id=row.approval_request_id,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        event_type=row.event_type,
        risk_level=row.risk_level,
        action_spec_hash=row.action_spec_hash,
        requested_by_agent=row.requested_by_agent,
        decided_by_user_id=row.decided_by_user_id,
        decision_comment=_scrub_text(row.decision_comment),
        details=scrubbed_details if isinstance(scrubbed_details, dict) else {},
        created_at=_as_utc(row.created_at) or _now_utc(),
    )


def _serialize_notification(row: GovernanceNotification) -> GovernanceNotificationRead:
    return GovernanceNotificationRead(
        id=row.id,
        owner_id=row.owner_id,
        approval_request_id=row.approval_request_id,
        notification_type=row.notification_type,
        severity=row.severity,
        title=_scrub_text(row.title) or "",
        message=_scrub_text(row.message) or "",
        is_read=bool(row.is_read),
        read_at=_as_utc(row.read_at),
        created_at=_as_utc(row.created_at) or _now_utc(),
    )


def _get_owned_request_or_404(
    db: Session,
    *,
    request_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ApprovalRequest:
    """Return owned ApprovalRequest or raise identical 404 for missing and cross-user IDs."""
    try:
        return ApprovalService.get_approval_request(db, request_id=request_id, owner_id=owner_id)
    except (ResourceNotFoundError, ForbiddenError) as exc:
        raise ResourceNotFoundError("Approval request not found.") from exc


def _ensure_pending_and_unexpired(
    db: Session,
    *,
    request_id: uuid.UUID,
    owner_id: uuid.UUID,
    action_label: str,
) -> ApprovalRequest:
    req = _get_owned_request_or_404(db, request_id=request_id, owner_id=owner_id)
    if req.status != ApprovalStatus.PENDING:
        raise ConflictError(
            f"Approval request '{request_id}' cannot be {action_label} in status '{req.status.value}'."
        )
    now_utc = _now_utc()
    exp = _as_utc(req.expires_at)
    if exp is not None and now_utc >= exp:
        ApprovalService.expire_overdue_requests(db, owner_id=owner_id, now=now_utc, commit=True)
        raise ConflictError(
            f"Approval request '{request_id}' has expired and can no longer be {action_label}."
        )
    return req


def list_approval_requests(
    db: Session,
    *,
    owner_id: uuid.UUID,
    status: ApprovalStatus | None = None,
    risk_level: RiskLevel | None = None,
    entity_type: ApprovalEntityType | None = None,
    workflow_run_id: uuid.UUID | None = None,
    requested_by_agent: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    limit: int = 25,
    offset: int = 0,
) -> ApprovalRequestListResponse:
    page = ApprovalService.list_approval_requests(
        db,
        owner_id=owner_id,
        status=status,
        risk_level=risk_level,
        entity_type=entity_type,
        workflow_run_id=workflow_run_id,
        requested_by_agent=requested_by_agent,
        created_after=created_after,
        created_before=created_before,
        limit=limit,
        offset=offset,
    )
    return ApprovalRequestListResponse(
        items=[_serialize_request(row) for row in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )


def get_approval_request(
    db: Session,
    *,
    request_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ApprovalRequestRead:
    req = _get_owned_request_or_404(db, request_id=request_id, owner_id=owner_id)
    return _serialize_request(req)


def approve_approval_request(
    db: Session,
    *,
    request_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: ApprovalApproveRequest | None = None,
) -> ApprovalDecisionResponse:
    """Approve a pending request through its authoritative domain service (preserving all integrity checks)."""
    req = _ensure_pending_and_unexpired(
        db,
        request_id=request_id,
        owner_id=owner_id,
        action_label="approved",
    )
    raw_comment = payload.comment if payload else None
    clean_comment = _scrub_text(raw_comment.strip()) if raw_comment and raw_comment.strip() else None
    snapshot = req.policy_snapshot_json if isinstance(req.policy_snapshot_json, dict) else {}
    if req.risk_level == RiskLevel.CRITICAL and snapshot.get("require_comment_on_critical_approve", True):
        if not clean_comment:
            raise ConflictError("An approval comment is required for CRITICAL-risk requests.")

    has_plan_edits = bool(
        payload
        and (
            payload.project_name is not None
            or payload.project_description is not None
            or payload.tasks is not None
            or payload.resume_immediately
        )
    )
    if has_plan_edits and req.entity_type not in (
        ApprovalEntityType.PLANNING_SESSION,
        ApprovalEntityType.WORKFLOW_PLAN,
    ):
        raise ConflictError(
            f"Plan override fields are not valid for '{req.entity_type.value}' approval requests."
        )

    outcome_status: str
    if req.entity_type == ApprovalEntityType.EXTERNAL_TOOL:
        tool_res = tool_service.approve_and_execute_tool(
            db,
            execution_id=req.entity_id,
            owner_id=owner_id,
            payload=ExternalToolDecisionRequest(reason=clean_comment),
        )
        outcome_status = tool_res.status.value
    elif req.entity_type == ApprovalEntityType.EXECUTION_SESSION:
        exec_res = execution_service.approve_execution(
            db,
            req.entity_id,
            owner_id=owner_id,
            decision_comment=clean_comment,
        )
        outcome_status = exec_res.status.value
    elif req.entity_type == ApprovalEntityType.PLANNING_SESSION:
        plan_payload = (
            PlanApproveRequest(
                project_name=payload.project_name,
                project_description=payload.project_description,
                tasks=payload.tasks,
            )
            if payload and (payload.project_name is not None or payload.project_description is not None or payload.tasks is not None)
            else None
        )
        plan_res = planner_service.approve_planning_session(
            db,
            req.entity_id,
            owner_id=owner_id,
            payload=plan_payload,
            decision_comment=clean_comment,
        )
        outcome_status = plan_res.plan.status.value
    elif req.entity_type in (ApprovalEntityType.WORKFLOW_TOOL, ApprovalEntityType.WORKFLOW_PLAN):
        wf_row = orchestration_service._get_owned_workflow_or_raise(db, req.entity_id, owner_id)
        if req.entity_type == ApprovalEntityType.WORKFLOW_TOOL and wf_row.current_stage != "TOOL_APPROVAL":
            raise ConflictError("Workflow is no longer paused at the TOOL_APPROVAL gate.")
        if req.entity_type == ApprovalEntityType.WORKFLOW_PLAN and wf_row.current_stage != "HUMAN_APPROVAL":
            raise ConflictError("Workflow is no longer paused at the HUMAN_APPROVAL gate.")
        wf_payload = (
            WorkflowApproveRequest(
                project_name=payload.project_name,
                project_description=payload.project_description,
                tasks=payload.tasks,
                resume_immediately=payload.resume_immediately,
            )
            if payload
            else None
        )
        wf_res = orchestration_service.approve_workflow(
            db,
            req.entity_id,
            owner_id=owner_id,
            payload=wf_payload,
            decision_comment=clean_comment,
        )
        outcome_status = wf_res.workflow_status.value
    else:
        raise ConflictError(f"Unsupported approval entity type '{req.entity_type.value}'.")

    db.expire_all()
    updated_req = ApprovalService.get_approval_request(db, request_id=request_id, owner_id=owner_id)
    return ApprovalDecisionResponse(
        request=_serialize_request(updated_req),
        entity_type=updated_req.entity_type,
        entity_id=updated_req.entity_id,
        outcome_status=outcome_status,
        detail=f"Approved {updated_req.entity_type.value} request ({outcome_status}).",
    )


def reject_approval_request(
    db: Session,
    *,
    request_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: ApprovalRejectRequest | None = None,
) -> ApprovalDecisionResponse:
    """Reject a pending request cleanly across both governance state and its domain entity."""
    req = _ensure_pending_and_unexpired(
        db,
        request_id=request_id,
        owner_id=owner_id,
        action_label="rejected",
    )
    raw_reason = payload.reason if payload else None
    clean_reason = _scrub_text(raw_reason.strip()) if raw_reason and raw_reason.strip() else None
    snapshot = req.policy_snapshot_json if isinstance(req.policy_snapshot_json, dict) else {}
    if snapshot.get("require_comment_on_reject", True) and not clean_reason:
        raise ConflictError("A rejection reason is required by the active approval policy.")

    outcome_status: str
    if req.entity_type == ApprovalEntityType.EXTERNAL_TOOL:
        tool_res = tool_service.reject_tool_execution(
            db,
            execution_id=req.entity_id,
            owner_id=owner_id,
            payload=ExternalToolDecisionRequest(reason=clean_reason),
        )
        outcome_status = tool_res.status.value
    elif req.entity_type == ApprovalEntityType.EXECUTION_SESSION:
        exec_res = execution_service.reject_execution(
            db,
            req.entity_id,
            owner_id=owner_id,
            reason=clean_reason,
        )
        outcome_status = exec_res.status.value
    elif req.entity_type == ApprovalEntityType.PLANNING_SESSION:
        plan_res = planner_service.reject_planning_session(
            db,
            req.entity_id,
            owner_id=owner_id,
            payload=PlanRejectRequest(reason=clean_reason),
        )
        outcome_status = plan_res.status.value
    elif req.entity_type in (ApprovalEntityType.WORKFLOW_TOOL, ApprovalEntityType.WORKFLOW_PLAN):
        wf_row = orchestration_service._get_owned_workflow_or_raise(db, req.entity_id, owner_id)
        if req.entity_type == ApprovalEntityType.WORKFLOW_TOOL and wf_row.current_stage != "TOOL_APPROVAL":
            raise ConflictError("Workflow is no longer paused at the TOOL_APPROVAL gate.")
        if req.entity_type == ApprovalEntityType.WORKFLOW_PLAN and wf_row.current_stage != "HUMAN_APPROVAL":
            raise ConflictError("Workflow is no longer paused at the HUMAN_APPROVAL gate.")
        wf_res = orchestration_service.reject_workflow(
            db,
            req.entity_id,
            owner_id=owner_id,
            payload=WorkflowRejectRequest(reason=clean_reason),
        )
        outcome_status = wf_res.workflow_status.value
    else:
        raise ConflictError(f"Unsupported approval entity type '{req.entity_type.value}'.")

    db.expire_all()
    updated_req = ApprovalService.get_approval_request(db, request_id=request_id, owner_id=owner_id)
    return ApprovalDecisionResponse(
        request=_serialize_request(updated_req),
        entity_type=updated_req.entity_type,
        entity_id=updated_req.entity_id,
        outcome_status=outcome_status,
        detail=f"Rejected {updated_req.entity_type.value} request ({outcome_status}).",
    )


def list_policies(
    db: Session,
    *,
    owner_id: uuid.UUID,
    include_system: bool = True,
    scope_type: str | None = None,
    enabled: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ApprovalPolicyListResponse:
    rows, total = approval_policy_service.list_policies_for_user(
        db,
        owner_id=owner_id,
        include_system=include_system,
        scope_type=scope_type,
        enabled=enabled,
        limit=limit,
        offset=offset,
    )
    bounded_limit = max(1, min(int(limit), 200))
    bounded_offset = max(0, int(offset))
    return ApprovalPolicyListResponse(
        items=[_serialize_policy(row) for row in rows],
        total=total,
        limit=bounded_limit,
        offset=bounded_offset,
    )


def get_policy(
    db: Session,
    *,
    policy_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ApprovalPolicyRead:
    try:
        policy = approval_policy_service.get_policy_for_user(
            db,
            policy_id=policy_id,
            owner_id=owner_id,
        )
    except (ResourceNotFoundError, ForbiddenError) as exc:
        raise ResourceNotFoundError("Approval policy not found.") from exc
    return _serialize_policy(policy)


def create_policy(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: ApprovalPolicyCreateRequest,
) -> ApprovalPolicyRead:
    policy = approval_policy_service.create_user_policy(
        db,
        owner_id=owner_id,
        scope_type=payload.scope_type,
        scope_key=payload.scope_key,
        auto_approve_max_risk=payload.auto_approve_max_risk,
        require_comment_on_reject=payload.require_comment_on_reject,
        require_comment_on_critical_approve=payload.require_comment_on_critical_approve,
        default_ttl_seconds=payload.default_ttl_seconds,
        enabled=payload.enabled,
    )
    return _serialize_policy(policy)


def update_policy(
    db: Session,
    *,
    policy_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: ApprovalPolicyUpdateRequest,
) -> ApprovalPolicyRead:
    # Mask cross-user private policy existence with 404 while preserving 403 on readable system policies.
    try:
        approval_policy_service.get_policy_for_user(
            db,
            policy_id=policy_id,
            owner_id=owner_id,
        )
    except (ResourceNotFoundError, ForbiddenError) as exc:
        raise ResourceNotFoundError("Approval policy not found.") from exc

    policy = approval_policy_service.update_user_policy(
        db,
        policy_id=policy_id,
        owner_id=owner_id,
        auto_approve_max_risk=payload.auto_approve_max_risk,
        require_comment_on_reject=payload.require_comment_on_reject,
        require_comment_on_critical_approve=payload.require_comment_on_critical_approve,
        default_ttl_seconds=payload.default_ttl_seconds,
        enabled=payload.enabled,
    )
    return _serialize_policy(policy)


def list_audit_logs(
    db: Session,
    *,
    owner_id: uuid.UUID,
    approval_request_id: uuid.UUID | None = None,
    entity_type: ApprovalEntityType | None = None,
    entity_id: uuid.UUID | None = None,
    event_type: ApprovalAuditEventType | None = None,
    risk_level: RiskLevel | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ApprovalAuditLogListResponse:
    bounded_limit = max(1, min(int(limit), 200))
    bounded_offset = max(0, int(offset))
    try:
        page = ApprovalService.list_audit_logs(
            db,
            owner_id=owner_id,
            approval_request_id=approval_request_id,
            entity_type=entity_type,
            entity_id=entity_id,
            event_type=event_type,
            risk_level=risk_level,
            created_after=created_after,
            created_before=created_before,
            limit=limit,
            offset=offset,
        )
    except ForbiddenError:
        return ApprovalAuditLogListResponse(
            items=[],
            total=0,
            limit=bounded_limit,
            offset=bounded_offset,
        )
    return ApprovalAuditLogListResponse(
        items=[_serialize_audit(row) for row in page.items],
        total=page.total,
        limit=page.limit,
        offset=page.offset,
    )


def get_request_audit_history(
    db: Session,
    *,
    request_id: uuid.UUID,
    owner_id: uuid.UUID,
    limit: int = 100,
    offset: int = 0,
) -> ApprovalAuditLogListResponse:
    _get_owned_request_or_404(db, request_id=request_id, owner_id=owner_id)
    return list_audit_logs(
        db,
        owner_id=owner_id,
        approval_request_id=request_id,
        limit=limit,
        offset=offset,
    )


def list_notifications(
    db: Session,
    *,
    owner_id: uuid.UUID,
    unread_only: bool = False,
    notification_type: GovernanceNotificationType | None = None,
    severity: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> GovernanceNotificationListResponse:
    page = ApprovalService.list_notifications(
        db,
        owner_id=owner_id,
        unread_only=unread_only,
        notification_type=notification_type,
        severity=severity,
        limit=limit,
        offset=offset,
    )
    return GovernanceNotificationListResponse(
        items=[_serialize_notification(row) for row in page.items],
        total=page.total,
        unread_count=page.unread_count,
        limit=page.limit,
        offset=page.offset,
    )


def get_notification(
    db: Session,
    *,
    notification_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> GovernanceNotificationRead:
    try:
        notif = ApprovalService.get_notification(
            db,
            notification_id=notification_id,
            owner_id=owner_id,
        )
    except (ResourceNotFoundError, ForbiddenError) as exc:
        raise ResourceNotFoundError("Notification not found.") from exc
    return _serialize_notification(notif)


def mark_notification_read(
    db: Session,
    *,
    notification_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> GovernanceNotificationRead:
    try:
        notif = ApprovalService.mark_notification_read(
            db,
            notification_id=notification_id,
            owner_id=owner_id,
            commit=True,
        )
    except (ResourceNotFoundError, ForbiddenError) as exc:
        raise ResourceNotFoundError("Notification not found.") from exc
    return _serialize_notification(notif)


def mark_all_notifications_read(
    db: Session,
    *,
    owner_id: uuid.UUID,
) -> GovernanceNotificationReadAllResponse:
    marked_count = ApprovalService.mark_all_notifications_read(
        db,
        owner_id=owner_id,
        commit=True,
    )
    return GovernanceNotificationReadAllResponse(
        marked_count=marked_count,
        detail=f"Marked {marked_count} governance notification(s) as read.",
    )
