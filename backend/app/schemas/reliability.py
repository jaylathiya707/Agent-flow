"""Pydantic request and response schemas for Phase 11 Reliability & Monitoring APIs."""

from datetime import datetime
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    CircuitBreakerStatus,
    ExecutionStatus,
    FailureCategory,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
)
from app.schemas.execution import ExecutionSessionRead


class ReliabilityOverviewResponse(BaseModel):
    """Owner-scoped operational reliability overview and global circuit-breaker summary."""

    start_date: datetime | None = None
    end_date: datetime | None = None
    total_executions: int = Field(ge=0)
    successful_executions: int = Field(ge=0)
    failed_executions: int = Field(ge=0)
    running_executions: int = Field(ge=0)
    stale_executions: int = Field(ge=0)
    success_rate: float = Field(ge=0.0, le=100.0)
    avg_execution_duration_ms: float = Field(ge=0.0)
    total_reliability_events: int = Field(ge=0)
    open_circuit_breakers: int = Field(ge=0)
    unacknowledged_alerts: int = Field(ge=0)
    recent_failure_count: int = Field(ge=0)
    generated_at: datetime


class ReliabilityMetricBucket(BaseModel):
    """Time-bucketed execution/telemetry rate summary."""

    bucket_start: datetime
    total_requests: int = Field(ge=0)
    success_count: int = Field(ge=0)
    failure_count: int = Field(ge=0)
    success_rate: float = Field(ge=0.0, le=100.0)
    average_duration_ms: float = Field(ge=0.0)


class ReliabilityMetricsResponse(BaseModel):
    """SQL-aggregated throughput, latency percentiles, and time-series buckets."""

    start_date: datetime
    end_date: datetime
    interval: Literal["hour", "day"]
    component: ReliabilityComponent | None = None
    operation: str | None = None
    status: str | None = None
    total_requests: int = Field(ge=0)
    success_count: int = Field(ge=0)
    failure_count: int = Field(ge=0)
    success_rate: float = Field(ge=0.0, le=100.0)
    average_duration_ms: float = Field(ge=0.0)
    p50_duration_ms: float = Field(ge=0.0)
    p95_duration_ms: float = Field(ge=0.0)
    p99_duration_ms: float = Field(ge=0.0)
    buckets: list[ReliabilityMetricBucket] = Field(default_factory=list)


class FailureAnalyticsItem(BaseModel):
    """Sanitized aggregated failure summary with zero raw secrets or exception traces."""

    failure_category: FailureCategory
    component: ReliabilityComponent
    operation: str
    error_code: str
    occurrence_count: int = Field(ge=0)
    latest_occurrence: datetime
    related_entity_id: uuid.UUID | None = None
    max_retry_attempt: int = Field(ge=0)
    avg_retry_attempt: float = Field(ge=0.0)


class FailureAnalyticsListResponse(BaseModel):
    """Paginated sanitized failure analytics response."""

    items: list[FailureAnalyticsItem]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class CircuitBreakerStateRead(BaseModel):
    """Serialized dependency circuit-breaker state without sensitive internals."""

    model_config = ConfigDict(from_attributes=True)

    service_key: str
    state: CircuitBreakerStatus
    failure_count: int = Field(ge=0)
    success_count: int = Field(ge=0)
    last_error_code: str | None = None
    last_failure_at: datetime | None = None
    opened_at: datetime | None = None
    next_retry_at: datetime | None = None
    updated_at: datetime


class CircuitBreakerListResponse(BaseModel):
    """List of active persisted circuit breakers."""

    items: list[CircuitBreakerStateRead]
    total: int = Field(ge=0)


class CircuitBreakerResetRequest(BaseModel):
    """Validated input for POST /api/reliability/circuit-breakers/{service_key}/reset."""

    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=500)


class CircuitBreakerResetResponse(BaseModel):
    """Result of an authorized atomic circuit-breaker reset."""

    circuit_breaker: CircuitBreakerStateRead
    previous_state: CircuitBreakerStatus
    reset_by_user_id: uuid.UUID
    reset_at: datetime
    message: str


class StaleExecutionTaskSummary(BaseModel):
    """Owner-safe task descriptor inside a stale execution session."""

    title: str
    tool_name: str | None = None
    execution_order: int = Field(ge=1)


class StaleExecutionItem(BaseModel):
    """Owner-scoped stale execution metadata and recovery eligibility assessment."""

    execution_id: uuid.UUID
    project_id: uuid.UUID
    planning_session_id: uuid.UUID | None = None
    task_id: uuid.UUID | None = None
    status: ExecutionStatus
    total_tasks: int = Field(ge=0)
    completed_tasks: int = Field(ge=0)
    tasks: list[StaleExecutionTaskSummary] = Field(default_factory=list)
    last_activity_at: datetime
    claim_expires_at: datetime | None = None
    duration_ms: float | None = None
    error_code: str | None = None
    cancel_requested: bool
    recovery_eligible: bool
    recovery_reason: str


class StaleExecutionListResponse(BaseModel):
    """Paginated list of stale RUNNING executions belonging to the authenticated owner."""

    items: list[StaleExecutionItem]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class StaleExecutionRecoverRequest(BaseModel):
    """Validated input for POST /api/reliability/stale-executions/{execution_id}/recover."""

    model_config = ConfigDict(extra="forbid")

    resume: bool = False


class StaleExecutionRecoverResponse(BaseModel):
    """Result returned after safely recovering (or failing closed) a stale execution."""

    execution_id: uuid.UUID
    previous_status: ExecutionStatus
    recovered_status: ExecutionStatus
    completed_tasks: int = Field(ge=0)
    total_tasks: int = Field(ge=0)
    error_code: str | None = None
    recovered: bool
    message: str
    execution: ExecutionSessionRead


class ReliabilityAlertRead(BaseModel):
    """Serialized secret-free reliability alert."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    owner_id: uuid.UUID | None = None
    alert_type: str
    severity: ReliabilityAlertSeverity
    component: ReliabilityComponent
    title: str
    message: str
    is_acknowledged: bool
    acknowledged_at: datetime | None = None
    created_at: datetime


class ReliabilityAlertListResponse(BaseModel):
    """Paginated reliability alerts with unacknowledged count summary."""

    items: list[ReliabilityAlertRead]
    total: int = Field(ge=0)
    unacknowledged_count: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)


class ReliabilityAlertAcknowledgeResponse(BaseModel):
    """Result of an atomic owner-verified alert acknowledgement."""

    alert: ReliabilityAlertRead
    acknowledged: bool
    message: str
