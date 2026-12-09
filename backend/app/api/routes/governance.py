"""Authenticated Phase 10 Human-in-the-Loop Governance API routes."""

from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, TypeVar
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import (
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    GovernanceNotificationType,
    RiskLevel,
)
from app.models.user import User
from app.schemas.governance import (
    ApprovalApproveRequest,
    ApprovalAuditLogListResponse,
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
from app.services import governance_service
from app.services.approval_policy_service import PolicySafetyViolationError

router = APIRouter(prefix="/governance", tags=["governance"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]

_EnumT = TypeVar("_EnumT", bound=Enum)


def _parse_optional_enum(value: str | None, enum_cls: type[_EnumT], label: str) -> _EnumT | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().upper()
    try:
        return enum_cls(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid {label} filter '{value}'.",
        ) from exc


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_date_range(created_after: datetime | None, created_before: datetime | None) -> None:
    after_utc = _as_utc(created_after)
    before_utc = _as_utc(created_before)
    if after_utc is not None and before_utc is not None and after_utc > before_utc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="created_after must be earlier than or equal to created_before.",
        )


# ---------------------------------------------------------------------------
# 1. Approval Requests & Decisions
# ---------------------------------------------------------------------------


@router.get("/approvals", response_model=ApprovalRequestListResponse)
def list_approval_requests(
    current_user: CurrentUser,
    db: DbSession,
    status_filter: str | None = Query(default=None, alias="status"),
    risk_level: str | None = None,
    entity_type: str | None = None,
    workflow_run_id: uuid.UUID | None = None,
    requested_by_agent: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ApprovalRequestListResponse:
    """List paginated owner-scoped approval requests with optional status, entity, risk, and date filters."""
    _validate_date_range(created_after, created_before)
    return governance_service.list_approval_requests(
        db,
        owner_id=current_user.id,
        status=_parse_optional_enum(status_filter, ApprovalStatus, "approval status"),
        risk_level=_parse_optional_enum(risk_level, RiskLevel, "risk level"),
        entity_type=_parse_optional_enum(entity_type, ApprovalEntityType, "entity type"),
        workflow_run_id=workflow_run_id,
        requested_by_agent=requested_by_agent,
        created_after=created_after,
        created_before=created_before,
        limit=limit,
        offset=offset,
    )


@router.get("/approvals/{request_id}", response_model=ApprovalRequestRead)
def get_approval_request_detail(
    request_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ApprovalRequestRead:
    """Retrieve one approval request owned by the authenticated user."""
    return governance_service.get_approval_request(
        db,
        request_id=request_id,
        owner_id=current_user.id,
    )


@router.post("/approvals/{request_id}/approve", response_model=ApprovalDecisionResponse)
def approve_approval_request(
    request_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    payload: ApprovalApproveRequest | None = None,
) -> ApprovalDecisionResponse:
    """Approve a pending owned approval request via its canonical domain service."""
    return governance_service.approve_approval_request(
        db,
        request_id=request_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post("/approvals/{request_id}/reject", response_model=ApprovalDecisionResponse)
def reject_approval_request(
    request_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    payload: ApprovalRejectRequest | None = None,
) -> ApprovalDecisionResponse:
    """Reject a pending owned approval request atomically without executing the action."""
    return governance_service.reject_approval_request(
        db,
        request_id=request_id,
        owner_id=current_user.id,
        payload=payload,
    )


# ---------------------------------------------------------------------------
# 2. Approval Policies
# ---------------------------------------------------------------------------


@router.get("/policies", response_model=ApprovalPolicyListResponse)
def list_approval_policies(
    current_user: CurrentUser,
    db: DbSession,
    include_system: bool = True,
    scope_type: str | None = None,
    enabled: bool | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ApprovalPolicyListResponse:
    """List approval policies visible to the authenticated user (own + read-only system default)."""
    return governance_service.list_policies(
        db,
        owner_id=current_user.id,
        include_system=include_system,
        scope_type=scope_type,
        enabled=enabled,
        limit=limit,
        offset=offset,
    )


@router.get("/policies/{policy_id}", response_model=ApprovalPolicyRead)
def get_approval_policy_detail(
    policy_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ApprovalPolicyRead:
    """Retrieve details for an owned policy or read-only system default policy."""
    return governance_service.get_policy(
        db,
        policy_id=policy_id,
        owner_id=current_user.id,
    )


@router.post(
    "/policies",
    response_model=ApprovalPolicyRead,
    status_code=status.HTTP_201_CREATED,
)
def create_approval_policy(
    payload: ApprovalPolicyCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ApprovalPolicyRead:
    """Create a user-scoped approval policy validated against mandatory safety floors."""
    try:
        return governance_service.create_policy(
            db,
            owner_id=current_user.id,
            payload=payload,
        )
    except PolicySafetyViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.put("/policies/{policy_id}", response_model=ApprovalPolicyRead)
def update_approval_policy(
    policy_id: uuid.UUID,
    payload: ApprovalPolicyUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ApprovalPolicyRead:
    """Update an owned user approval policy; system policies are immutable (403)."""
    try:
        return governance_service.update_policy(
            db,
            policy_id=policy_id,
            owner_id=current_user.id,
            payload=payload,
        )
    except PolicySafetyViolationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


# ---------------------------------------------------------------------------
# 3. Read-Only Audit Trail
# ---------------------------------------------------------------------------


@router.get("/audit", response_model=ApprovalAuditLogListResponse)
def list_governance_audit_logs(
    current_user: CurrentUser,
    db: DbSession,
    approval_request_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    event_type: str | None = None,
    risk_level: str | None = None,
    created_after: datetime | None = None,
    created_before: datetime | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ApprovalAuditLogListResponse:
    """List paginated append-only governance audit events owned by the authenticated user."""
    _validate_date_range(created_after, created_before)
    return governance_service.list_audit_logs(
        db,
        owner_id=current_user.id,
        approval_request_id=approval_request_id,
        entity_type=_parse_optional_enum(entity_type, ApprovalEntityType, "entity type"),
        entity_id=entity_id,
        event_type=_parse_optional_enum(event_type, ApprovalAuditEventType, "audit event type"),
        risk_level=_parse_optional_enum(risk_level, RiskLevel, "risk level"),
        created_after=created_after,
        created_before=created_before,
        limit=limit,
        offset=offset,
    )


@router.get("/approvals/{request_id}/audit", response_model=ApprovalAuditLogListResponse)
def get_approval_request_audit_history(
    request_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> ApprovalAuditLogListResponse:
    """Retrieve append-only audit events for a single owned approval request."""
    return governance_service.get_request_audit_history(
        db,
        request_id=request_id,
        owner_id=current_user.id,
        limit=limit,
        offset=offset,
    )


# ---------------------------------------------------------------------------
# 4. Governance Notifications
# ---------------------------------------------------------------------------


@router.get("/notifications", response_model=GovernanceNotificationListResponse)
def list_governance_notifications(
    current_user: CurrentUser,
    db: DbSession,
    unread_only: bool = False,
    notification_type: str | None = None,
    severity: str | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> GovernanceNotificationListResponse:
    """List paginated owner-scoped governance notifications and unread count."""
    return governance_service.list_notifications(
        db,
        owner_id=current_user.id,
        unread_only=unread_only,
        notification_type=_parse_optional_enum(
            notification_type,
            GovernanceNotificationType,
            "notification type",
        ),
        severity=severity,
        limit=limit,
        offset=offset,
    )


@router.post("/notifications/read-all", response_model=GovernanceNotificationReadAllResponse)
def mark_all_governance_notifications_read(
    current_user: CurrentUser,
    db: DbSession,
) -> GovernanceNotificationReadAllResponse:
    """Mark all unread notifications owned by the authenticated user as read."""
    return governance_service.mark_all_notifications_read(
        db,
        owner_id=current_user.id,
    )


@router.get("/notifications/{notification_id}", response_model=GovernanceNotificationRead)
def get_governance_notification_detail(
    notification_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> GovernanceNotificationRead:
    """Retrieve one governance notification owned by the authenticated user."""
    return governance_service.get_notification(
        db,
        notification_id=notification_id,
        owner_id=current_user.id,
    )


@router.post("/notifications/{notification_id}/read", response_model=GovernanceNotificationRead)
def mark_governance_notification_read(
    notification_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> GovernanceNotificationRead:
    """Mark one owned governance notification as read."""
    return governance_service.mark_notification_read(
        db,
        notification_id=notification_id,
        owner_id=current_user.id,
    )
