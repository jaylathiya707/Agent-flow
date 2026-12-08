"""ReliableToolExecutor handling permissions, HITL approval gate, bounded retries, backoff & redaction."""

from collections.abc import Callable
import time
from typing import Any

from ai_engine.tools.registry import ExternalToolRegistry, RegisteredExternalTool
from ai_engine.tools.schemas import (
    ExternalToolApprovalRequiredError,
    ExternalToolCancelledError,
    ExternalToolConfigurationError,
    ExternalToolDisabledError,
    ExternalToolError,
    ExternalToolPermissionError,
    ToolExecutionResultPayload,
    redact_sensitive_data,
    redact_sensitive_text,
)


class ReliableToolExecutor:
    """Executes registered external tools safely with bounded exponential backoff retries."""

    def __init__(
        self,
        registry: ExternalToolRegistry,
        *,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._registry = registry
        self._sleep = sleep_fn

    def validate_and_authorize(
        self,
        tool_id: str,
        arguments: dict[str, Any],
        *,
        granted_permissions: set[str],
        human_approved: bool,
        user_overrides: dict[str, bool] | None = None,
    ) -> tuple[RegisteredExternalTool, Any]:
        """Validate tool existence, enabled flag, configuration, permissions, HITL gate, and schema."""
        entry = self._registry.get_entry(tool_id, overrides=user_overrides)
        defn = entry.definition

        if not defn.enabled:
            raise ExternalToolDisabledError(f"Tool '{tool_id}' is disabled for this user.")

        normalized_perms = {str(p).upper() for p in granted_permissions}
        if defn.permission_level not in normalized_perms:
            raise ExternalToolPermissionError(
                f"Permission '{defn.permission_level}' is required to run tool '{tool_id}'."
            )

        parsed_args = self._registry.validate_input(entry, arguments)

        if not defn.configured:
            raise ExternalToolConfigurationError(
                defn.configuration_note or f"Tool '{tool_id}' is not configured."
            )

        if (defn.requires_approval or defn.permission_level in {"WRITE", "DESTRUCTIVE"}) and not human_approved:
            raise ExternalToolApprovalRequiredError(
                f"Tool '{tool_id}' ({defn.permission_level}) requires explicit human approval."
            )

        return entry, parsed_args

    def execute(
        self,
        tool_id: str,
        arguments: dict[str, Any],
        *,
        granted_permissions: set[str],
        human_approved: bool = False,
        user_overrides: dict[str, bool] | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> ToolExecutionResultPayload:
        """Validate, authorize, and run a tool with bounded retries & redacted telemetry."""
        redacted_args = redact_sensitive_data(arguments)
        entry, parsed_args = self.validate_and_authorize(
            tool_id,
            arguments,
            granted_permissions=granted_permissions,
            human_approved=human_approved,
            user_overrides=user_overrides,
        )
        defn = entry.definition
        policy = defn.retry_policy
        # Never retry non-idempotent tools blindly
        max_attempts = policy.max_attempts if (policy.retryable and defn.is_idempotent) else 1

        started = time.perf_counter()
        attempts_made = 0
        last_err: ExternalToolError | None = None

        for attempt in range(1, max_attempts + 1):
            if should_cancel is not None and should_cancel():
                return ToolExecutionResultPayload(
                    tool_id=tool_id,
                    status="CANCELLED",
                    success=False,
                    output={},
                    error_message="Tool execution cancelled before attempt.",
                    error_code="CANCELLED",
                    attempts_made=attempts_made,
                    duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                    is_live_data=entry.is_live_data,
                    redacted_arguments=redacted_args if isinstance(redacted_args, dict) else {},
                )

            attempts_made = attempt
            try:
                raw_output = entry.handler(parsed_args)
                validated_out = entry.output_model.model_validate(raw_output)
                safe_output = redact_sensitive_data(validated_out.model_dump())
                return ToolExecutionResultPayload(
                    tool_id=tool_id,
                    status="SUCCEEDED",
                    success=True,
                    output=safe_output if isinstance(safe_output, dict) else {"result": safe_output},
                    error_message=None,
                    error_code=None,
                    attempts_made=attempts_made,
                    duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                    is_live_data=entry.is_live_data,
                    redacted_arguments=redacted_args if isinstance(redacted_args, dict) else {},
                )
            except ExternalToolCancelledError as exc:
                return ToolExecutionResultPayload(
                    tool_id=tool_id,
                    status="CANCELLED",
                    success=False,
                    output={},
                    error_message=redact_sensitive_text(str(exc)),
                    error_code=exc.error_code,
                    attempts_made=attempts_made,
                    duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
                    is_live_data=entry.is_live_data,
                    redacted_arguments=redacted_args if isinstance(redacted_args, dict) else {},
                )
            except ExternalToolError as exc:
                last_err = exc
                if (
                    exc.retryable
                    and policy.retryable
                    and defn.is_idempotent
                    and attempt < max_attempts
                ):
                    delay = min(
                        policy.max_delay_seconds,
                        policy.base_delay_seconds * (policy.backoff_multiplier ** (attempt - 1)),
                    )
                    if delay > 0:
                        self._sleep(delay)
                    continue
                break
            except Exception as exc:
                last_err = ExternalToolError(
                    redact_sensitive_text(str(exc)) or type(exc).__name__,
                    error_code="UNEXPECTED_TOOL_ERROR",
                    retryable=False,
                )
                break

        return ToolExecutionResultPayload(
            tool_id=tool_id,
            status="FAILED",
            success=False,
            output={},
            error_message=redact_sensitive_text(str(last_err)) if last_err else "Tool execution failed.",
            error_code=last_err.error_code if last_err else "TOOL_FAILED",
            attempts_made=attempts_made,
            duration_ms=round((time.perf_counter() - started) * 1000.0, 3),
            is_live_data=entry.is_live_data,
            redacted_arguments=redacted_args if isinstance(redacted_args, dict) else {},
        )


__all__ = ["ReliableToolExecutor"]
