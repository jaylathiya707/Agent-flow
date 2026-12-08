"""Pydantic request and response schemas for Phase 9 External Tool Integration APIs."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ai_engine.tools.schemas import (
    ExternalToolDefinition,
    ToolCategoryLiteral,
    ToolPermissionLevel,
)
from app.models.enums import ExternalToolExecutionStatus


class ExternalToolListResponse(BaseModel):
    """List of discoverable tools with schemas, permissions, and configuration states."""

    items: list[ExternalToolDefinition]
    total: int


class ExternalToolToggleRequest(BaseModel):
    """Enable or disable a registered tool for the authenticated user."""

    enabled: bool


class ExternalToolExecuteRequest(BaseModel):
    """Validated request to execute a registered external or data tool."""

    tool_id: str = Field(..., min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)
    granted_permissions: list[ToolPermissionLevel] = Field(default_factory=lambda: ["READ"])
    project_id: uuid.UUID | None = None
    workflow_run_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    requested_by_agent: str = Field(default="user", min_length=1, max_length=64)

    @field_validator("tool_id")
    @classmethod
    def strip_tool_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("tool_id cannot be blank.")
        return cleaned


class ExternalToolDecisionRequest(BaseModel):
    """Human approval or rejection payload for a restricted tool request."""

    reason: str | None = Field(default=None, max_length=500)


class ExternalToolExecutionRead(BaseModel):
    """Serialized audit & approval record for an external tool invocation."""

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None = None
    workflow_run_id: uuid.UUID | None = None
    tool_id: str
    tool_name: str
    category: ToolCategoryLiteral | str
    permission_level: ToolPermissionLevel | str
    requires_approval: bool
    status: ExternalToolExecutionStatus
    idempotency_key: str | None = None
    requested_by_agent: str
    granted_permissions: list[str] = Field(default_factory=list)
    arguments: dict[str, Any] = Field(default_factory=dict)
    output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    error_code: str | None = None
    is_live_data: bool = False
    attempts_made: int = 0
    max_attempts: int = 1
    duration_ms: float = 0.0
    approved_by_user_id: uuid.UUID | None = None
    approval_decision: str | None = None
    approval_reason: str | None = None
    approved_at: datetime | None = None
    cancel_requested: bool = False
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ExternalToolExecutionListResponse(BaseModel):
    """Paginated list of external tool execution audit records."""

    items: list[ExternalToolExecutionRead]
    total: int
    limit: int
    offset: int


__all__ = [
    "ExternalToolDecisionRequest",
    "ExternalToolExecuteRequest",
    "ExternalToolExecutionListResponse",
    "ExternalToolExecutionRead",
    "ExternalToolListResponse",
    "ExternalToolToggleRequest",
]
