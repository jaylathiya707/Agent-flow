"""Pydantic schemas for the Task entity."""

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import TaskPriority, TaskStatus


class TaskBase(BaseModel):
    """Shared fields for Task payloads."""

    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus = TaskStatus.PENDING
    priority: TaskPriority = TaskPriority.MEDIUM
    requires_human_approval: bool = False


class TaskCreate(TaskBase):
    """Payload for creating a Task record."""

    project_id: uuid.UUID
    created_by_id: uuid.UUID | None = None


class TaskUpdate(BaseModel):
    """Payload for partially updating a Task record."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    status: TaskStatus | None = None
    priority: TaskPriority | None = None
    requires_human_approval: bool | None = None


class TaskRead(TaskBase):
    """Serialized Task response schema."""

    id: uuid.UUID
    project_id: uuid.UUID
    created_by_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
