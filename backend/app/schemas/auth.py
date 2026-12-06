"""Pydantic schemas for user registration, login, tokens, and safe profiles."""

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.user import UserRead

_EMAIL_PATTERN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def normalize_and_validate_email(value: str) -> str:
    """Normalize email to lowercase and validate standard email structure."""
    normalized = value.strip().lower()
    if not normalized or len(normalized) > 255 or not _EMAIL_PATTERN.match(normalized):
        raise ValueError("Please provide a valid email address.")
    return normalized


def validate_password_strength(value: str) -> str:
    """Enforce minimum password length and character complexity."""
    if len(value) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    if len(value) > 128:
        raise ValueError("Password must be 128 characters or fewer.")
    if not any(ch.islower() for ch in value):
        raise ValueError("Password must include at least one lowercase letter.")
    if not any(ch.isupper() for ch in value):
        raise ValueError("Password must include at least one uppercase letter.")
    if not any(ch.isdigit() for ch in value):
        raise ValueError("Password must include at least one number.")
    return value


class UserRegisterRequest(BaseModel):
    """Payload for registering a new AgentFlow user."""

    full_name: str = Field(..., min_length=1, max_length=150)
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Full name cannot be blank.")
        return stripped

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_and_validate_email(value)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        return validate_password_strength(value)


class UserLoginRequest(BaseModel):
    """Payload for authenticating an existing user."""

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def validate_email(cls, value: str) -> str:
        return normalize_and_validate_email(value)


class TokenResponse(BaseModel):
    """Access token response paired with the authenticated user's safe profile."""

    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    user: UserRead


class AuthMessageResponse(BaseModel):
    """Generic status message returned by logout or session operations."""

    detail: str
