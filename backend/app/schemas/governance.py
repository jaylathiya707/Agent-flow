"""Pydantic request and response schemas for Phase 10 Human-in-the-Loop Governance APIs."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import (
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    GovernanceNotificationType,
    RiskLevel,
)
from app.schemas.planner import PlanApproveTaskOverride

_ALLOWED_POLICY_SCOPE_TYPES: frozenset[str] = frozenset({"GLOBAL", "TOOL", "ENTITY_TYPE"})


class ApprovalApproveRequest(BaseModel):
    """Validated input for POST /api/governance/approvals/{request_id}/approve."""

    model_config = ConfigDict(extra="forbid")

    comment: str | None = Field(default=None, max_length=2000)
    project_name: str | None = Field(default=None, min_length=1, max_length=150)
    project_description: str | None = Field(default=None, max_length=2000)
    tasks: list[PlanApproveTaskOverride] | None = None
    resume_immediately: bool = False


class ApprovalRejectRequest(BaseModel):
    """Validated input for POST /api/governance/approvals/{request_id}/reject."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=2000)


class ApprovalRequestRead(BaseModel):
    """Secret-free serialized approval request for list and detail endpoints."""

    id: uuid.UUID
    owner_id: uuid.UUID
    entity_type: ApprovalEntityType
    entity_id: uuid.UUID
    workflow_run_id: uuid.UUID | None = None
    status: ApprovalStatus
    risk_level: RiskLevel
    risk_score: int
    risk_factors: list[str] = Field(default_factory=list)
    policy_id: uuid.UUID | None = None
    policy_snapshot: dict[str, Any] = Field(default_factory=dict)
    requested_by_agent: str
    action_spec_hash: str | None = None
    redacted_payload: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime | None = None
    decided_by_user_id: uuid.UUID | None = None
    decision_comment: str | None = None
    decided_at: datetime | None = None
    consumed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ApprovalRequestListResponse(BaseModel):
    """Paginated list of owned approval requests."""

    items: list[ApprovalRequestRead]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ApprovalDecisionResponse(BaseModel):
    """Unified response returned after approving or rejecting an approval request."""

    request: ApprovalRequestRead
    entity_type: ApprovalEntityType
    entity_id: uuid.UUID
    outcome_status: str
    detail: str


class ApprovalPolicyCreateRequest(BaseModel):
    """Validated request to create a user-scoped approval policy."""

    model_config = ConfigDict(extra="forbid")

    scope_type: str = Field(default="GLOBAL", min_length=1, max_length=32)
    scope_key: str = Field(default="DEFAULT", min_length=1, max_length=120)
    auto_approve_max_risk: RiskLevel = RiskLevel.LOW
    require_comment_on_reject: bool = True
    require_comment_on_critical_approve: bool = True
    default_ttl_seconds: int = Field(default=3600, ge=60, le=604800)
    enabled: bool = True

    @field_validator("scope_type")
    @classmethod
    def normalize_scope_type(cls, value: str) -> str:
        normalized = value.strip().upper()
        if normalized not in _ALLOWED_POLICY_SCOPE_TYPES:
            raise ValueError(
                "scope_type must be one of GLOBAL, TOOL, or ENTITY_TYPE."
            )
        return normalized

    @field_validator("scope_key")
    @classmethod
    def normalize_scope_key(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("scope_key cannot be blank.")
        return cleaned


class ApprovalPolicyUpdateRequest(BaseModel):
    """Validated request to update an existing user-owned approval policy."""

    model_config = ConfigDict(extra="forbid")

    auto_approve_max_risk: RiskLevel | None = None
    require_comment_on_reject: bool | None = None
    require_comment_on_critical_approve: bool | None = None
    default_ttl_seconds: int | None = Field(default=None, ge=60, le=604800)
    enabled: bool | None = None


class ApprovalPolicyRead(BaseModel):
    """Serialized approval policy item (distinguishes read-only system default policies)."""

    id: uuid.UUID
    owner_id: uuid.UUID | None = None
    is_system: bool
    scope_type: str
    scope_key: str
    auto_approve_max_risk: RiskLevel
    require_comment_on_reject: bool
    require_comment_on_critical_approve: bool
    default_ttl_seconds: int
    enabled: bool
    policy_version: int
    created_at: datetime
    updated_at: datetime


class ApprovalPolicyListResponse(BaseModel):
    """Paginated list of policies visible to the authenticated user."""

    items: list[ApprovalPolicyRead]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ApprovalAuditLogRead(BaseModel):
    """Immutable append-only audit trail entry with secret/ciphertext redaction."""

    id: uuid.UUID
    owner_id: uuid.UUID
    approval_request_id: uuid.UUID | None = None
    entity_type: ApprovalEntityType
    entity_id: uuid.UUID
    event_type: ApprovalAuditEventType
    risk_level: RiskLevel
    action_spec_hash: str | None = None
    requested_by_agent: str
    decided_by_user_id: uuid.UUID | None = None
    decision_comment: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ApprovalAuditLogListResponse(BaseModel):
    """Paginated read-only audit trail response."""

    items: list[ApprovalAuditLogRead]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class GovernanceNotificationRead(BaseModel):
    """Secret-free governance notification feed item."""

    id: uuid.UUID
    owner_id: uuid.UUID
    approval_request_id: uuid.UUID | None = None
    notification_type: GovernanceNotificationType
    severity: str
    title: str
    message: str
    is_read: bool
    read_at: datetime | None = None
    created_at: datetime


class GovernanceNotificationListResponse(BaseModel):
    """Paginated notification list with unread summary count."""

    items: list[GovernanceNotificationRead]
    total: int = Field(ge=0)
    unread_count: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class GovernanceNotificationReadAllResponse(BaseModel):
    """Summary returned after marking all owned governance notifications read."""

    marked_count: int = Field(ge=0)
    detail: str


__all__ = [
    "ApprovalApproveRequest",
    "ApprovalAuditLogListResponse",
    "ApprovalAuditLogRead",
    "ApprovalDecisionResponse",
    "ApprovalPolicyCreateRequest",
    "ApprovalPolicyListResponse",
    "ApprovalPolicyRead",
    "ApprovalPolicyUpdateRequest",
    "ApprovalRejectRequest",
    "ApprovalRequestListResponse",
    "ApprovalRequestRead",
    "GovernanceNotificationListResponse",
    "GovernanceNotificationRead",
    "GovernanceNotificationReadAllResponse",
]
