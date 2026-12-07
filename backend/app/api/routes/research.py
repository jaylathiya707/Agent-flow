"""Authenticated Phase 6A Research Agent API routes."""

import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.research import (
    ResearchGenerateRequest,
    ResearchHistoryResponse,
    ResearchReportRead,
)
from app.services import research_service

router = APIRouter(prefix="/research", tags=["research"])


@router.post(
    "/generate",
    response_model=ResearchReportRead,
    status_code=status.HTTP_201_CREATED,
    summary="Analyze a project goal and persist a structured research report",
)
def generate_research(
    payload: ResearchGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResearchReportRead:
    """Run ResearchAgent (LLM or deterministic fallback) and persist the report."""
    return research_service.generate_and_save_research(
        db,
        owner_id=current_user.id,
        payload=payload,
    )


@router.get(
    "/history",
    response_model=ResearchHistoryResponse,
    summary="List authenticated user's saved research reports",
)
def get_research_history(
    limit: int = Query(default=20, ge=1, le=50),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResearchHistoryResponse:
    """Return paginated research reports owned by the authenticated user."""
    return research_service.list_research_history(
        db,
        owner_id=current_user.id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{research_id}",
    response_model=ResearchReportRead,
    summary="Get a saved research report by ID",
)
def get_research(
    research_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ResearchReportRead:
    """Retrieve one research report if owned by the authenticated user."""
    return research_service.get_research_report(
        db,
        research_id,
        owner_id=current_user.id,
    )


@router.delete(
    "/{research_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a saved research report",
)
def delete_research(
    research_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete one research report owned by the authenticated user."""
    research_service.delete_research_report(
        db,
        research_id,
        owner_id=current_user.id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
