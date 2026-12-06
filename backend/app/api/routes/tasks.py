"""Ownership-enforced Task CRUD, filtering, searching, sorting, and pagination routes."""

from typing import Literal
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.enums import (
    TaskPriority,
    TaskStatus,
    normalize_task_priority,
    normalize_task_status,
)
from app.models.user import User
from app.schemas.task import (
    ProjectTaskCreate,
    TaskListResponse,
    TaskRead,
    TaskUpdate,
)
from app.services import task_service

router = APIRouter(tags=["tasks"])


def _parse_status_filter(value: str | None) -> TaskStatus | None:
    """Parse and validate optional task status query parameter."""
    if value is None or not value.strip():
        return None
    try:
        return normalize_task_status(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _parse_priority_filter(value: str | None) -> TaskPriority | None:
    """Parse and validate optional task priority query parameter."""
    if value is None or not value.strip():
        return None
    try:
        return normalize_task_priority(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create a task in an owned project",
)
def create_project_task(
    project_id: uuid.UUID,
    payload: ProjectTaskCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskRead:
    """Create a new task inside a project owned by the authenticated user."""
    return task_service.create_task(db, project_id, current_user.id, payload)


@router.get(
    "/projects/{project_id}/tasks",
    response_model=TaskListResponse,
    summary="List tasks for an owned project",
)
def list_project_tasks(
    project_id: uuid.UUID,
    status_filter: str | None = Query(default=None, alias="status"),
    priority_filter: str | None = Query(default=None, alias="priority"),
    search: str | None = Query(default=None, max_length=200),
    sort_by: Literal["created_at", "due_date"] = Query(default="created_at"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskListResponse:
    """List tasks for a project owned by the authenticated user."""
    return task_service.list_tasks(
        db,
        owner_id=current_user.id,
        project_id=project_id,
        status=_parse_status_filter(status_filter),
        priority=_parse_priority_filter(priority_filter),
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/tasks",
    response_model=TaskListResponse,
    summary="List tasks across authenticated user's projects",
)
def list_all_tasks(
    project_id: uuid.UUID | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    priority_filter: str | None = Query(default=None, alias="priority"),
    search: str | None = Query(default=None, max_length=200),
    sort_by: Literal["created_at", "due_date"] = Query(default="created_at"),
    sort_order: Literal["asc", "desc"] = Query(default="desc"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskListResponse:
    """List tasks belonging to the authenticated user."""
    return task_service.list_tasks(
        db,
        owner_id=current_user.id,
        project_id=project_id,
        status=_parse_status_filter(status_filter),
        priority=_parse_priority_filter(priority_filter),
        search=search,
        sort_by=sort_by,
        sort_order=sort_order,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/tasks/{task_id}",
    response_model=TaskRead,
    summary="Get task details",
)
def get_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskRead:
    """Return details for a task owned by the authenticated user."""
    return task_service.get_task(db, task_id, owner_id=current_user.id)


@router.patch(
    "/tasks/{task_id}",
    response_model=TaskRead,
    summary="Update a task",
)
def update_task(
    task_id: uuid.UUID,
    payload: TaskUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TaskRead:
    """Partially update a task owned by the authenticated user."""
    return task_service.update_task(db, task_id, payload, owner_id=current_user.id)


@router.delete(
    "/tasks/{task_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a task",
)
def delete_task(
    task_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Delete a task owned by the authenticated user."""
    task_service.delete_task(db, task_id, owner_id=current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
