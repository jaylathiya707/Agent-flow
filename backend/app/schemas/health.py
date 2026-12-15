"""Pydantic schemas for service and database health-check responses."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Response payload returned by the backend service health endpoint."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str
    timestamp: datetime


class DatabaseHealthResponse(BaseModel):
    """Response payload returned by the PostgreSQL database health endpoint."""

    status: Literal["ok", "error"]
    database: Literal["postgresql"]
    connected: bool
    latency_ms: float | None = None
    detail: str
    timestamp: datetime


class ReadinessCheckItem(BaseModel):
    """Individual readiness diagnostic result without sensitive connection or secret data."""

    name: str
    status: Literal["ok", "warn", "error"]
    detail: str
    latency_ms: float | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReadinessResponse(BaseModel):
    """Structured application readiness report for GET /api/health/readiness."""

    status: Literal["ready", "not_ready"]
    ready: bool
    timestamp: datetime
    checks: list[ReadinessCheckItem] = Field(default_factory=list)
