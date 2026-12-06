"""Task persistence, ownership verification, filtering, sorting, and pagination services."""

from datetime import datetime, timezone
import logging
from typing import Literal
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.enums import TaskPriority, TaskStatus
from app.models.project import Project
from app.models.task import Task
from app.schemas.task import (
    ProjectTaskCreate,
    TaskListResponse,
    TaskRead,
    TaskUpdate,
)
from app.services.exceptions import (
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)
from app.services.project_service import _get_owned_project_or_raise

logger = logging.getLogger(__name__)


def _as_utc(dt: datetime | None) -> datetime | None:
    """Normalize a naive or aware datetime to UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _compute_is_overdue(task: Task, now_utc: datetime) -> bool:
    """Return True if task has a due date in the past and is not completed."""
    due_utc = _as_utc(task.due_date)
    if due_utc is None or task.status == TaskStatus.COMPLETED:
        return False
    return due_utc < now_utc


def _to_task_read(
    task: Task,
    *,
    project_name: str | None = None,
    now_utc: datetime | None = None,
) -> TaskRead:
    """Serialize a Task ORM model into TaskRead."""
    ref_time = now_utc or datetime.now(timezone.utc)
    return TaskRead(
        id=task.id,
        project_id=task.project_id,
        project_name=project_name,
        created_by_id=task.created_by_id,
        title=task.title,
        description=task.description,
        status=task.status,
        priority=task.priority,
        due_date=_as_utc(task.due_date),
        requires_human_approval=task.requires_human_approval,
        is_overdue=_compute_is_overdue(task, ref_time),
        created_at=_as_utc(task.created_at) or ref_time,
        updated_at=_as_utc(task.updated_at) or ref_time,
    )


def _get_owned_task_or_raise(
    db: Session,
    task_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> tuple[Task, Project]:
    """Fetch a task with its parent project and verify project ownership."""
    row = db.execute(
        select(Task, Project)
        .join(Project, Task.project_id == Project.id)
        .where(Task.id == task_id)
    ).first()
    if row is None:
        raise ResourceNotFoundError(f"Task '{task_id}' was not found.")
    task, project = row
    if project.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this task.")
    return task, project


def create_task(
    db: Session,
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: ProjectTaskCreate,
) -> TaskRead:
    """Create a task within an owned project."""
    project = _get_owned_project_or_raise(db, project_id, user_id)

    task = Task(
        project_id=project.id,
        created_by_id=user_id,
        title=payload.title,
        description=payload.description,
        status=payload.status,
        priority=payload.priority,
        due_date=payload.due_date,
        requires_human_approval=payload.requires_human_approval,
    )

    try:
        db.add(task)
        db.commit()
        db.refresh(task)
        return _to_task_read(task, project_name=project.name)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to create task in project %s: %s", project_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to create task due to a database error.") from exc


def list_tasks(
    db: Session,
    *,
    owner_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    status: TaskStatus | None = None,
    priority: TaskPriority | None = None,
    search: str | None = None,
    sort_by: Literal["created_at", "due_date"] = "created_at",
    sort_order: Literal["asc", "desc"] = "desc",
    limit: int = 20,
    offset: int = 0,
) -> TaskListResponse:
    """List tasks belonging to projects owned by `owner_id`."""
    if project_id is not None:
        _get_owned_project_or_raise(db, project_id, owner_id)

    filters = [Project.owner_id == owner_id]
    if project_id is not None:
        filters.append(Task.project_id == project_id)
    if status is not None:
        filters.append(Task.status == status)
    if priority is not None:
        filters.append(Task.priority == priority)
    if search and search.strip():
        filters.append(Task.title.ilike(f"%{search.strip()}%"))

    total = (
        db.scalar(
            select(func.count(Task.id))
            .select_from(Task)
            .join(Project, Task.project_id == Project.id)
            .where(*filters)
        )
        or 0
    )

    if sort_by == "due_date":
        primary_order = (
            Task.due_date.asc().nulls_last()
            if sort_order == "asc"
            else Task.due_date.desc().nulls_last()
        )
        order_clauses = (primary_order, Task.created_at.desc())
    else:
        primary_order = (
            Task.created_at.asc() if sort_order == "asc" else Task.created_at.desc()
        )
        order_clauses = (primary_order,)

    stmt = (
        select(Task, Project.name.label("project_name"))
        .join(Project, Task.project_id == Project.id)
        .where(*filters)
        .order_by(*order_clauses)
        .limit(limit)
        .offset(offset)
    )
    rows = db.execute(stmt).all()
    now_utc = datetime.now(timezone.utc)
    items = [
        _to_task_read(task, project_name=project_name, now_utc=now_utc)
        for task, project_name in rows
    ]
    return TaskListResponse(items=items, total=int(total), limit=limit, offset=offset)


def get_task(
    db: Session,
    task_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> TaskRead:
    """Retrieve a single task by ID after verifying project ownership."""
    task, project = _get_owned_task_or_raise(db, task_id, owner_id)
    return _to_task_read(task, project_name=project.name)


def update_task(
    db: Session,
    task_id: uuid.UUID,
    payload: TaskUpdate,
    *,
    owner_id: uuid.UUID,
) -> TaskRead:
    """Apply partial updates to an owned task."""
    task, project = _get_owned_task_or_raise(db, task_id, owner_id)

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(task, field, value)

    try:
        db.commit()
        db.refresh(task)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to update task %s: %s", task_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to update task due to a database error.") from exc

    return _to_task_read(task, project_name=project.name)


def delete_task(
    db: Session,
    task_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete an owned task."""
    task, _ = _get_owned_task_or_raise(db, task_id, owner_id)

    try:
        db.delete(task)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete task %s: %s", task_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to delete task due to a database error.") from exc
