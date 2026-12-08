"""Authenticated Phase 9 API routes for External Tool discovery, execution & HITL approvals."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from ai_engine.tools import ExternalToolDefinition, ExternalToolValidationError
from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import ExternalToolExecutionStatus
from app.models.user import User
from app.schemas.tools import (
    ExternalToolDecisionRequest,
    ExternalToolExecuteRequest,
    ExternalToolExecutionListResponse,
    ExternalToolExecutionRead,
    ExternalToolListResponse,
    ExternalToolToggleRequest,
)
from app.services import tool_service

router = APIRouter(prefix="/tools", tags=["tools"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]


def _parse_execution_status(value: str | None) -> ExternalToolExecutionStatus | None:
    if value is None or not value.strip():
        return None
    try:
        return ExternalToolExecutionStatus(value.strip().upper())
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid tool execution status '{value}'.",
        ) from exc


@router.get("", response_model=ExternalToolListResponse)
def list_available_tools(
    current_user: CurrentUser,
    db: DbSession,
    category: str | None = None,
) -> ExternalToolListResponse:
    """List all discoverable external and safe built-in tools for the authenticated user."""
    return tool_service.list_tools(db, owner_id=current_user.id, category=category)


@router.post(
    "/execute",
    response_model=ExternalToolExecutionRead,
    status_code=status.HTTP_201_CREATED,
)
def execute_external_tool(
    payload: ExternalToolExecuteRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ExternalToolExecutionRead:
    """Validate and execute a READ tool or queue a WRITE/DESTRUCTIVE tool for human approval."""
    try:
        return tool_service.request_tool_execution(
            db,
            owner_id=current_user.id,
            payload=payload,
        )
    except ExternalToolValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get("/executions/history", response_model=ExternalToolExecutionListResponse)
def list_tool_execution_history(
    current_user: CurrentUser,
    db: DbSession,
    tool_id: str | None = None,
    category: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> ExternalToolExecutionListResponse:
    """List paginated external tool execution audit records owned by the user."""
    return tool_service.list_tool_executions(
        db,
        owner_id=current_user.id,
        tool_id=tool_id,
        category=category,
        status_filter=_parse_execution_status(status_filter),
        limit=limit,
        offset=offset,
    )


@router.get("/executions/{execution_id}", response_model=ExternalToolExecutionRead)
def get_tool_execution_detail(
    execution_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ExternalToolExecutionRead:
    """Inspect a single owned external tool execution record."""
    return tool_service.get_tool_execution_detail(
        db,
        execution_id=execution_id,
        owner_id=current_user.id,
    )


@router.post("/executions/{execution_id}/cancel", response_model=ExternalToolExecutionRead)
def cancel_tool_execution(
    execution_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ExternalToolExecutionRead:
    """Cancel an eligible PENDING, AWAITING_APPROVAL, or RUNNING tool execution."""
    return tool_service.cancel_tool_execution(
        db,
        execution_id=execution_id,
        owner_id=current_user.id,
    )


@router.post("/executions/{execution_id}/approve", response_model=ExternalToolExecutionRead)
def approve_tool_execution(
    execution_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    payload: ExternalToolDecisionRequest | None = None,
) -> ExternalToolExecutionRead:
    """Approve and execute a restricted AWAITING_APPROVAL tool action as the owning user."""
    return tool_service.approve_and_execute_tool(
        db,
        execution_id=execution_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post("/executions/{execution_id}/reject", response_model=ExternalToolExecutionRead)
def reject_tool_execution(
    execution_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    payload: ExternalToolDecisionRequest | None = None,
) -> ExternalToolExecutionRead:
    """Reject a restricted AWAITING_APPROVAL tool request cleanly."""
    return tool_service.reject_tool_execution(
        db,
        execution_id=execution_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.delete(
    "/executions/{execution_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a terminal external tool execution history record",
)
def delete_tool_execution(
    execution_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> Response:
    """Delete one owned terminal ExternalToolExecution without touching configs, workflows, or projects."""
    tool_service.delete_tool_execution(
        db,
        execution_id=execution_id,
        owner_id=current_user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/{tool_id}", response_model=ExternalToolDefinition)
def get_tool_detail(
    tool_id: str,
    current_user: CurrentUser,
    db: DbSession,
) -> ExternalToolDefinition:
    """Retrieve schemas and configuration status for one registered tool."""
    return tool_service.get_tool_detail(
        db,
        owner_id=current_user.id,
        tool_id=tool_id,
    )


@router.patch("/{tool_id}/status", response_model=ExternalToolDefinition)
def toggle_tool_status(
    tool_id: str,
    payload: ExternalToolToggleRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ExternalToolDefinition:
    """Enable or disable a permitted tool for the authenticated user."""
    return tool_service.set_tool_enabled(
        db,
        owner_id=current_user.id,
        tool_id=tool_id,
        enabled=payload.enabled,
    )
