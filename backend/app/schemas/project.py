"""Pydantic schemas for the Project entity."""

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field


class ProjectBase(BaseModel):
    """Shared fields for Project payloads."""

    name: str = Field(..., min_length=1, max_length=150)
    description: str | None = None
    is_archived: bool = False


class ProjectCreate(ProjectBase):
    """Payload for creating a Project record."""

    owner_id: uuid.UUID


class ProjectUpdate(BaseModel):
    """Payload for partially updating a Project record."""

    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None
    is_archived: bool | None = None


class ProjectRead(ProjectBase):
    """Serialized Project response schema."""

    id: uuid.UUID
    owner_id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
