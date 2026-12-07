"""Modular Phase 6B Execution Agent package."""

from ai_engine.execution.execution_agent import ExecutionAgent
from ai_engine.execution.execution_engine import ExecutionEngine
from ai_engine.execution.execution_protocol import (
    ALLOWED_STATUS_TRANSITIONS,
    can_transition,
    resolve_task_tool,
)
from ai_engine.execution.execution_validator import (
    ExecutionValidationResult,
    ExecutionValidator,
)
from ai_engine.execution.schemas import (
    EventLevelLiteral,
    ExecutionEngineResult,
    ExecutionEventRecord,
    ExecutionStatusLiteral,
    ExecutionTaskSpec,
    TaskAttemptResult,
    ToolDefinitionMetadata,
    ToolInvocationResult,
    ToolPermissionLiteral,
)
from ai_engine.execution.tool_registry import (
    SafeToolRegistry,
    ToolApprovalRequiredError,
    ToolArgumentError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolPermissionError,
    ToolSecurityError,
)

__all__ = [
    "ALLOWED_STATUS_TRANSITIONS",
    "EventLevelLiteral",
    "ExecutionAgent",
    "ExecutionEngine",
    "ExecutionEngineResult",
    "ExecutionEventRecord",
    "ExecutionStatusLiteral",
    "ExecutionTaskSpec",
    "ExecutionValidationResult",
    "ExecutionValidator",
    "SafeToolRegistry",
    "TaskAttemptResult",
    "ToolApprovalRequiredError",
    "ToolArgumentError",
    "ToolDefinitionMetadata",
    "ToolExecutionError",
    "ToolInvocationResult",
    "ToolNotFoundError",
    "ToolPermissionError",
    "ToolPermissionLiteral",
    "ToolSecurityError",
    "can_transition",
    "resolve_task_tool",
]
