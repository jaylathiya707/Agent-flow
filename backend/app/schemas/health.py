"""Pydantic schemas for service and database health-check responses."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel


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
