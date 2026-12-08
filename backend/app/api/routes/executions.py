"""Authenticated Phase 6B Execution Agent API routes."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import ExecutionStatus
from app.models.user import User
from app.schemas.execution import (
    ExecutionEventsResponse,
    ExecutionHistoryClearResponse,
    ExecutionListResponse,
    ExecutionRetryRequest,
    ExecutionSessionRead,
    ExecutionStartRequest,
)
from app.services import execution_service

router = APIRouter(prefix="/executions", tags=["executions"])


def _parse_execution_status(value: str | None) -> ExecutionStatus | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().upper()
    try:
        return ExecutionStatus(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid execution status filter '{value}'.",
        ) from exc


@router.post(
    "/start",
    response_model=ExecutionSessionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Start execution for an approved plan or authorized project/task",
)
def start_execution(
    payload: ExecutionStartRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionSessionRead:
    """Validate ownership/approval and run deterministic ExecutionAgent safely."""
    return execution_service.start_execution(
        db,
        owner_id=current_user.id,
        payload=payload,
    )


@router.get(
    "",
    response_model=ExecutionListResponse,
    summary="List authenticated user's execution sessions",
)
def list_executions(
    status_filter: str | None = Query(default=None, alias="status"),
    project_id: uuid.UUID | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionListResponse:
    """Return paginated ExecutionSessions owned by the authenticated user."""
    return execution_service.list_executions(
        db,
        owner_id=current_user.id,
        status_filter=_parse_execution_status(status_filter),
        project_id=project_id,
        limit=limit,
        offset=offset,
    )


@router.delete(
    "",
    response_model=ExecutionHistoryClearResponse,
    summary="Clear eligible terminal execution history for the current user",
)
def clear_execution_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionHistoryClearResponse:
    """Delete all terminal (SUCCEEDED, FAILED, CANCELLED) executions owned by the user."""
    return execution_service.clear_execution_history(
        db,
        owner_id=current_user.id,
    )


@router.get(
    "/{execution_id}",
    response_model=ExecutionSessionRead,
    summary="Get an execution session by ID",
)
def get_execution(
    execution_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionSessionRead:
    """Retrieve full ExecutionSession details if owned by the authenticated user."""
    return execution_service.get_execution_session(
        db,
        execution_id,
        owner_id=current_user.id,
    )


@router.get(
    "/{execution_id}/events",
    response_model=ExecutionEventsResponse,
    summary="Get ordered execution logs and events for an execution session",
)
def get_execution_events(
    execution_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionEventsResponse:
    """Return chronological events for an owned ExecutionSession."""
    return execution_service.get_execution_events(
        db,
        execution_id,
        owner_id=current_user.id,
    )


@router.post(
    "/{execution_id}/cancel",
    response_model=ExecutionSessionRead,
    summary="Cancel a queued, running, or approval-gated execution",
)
def cancel_execution(
    execution_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionSessionRead:
    """Safely cancel an active or awaiting-approval ExecutionSession."""
    return execution_service.cancel_execution(
        db,
        execution_id,
        owner_id=current_user.id,
    )


@router.post(
    "/{execution_id}/retry",
    response_model=ExecutionSessionRead,
    summary="Retry a failed execution or approve & resume an awaiting-approval execution",
)
def retry_execution(
    execution_id: uuid.UUID,
    payload: ExecutionRetryRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionSessionRead:
    """Retry a failed execution respecting retry_count < max_retries, or approve & resume."""
    return execution_service.retry_execution(
        db,
        execution_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post(
    "/{execution_id}/approve",
    response_model=ExecutionSessionRead,
    summary="Approve and resume an execution session awaiting human approval",
)
def approve_execution(
    execution_id: uuid.UUID,
    payload: ExecutionRetryRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ExecutionSessionRead:
    """Explicit authenticated owner approval for AWAITING_APPROVAL execution sessions."""
    return execution_service.approve_execution(
        db,
        execution_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.delete(
    "/{execution_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a terminal execution session and its execution records",
)
def delete_execution(
    execution_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete one owned terminal ExecutionSession without touching projects/tasks/plans."""
    execution_service.delete_execution_session(
        db,
        execution_id,
        owner_id=current_user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
