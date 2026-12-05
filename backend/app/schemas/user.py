"""Pydantic schemas for the User entity."""

from datetime import datetime
import uuid

from pydantic import BaseModel, ConfigDict, Field


class UserBase(BaseModel):
    """Shared fields for User payloads."""

    email: str = Field(..., min_length=3, max_length=255)
    full_name: str = Field(..., min_length=1, max_length=150)
    is_active: bool = True


class UserCreate(UserBase):
    """Payload for creating a User record."""


class UserUpdate(BaseModel):
    """Payload for partially updating a User record."""

    email: str | None = Field(default=None, min_length=3, max_length=255)
    full_name: str | None = Field(default=None, min_length=1, max_length=150)
    is_active: bool | None = None


class UserRead(UserBase):
    """Serialized User response schema."""

    id: uuid.UUID
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)
