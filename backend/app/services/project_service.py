"""Project persistence and ownership-enforced query services."""

import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.task import Task
from app.schemas.project import (
    ProjectCreate,
    ProjectListResponse,
    ProjectRead,
    ProjectUpdate,
)
from app.services.exceptions import (
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)

logger = logging.getLogger(__name__)


def _to_project_read(project: Project, task_count: int) -> ProjectRead:
    """Convert a Project ORM object and aggregated task count into ProjectRead."""
    return ProjectRead(
        id=project.id,
        owner_id=project.owner_id,
        name=project.name,
        description=project.description,
        is_archived=project.is_archived,
        task_count=int(task_count),
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def _get_owned_project_or_raise(
    db: Session,
    project_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> Project:
    """Fetch project and verify ownership before allowing read or mutation."""
    project = db.get(Project, project_id)
    if project is None:
        raise ResourceNotFoundError(f"Project '{project_id}' was not found.")
    if project.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this project.")
    return project


def create_project(
    db: Session,
    owner_id: uuid.UUID,
    payload: ProjectCreate,
) -> ProjectRead:
    """Create and persist a new Project owned by the authenticated user."""
    try:
        project = Project(
            owner_id=owner_id,
            name=payload.name,
            description=payload.description,
            is_archived=payload.is_archived,
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        return _to_project_read(project, 0)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to create project: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to create project due to a database error.") from exc


def list_projects(
    db: Session,
    *,
    owner_id: uuid.UUID,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ProjectListResponse:
    """List projects owned by `owner_id` with aggregated task counts and pagination."""
    base_filter = [Project.owner_id == owner_id]
    if search and search.strip():
        base_filter.append(Project.name.ilike(f"%{search.strip()}%"))

    total = db.scalar(select(func.count(Project.id)).where(*base_filter)) or 0

    stmt = (
        select(Project, func.count(Task.id).label("task_count"))
        .outerjoin(Task, Task.project_id == Project.id)
        .where(*base_filter)
        .group_by(Project.id)
        .order_by(Project.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = db.execute(stmt).all()
    items = [_to_project_read(project, task_count) for project, task_count in rows]
    return ProjectListResponse(items=items, total=int(total), limit=limit, offset=offset)


def get_project(
    db: Session,
    project_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> ProjectRead:
    """Retrieve a single project by ID after verifying ownership."""
    project = _get_owned_project_or_raise(db, project_id, owner_id)
    task_count = db.scalar(
        select(func.count(Task.id)).where(Task.project_id == project.id)
    ) or 0
    return _to_project_read(project, task_count)


def update_project(
    db: Session,
    project_id: uuid.UUID,
    payload: ProjectUpdate,
    *,
    owner_id: uuid.UUID,
) -> ProjectRead:
    """Apply partial updates to an owned project."""
    project = _get_owned_project_or_raise(db, project_id, owner_id)

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(project, field, value)

    try:
        db.commit()
        db.refresh(project)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to update project %s: %s", project_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to update project due to a database error.") from exc

    task_count = db.scalar(
        select(func.count(Task.id)).where(Task.project_id == project.id)
    ) or 0
    return _to_project_read(project, task_count)


def delete_project(
    db: Session,
    project_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete an owned project and cascade-delete its tasks."""
    project = _get_owned_project_or_raise(db, project_id, owner_id)

    try:
        db.delete(project)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete project %s: %s", project_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to delete project due to a database error.") from exc
