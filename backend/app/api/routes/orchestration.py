"""Authenticated Phase 7 LangGraph Multi-Agent Orchestration API routes."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import WorkflowStatus
from app.models.user import User
from app.schemas.orchestration import (
    WorkflowApproveRequest,
    WorkflowHistoryClearResponse,
    WorkflowListResponse,
    WorkflowRejectRequest,
    WorkflowResumeRequest,
    WorkflowRunRead,
    WorkflowStartRequest,
)
from app.services import orchestration_service

router = APIRouter(prefix="/orchestration", tags=["orchestration"])


def _parse_workflow_status(value: str | None) -> WorkflowStatus | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().upper()
    try:
        return WorkflowStatus(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid workflow status filter '{value}'.",
        ) from exc


@router.post(
    "/start",
    response_model=WorkflowRunRead,
    status_code=status.HTTP_201_CREATED,
    summary="Start a LangGraph Research -> Planner -> Approval -> Execution workflow",
)
def start_workflow(
    payload: WorkflowStartRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    """Start an owner-scoped LangGraph workflow up to HITL approval or failure."""
    return orchestration_service.start_workflow(
        db,
        owner_id=current_user.id,
        payload=payload,
    )


@router.get(
    "",
    response_model=WorkflowListResponse,
    summary="List authenticated user's orchestration workflows",
)
def list_workflows(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowListResponse:
    """Return paginated WorkflowRun summaries owned by the current user."""
    return orchestration_service.list_workflows(
        db,
        owner_id=current_user.id,
        status_filter=_parse_workflow_status(status_filter),
        limit=limit,
        offset=offset,
    )


@router.delete(
    "",
    response_model=WorkflowHistoryClearResponse,
    summary="Clear eligible terminal workflow history for the current user",
)
def clear_workflow_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowHistoryClearResponse:
    """Delete all terminal workflows (COMPLETED, FAILED, REJECTED, CANCELLED) owned by the user."""
    return orchestration_service.clear_workflow_history(
        db,
        owner_id=current_user.id,
    )


@router.get(
    "/{workflow_id}",
    response_model=WorkflowRunRead,
    summary="Get orchestration workflow details by ID",
)
def get_workflow(
    workflow_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    """Retrieve one owned WorkflowRun with summaries, stage timeline, and final result."""
    return orchestration_service.get_workflow(
        db,
        workflow_id,
        owner_id=current_user.id,
    )


@router.post(
    "/{workflow_id}/approve",
    response_model=WorkflowRunRead,
    summary="Approve and revalidate the draft plan of an awaiting workflow",
)
def approve_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowApproveRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    """Approve the workflow's draft plan (creating Project + Tasks), ready for resume."""
    return orchestration_service.approve_workflow(
        db,
        workflow_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post(
    "/{workflow_id}/reject",
    response_model=WorkflowRunRead,
    summary="Reject an awaiting-approval workflow and prevent execution",
)
def reject_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowRejectRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    """Reject the paused workflow cleanly without executing any tasks."""
    return orchestration_service.reject_workflow(
        db,
        workflow_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post(
    "/{workflow_id}/resume",
    response_model=WorkflowRunRead,
    summary="Resume an approved workflow through Execution & Verification or retry failed execution",
)
def resume_workflow(
    workflow_id: uuid.UUID,
    payload: WorkflowResumeRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    """Resume checkpointed LangGraph workflow after approval or within retry limits."""
    return orchestration_service.resume_workflow(
        db,
        workflow_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post(
    "/{workflow_id}/cancel",
    response_model=WorkflowRunRead,
    summary="Safely cancel a running, queued, awaiting-approval, or pre-run workflow",
)
def cancel_workflow(
    workflow_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    """Cancel an owned active workflow cleanly."""
    return orchestration_service.cancel_workflow(
        db,
        workflow_id,
        owner_id=current_user.id,
    )


@router.delete(
    "/{workflow_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete one terminal workflow and its LangGraph checkpoints",
)
def delete_workflow(
    workflow_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete one owned terminal WorkflowRun without touching projects, tasks, plans, research, or executions."""
    orchestration_service.delete_workflow(
        db,
        workflow_id,
        owner_id=current_user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
