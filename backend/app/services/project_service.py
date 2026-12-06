"""Project persistence and query services."""

import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.project import Project
from app.models.task import Task
from app.models.user import User
from app.schemas.project import (
    ProjectCreate,
    ProjectListResponse,
    ProjectRead,
    ProjectUpdate,
)
from app.services.exceptions import ResourceNotFoundError, ServiceDatabaseError

logger = logging.getLogger(__name__)

DEFAULT_WORKSPACE_EMAIL = "workspace@agentflow.local"
DEFAULT_WORKSPACE_NAME = "AgentFlow Workspace"


def _resolve_owner_id(db: Session, owner_id: uuid.UUID | None) -> uuid.UUID:
    """Validate explicit owner_id or lazily ensure the default workspace user exists."""
    if owner_id is not None:
        user = db.get(User, owner_id)
        if user is None:
            raise ResourceNotFoundError(f"User '{owner_id}' was not found.")
        return user.id

    workspace_user = db.scalar(
        select(User).where(User.email == DEFAULT_WORKSPACE_EMAIL)
    )
    if workspace_user is None:
        workspace_user = User(
            email=DEFAULT_WORKSPACE_EMAIL,
            full_name=DEFAULT_WORKSPACE_NAME,
            is_active=True,
        )
        db.add(workspace_user)
        db.flush()
    return workspace_user.id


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


def create_project(db: Session, payload: ProjectCreate) -> ProjectRead:
    """Create and persist a new Project."""
    try:
        resolved_owner_id = _resolve_owner_id(db, payload.owner_id)
        project = Project(
            owner_id=resolved_owner_id,
            name=payload.name,
            description=payload.description,
            is_archived=payload.is_archived,
        )
        db.add(project)
        db.commit()
        db.refresh(project)
        return _to_project_read(project, 0)
    except ResourceNotFoundError:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to create project: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to create project due to a database error.") from exc


def list_projects(
    db: Session,
    *,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> ProjectListResponse:
    """List projects with aggregated task counts and pagination."""
    base_filter = []
    if search and search.strip():
        base_filter.append(Project.name.ilike(f"%{search.strip()}%"))

    total = db.scalar(
        select(func.count(Project.id)).where(*base_filter)
    ) or 0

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


def get_project(db: Session, project_id: uuid.UUID) -> ProjectRead:
    """Retrieve a single project by ID with its task count."""
    stmt = (
        select(Project, func.count(Task.id).label("task_count"))
        .outerjoin(Task, Task.project_id == Project.id)
        .where(Project.id == project_id)
        .group_by(Project.id)
    )
    row = db.execute(stmt).first()
    if row is None:
        raise ResourceNotFoundError(f"Project '{project_id}' was not found.")
    project, task_count = row
    return _to_project_read(project, task_count)


def update_project(
    db: Session,
    project_id: uuid.UUID,
    payload: ProjectUpdate,
) -> ProjectRead:
    """Apply partial updates to an existing project."""
    project = db.get(Project, project_id)
    if project is None:
        raise ResourceNotFoundError(f"Project '{project_id}' was not found.")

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


def delete_project(db: Session, project_id: uuid.UUID) -> None:
    """Delete a project and cascade-delete its tasks."""
    project = db.get(Project, project_id)
    if project is None:
        raise ResourceNotFoundError(f"Project '{project_id}' was not found.")

    try:
        db.delete(project)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete project %s: %s", project_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to delete project due to a database error.") from exc
