"""Ownership-enforced Project CRUD API routes."""

import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.project import (
    ProjectCreate,
    ProjectListResponse,
    ProjectRead,
    ProjectUpdate,
)
from app.services import project_service

router = APIRouter(prefix="/projects", tags=["projects"])


@router.post(
    "",
    response_model=ProjectRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new project",
)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectRead:
    """Create a project owned by the authenticated user."""
    return project_service.create_project(db, current_user.id, payload)


@router.get(
    "",
    response_model=ProjectListResponse,
    summary="List authenticated user's projects",
)
def list_projects(
    search: str | None = Query(default=None, max_length=150),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectListResponse:
    """Return paginated projects owned by the authenticated user."""
    return project_service.list_projects(
        db,
        owner_id=current_user.id,
        search=search,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{project_id}",
    response_model=ProjectRead,
    summary="Get project details",
)
def get_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectRead:
    """Return details for a project owned by the authenticated user."""
    return project_service.get_project(db, project_id, owner_id=current_user.id)


@router.patch(
    "/{project_id}",
    response_model=ProjectRead,
    summary="Update a project",
)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectRead:
    """Partially update a project owned by the authenticated user."""
    return project_service.update_project(
        db,
        project_id,
        payload,
        owner_id=current_user.id,
    )


@router.delete(
    "/{project_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a project",
)
def delete_project(
    project_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete an owned project and its associated tasks."""
    project_service.delete_project(db, project_id, owner_id=current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
