"""Pydantic schemas for the Task entity."""

from datetime import datetime, timezone
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import (
    TaskPriority,
    TaskStatus,
    normalize_task_priority,
    normalize_task_status,
)


def _normalize_due_date(value: datetime | None) -> datetime | None:
    """Normalize incoming due_date datetimes to UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class TaskBase(BaseModel):
    """Shared fields for Task payloads."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus = TaskStatus.TODO
    priority: TaskPriority = TaskPriority.MEDIUM
    due_date: datetime | None = None
    requires_human_approval: bool = False

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        """Strip whitespace and ensure task title is not blank."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Task title cannot be blank.")
        return stripped

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: TaskStatus | str) -> TaskStatus:
        """Accept case-insensitive TaskStatus values."""
        return normalize_task_status(value)

    @field_validator("priority", mode="before")
    @classmethod
    def validate_priority(cls, value: TaskPriority | str) -> TaskPriority:
        """Accept case-insensitive TaskPriority values."""
        return normalize_task_priority(value)

    @field_validator("due_date")
    @classmethod
    def validate_due_date(cls, value: datetime | None) -> datetime | None:
        """Ensure due_date is stored in UTC."""
        return _normalize_due_date(value)


class ProjectTaskCreate(TaskBase):
    """Payload for creating a Task under `/api/projects/{project_id}/tasks`."""

    created_by_id: uuid.UUID | None = None


class TaskCreate(TaskBase):
    """Payload for creating a Task record with explicit project_id."""

    project_id: uuid.UUID
    created_by_id: uuid.UUID | None = None


class TaskUpdate(BaseModel):
    """Payload for partially updating a Task record."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    due_date: datetime | None = None
    requires_human_approval: bool | None = None

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        """Strip whitespace and reject blank titles when provided."""
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Task title cannot be blank.")
        return stripped

    @field_validator("status", mode="before")
    @classmethod
    def validate_status(cls, value: TaskStatus | str | None) -> TaskStatus | None:
        """Accept case-insensitive TaskStatus values when provided."""
        if value is None:
            return None
        return normalize_task_status(value)

    @field_validator("priority", mode="before")
    @classmethod
    def validate_priority(cls, value: TaskPriority | str | None) -> TaskPriority | None:
        """Accept case-insensitive TaskPriority values when provided."""
        if value is None:
            return None
        return normalize_task_priority(value)

    @field_validator("due_date")
    @classmethod
    def validate_due_date(cls, value: datetime | None) -> datetime | None:
        """Ensure due_date is stored in UTC when provided."""
        return _normalize_due_date(value)


class TaskRead(TaskBase):
    """Serialized Task response schema."""

    id: uuid.UUID
    project_id: uuid.UUID
    project_name: str | None = None
    created_by_id: uuid.UUID | None = None
    is_overdue: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TaskListResponse(BaseModel):
    """Paginated list of tasks."""

    items: list[TaskRead]
    total: int
    limit: int
    offset: int
