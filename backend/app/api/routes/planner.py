"""Authenticated Intelligent Planner API routes."""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import PlanStatus
from app.models.user import User
from app.schemas.planner import (
    PlanApproveRequest,
    PlanApproveResponse,
    PlanRejectRequest,
    PlanValidationReport,
    PlannerGenerateRequest,
    PlannerValidateRequest,
    PlanningHistoryClearResponse,
    PlanningHistoryResponse,
    PlanningSessionRead,
)
from app.services import planner_service

router = APIRouter(prefix="/planner", tags=["planner"])


def _parse_plan_status(value: str | None) -> PlanStatus | None:
    if value is None or not value.strip():
        return None
    normalized = value.strip().upper()
    try:
        return PlanStatus(normalized)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Invalid plan status '{value}'. Allowed: DRAFT, APPROVED, REJECTED.",
        ) from exc


@router.post(
    "/generate",
    response_model=PlanningSessionRead,
    status_code=status.HTTP_201_CREATED,
    summary="Generate and save a structured execution plan",
)
def generate_plan(
    payload: PlannerGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlanningSessionRead:
    """Analyze a user goal and persist a structured DRAFT execution plan."""
    return planner_service.generate_and_save_plan(
        db,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post(
    "/validate",
    response_model=PlanValidationReport,
    summary="Validate a proposed or edited execution plan",
)
def validate_plan(
    payload: PlannerValidateRequest,
    _current_user: User = Depends(get_current_user),
) -> PlanValidationReport:
    """Run structural, priority, effort, and DAG validation on a proposed plan."""
    return planner_service.validate_proposed_plan(payload)


@router.get(
    "/history",
    response_model=PlanningHistoryResponse,
    summary="List authenticated user's saved planning sessions",
)
def get_planning_history(
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlanningHistoryResponse:
    """Return paginated planning sessions owned by the authenticated user."""
    return planner_service.list_planning_history(
        db,
        owner_id=current_user.id,
        status_filter=_parse_plan_status(status_filter),
        limit=limit,
        offset=offset,
    )


@router.delete(
    "/history",
    response_model=PlanningHistoryClearResponse,
    summary="Clear all saved planning sessions for the current user",
)
def clear_planning_history(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlanningHistoryClearResponse:
    """Delete all planning sessions owned by the authenticated user."""
    deleted_count = planner_service.clear_planning_history(db, owner_id=current_user.id)
    return PlanningHistoryClearResponse(
        deleted_count=deleted_count,
        detail=(
            "Planner history cleared."
            if deleted_count > 0
            else "Planner history is already empty."
        ),
    )


@router.get(
    "/{plan_id}",
    response_model=PlanningSessionRead,
    summary="Get a saved planning session by ID",
)
def get_plan(
    plan_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlanningSessionRead:
    """Retrieve one planning session if owned by the authenticated user."""
    return planner_service.get_planning_session(db, plan_id, owner_id=current_user.id)


@router.delete(
    "/{plan_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a saved planning session",
)
def delete_plan(
    plan_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete one planning session owned by the authenticated user."""
    planner_service.delete_planning_session(db, plan_id, owner_id=current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{plan_id}/approve",
    response_model=PlanApproveResponse,
    summary="Approve a plan and create its Project and Task records",
)
def approve_plan(
    plan_id: uuid.UUID,
    payload: PlanApproveRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlanApproveResponse:
    """Atomically approve a plan and materialize Project + Tasks."""
    return planner_service.approve_planning_session(
        db,
        plan_id,
        owner_id=current_user.id,
        payload=payload,
    )


@router.post(
    "/{plan_id}/reject",
    response_model=PlanningSessionRead,
    summary="Reject a proposed planning session",
)
def reject_plan(
    plan_id: uuid.UUID,
    payload: PlanRejectRequest | None = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PlanningSessionRead:
    """Mark a DRAFT planning session as REJECTED."""
    return planner_service.reject_planning_session(
        db,
        plan_id,
        owner_id=current_user.id,
        payload=payload,
    )
