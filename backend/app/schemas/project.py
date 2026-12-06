"""Pydantic schemas for the Project entity."""

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProjectBase(BaseModel):
    """Shared fields for Project payloads."""

    name: str = Field(..., min_length=1, max_length=150)
    description: str | None = None
    is_archived: bool = False

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        """Strip whitespace and ensure project name is not blank."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("Project name cannot be blank.")
        return stripped


class ProjectCreate(ProjectBase):
    """Payload for creating a Project record."""

    owner_id: uuid.UUID | None = None


class ProjectUpdate(BaseModel):
    """Payload for partially updating a Project record."""

    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = None
    is_archived: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        """Strip whitespace and reject blank project names when provided."""
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Project name cannot be blank.")
        return stripped


class ProjectRead(ProjectBase):
    """Serialized Project response schema."""

    id: uuid.UUID
    owner_id: uuid.UUID
    task_count: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProjectListResponse(BaseModel):
    """Paginated list of projects."""

    items: list[ProjectRead]
    total: int
    limit: int
    offset: int
