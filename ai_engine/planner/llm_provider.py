"""Provider-independent LLM abstraction with bounded retries, jitter, deadline & circuit integration."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import json
import random
import threading
import time
from typing import Any, Literal

import httpx

from ai_engine.tools.schemas import redact_sensitive_text


class LLMProviderError(RuntimeError):
    """Base error for external LLM provider failures."""

    error_code: str = "LLM_PROVIDER_ERROR"
    retryable: bool = False
    retry_after_seconds: float | None = None

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        retryable: bool | None = None,
        retry_after_seconds: float | None = None,
    ) -> None:
        super().__init__(redact_sensitive_text(message))
        if error_code is not None:
            self.error_code = error_code
        if retryable is not None:
            self.retryable = retryable
        if retry_after_seconds is not None:
            self.retry_after_seconds = retry_after_seconds


class LLMNotConfiguredError(LLMProviderError):
    """Raised when no external LLM API key or provider is configured."""

    error_code = "LLM_NOT_CONFIGURED"
    retryable = False


class LLMAuthenticationError(LLMProviderError):
    """Raised on HTTP 401/403 credential failures (never retried)."""

    error_code = "LLM_AUTH_ERROR"
    retryable = False


class LLMValidationError(LLMProviderError):
    """Raised on non-retryable client validation/request errors (4xx excluding 429)."""

    error_code = "LLM_VALIDATION_ERROR"
    retryable = False


class LLMCircuitOpenError(LLMProviderError):
    """Raised when the provider circuit breaker blocks the call cleanly."""

    error_code = "CIRCUIT_OPEN"
    retryable = False


class LLMTimeoutError(LLMProviderError):
    """Raised when an LLM request exceeds the configured timeout."""

    error_code = "LLM_TIMEOUT"
    retryable = True


class LLMRateLimitError(LLMProviderError):
    """Raised when an LLM provider returns HTTP 429 rate-limiting."""

    error_code = "LLM_RATE_LIMITED"
    retryable = True


class LLMMalformedOutputError(LLMProviderError):
    """Raised when an LLM returns invalid or non-object JSON output (never retried)."""

    error_code = "LLM_MALFORMED_OUTPUT"
    retryable = False


@dataclass(frozen=True)
class LLMTokenUsage:
    """Normalized LLM token usage telemetry distinguishing fallback zero from missing data."""

    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    usage_source: Literal["PROVIDER", "FALLBACK_ZERO", "UNAVAILABLE"] = "UNAVAILABLE"


def _parse_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    return None


def _parse_usage_payload(payload: Any) -> LLMTokenUsage:
    """Extract provider token counts without fabricating numbers on missing or malformed usage."""
    if not isinstance(payload, dict):
        return LLMTokenUsage(
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            usage_source="UNAVAILABLE",
        )
    raw_usage = payload.get("usage")
    if not isinstance(raw_usage, dict):
        return LLMTokenUsage(
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            usage_source="UNAVAILABLE",
        )

    prompt_tokens = _parse_non_negative_int(raw_usage.get("prompt_tokens"))
    completion_tokens = _parse_non_negative_int(raw_usage.get("completion_tokens"))
    total_tokens = _parse_non_negative_int(raw_usage.get("total_tokens"))
    if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
        total_tokens = prompt_tokens + completion_tokens

    if prompt_tokens is None and completion_tokens is None and total_tokens is None:
        return LLMTokenUsage(
            prompt_tokens=None,
            completion_tokens=None,
            total_tokens=None,
            usage_source="UNAVAILABLE",
        )

    return LLMTokenUsage(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        usage_source="PROVIDER",
    )


@dataclass(frozen=True)
class LLMRetryPolicy:
    """Bounded exponential backoff, jitter, Retry-After, and total-deadline configuration."""

    max_attempts: int = 3
    base_delay_seconds: float = 0.25
    backoff_multiplier: float = 2.0
    max_delay_seconds: float = 4.0
    jitter_ratio: float = 0.2
    total_deadline_seconds: float | None = 25.0
    max_retry_after_seconds: float = 8.0


def _parse_retry_after_seconds(
    raw_value: str | None,
    *,
    max_retry_after: float,
    now_epoch_fn: Callable[[], float] = time.time,
) -> float | None:
    if not raw_value:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    try:
        numeric = float(cleaned)
        if numeric < 0:
            return 0.0
        return min(numeric, max_retry_after)
    except ValueError:
        pass
    try:
        parsed_dt = parsedate_to_datetime(cleaned)
        if parsed_dt.tzinfo is None:
            parsed_dt = parsed_dt.replace(tzinfo=timezone.utc)
        delta = parsed_dt.timestamp() - now_epoch_fn()
        if delta <= 0:
            return 0.0
        return min(delta, max_retry_after)
    except (TypeError, ValueError, OverflowError):
        return None


class LLMProvider(ABC):
    """Abstract interface for structured JSON plan generation providers."""

    provider_name: str
    model_name: str | None

    @abstractmethod
    def generate_structured_plan(
        self,
        prompt: str,
        *,
        max_tasks: int,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        """Generate a raw JSON object matching the planner schema."""

    def generate_structured_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        """Generate a raw JSON object from an arbitrary system + user prompt."""
        raise NotImplementedError(
            f"{type(self).__name__} does not implement generate_structured_json()."
        )


class NullLLMProvider(LLMProvider):
    """Offline placeholder provider used when no external LLM is configured."""

    provider_name = "deterministic_fallback"
    model_name = None
    last_usage: LLMTokenUsage = LLMTokenUsage(
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        usage_source="FALLBACK_ZERO",
    )

    def generate_structured_plan(
        self,
        prompt: str,
        *,
        max_tasks: int,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        raise LLMNotConfiguredError(
            "External LLM provider is disabled or API key is not configured."
        )

    def generate_structured_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        raise LLMNotConfiguredError(
            "External LLM provider is disabled or API key is not configured."
        )


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw model text, stripping optional markdown fences."""
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMMalformedOutputError("LLM returned malformed JSON.") from exc

    if not isinstance(parsed, dict):
        raise LLMMalformedOutputError("LLM output JSON root must be an object.")
    return parsed


class OpenAICompatibleLLMProvider(LLMProvider):
    """Resilient HTTP client for OpenAI-compatible chat completion JSON endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model_name: str = "gpt-4o-mini",
        provider_name: str = "openai_compatible",
        retry_policy: LLMRetryPolicy | None = None,
        circuit_breaker: Any | None = None,
        telemetry_hook: Callable[[dict[str, Any]], None] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        clock_fn: Callable[[], float] = time.monotonic,
        random_fn: Callable[[], float] = random.random,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.provider_name = provider_name
        self._retry_policy = retry_policy or LLMRetryPolicy()
        self._circuit_breaker = circuit_breaker
        self._telemetry_hook = telemetry_hook
        self._sleep = sleep_fn
        self._clock = clock_fn
        self._random = random_fn
        self._usage_tls = threading.local()

    @property
    def last_usage(self) -> LLMTokenUsage | None:
        """Return token usage captured from the most recent attempt on the current thread."""
        return getattr(self._usage_tls, "last_usage", None)

    @property
    def service_key(self) -> str:
        return f"llm:{self.provider_name}"

    def _emit_telemetry(
        self,
        *,
        status: str,
        attempt: int,
        duration_ms: float,
        error_code: str | None = None,
        retryable: bool = False,
        usage: LLMTokenUsage | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self._telemetry_hook is None:
            return
        try:
            self._telemetry_hook(
                {
                    "operation": f"llm_call:{self.provider_name}",
                    "status": status,
                    "error_code": error_code,
                    "retry_attempt": max(0, attempt - 1),
                    "duration_ms": round(max(0.0, duration_ms), 3),
                    "prompt_tokens": usage.prompt_tokens if usage else None,
                    "completion_tokens": usage.completion_tokens if usage else None,
                    "total_tokens": usage.total_tokens if usage else None,
                    "usage_source": usage.usage_source if usage else None,
                    "metadata": {
                        "provider": self.provider_name,
                        "model": self.model_name,
                        "attempt": attempt,
                        "retryable": retryable,
                        **(metadata or {}),
                    },
                }
            )
        except Exception:
            # Never break provider invocation due to optional telemetry hook errors.
            return

    def _single_attempt(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        endpoint = f"{self._base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model_name,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                response = client.post(endpoint, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            raise LLMTimeoutError(
                "LLM request timed out.",
                error_code="LLM_TIMEOUT",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError(
                f"Network error communicating with LLM provider: {type(exc).__name__}.",
                error_code="LLM_TRANSIENT_NETWORK",
                retryable=True,
            ) from exc

        status_code = int(response.status_code)
        if status_code == 429:
            raw_ra = response.headers.get("Retry-After") if hasattr(response, "headers") else None
            retry_after = _parse_retry_after_seconds(
                raw_ra,
                max_retry_after=self._retry_policy.max_retry_after_seconds,
            )
            raise LLMRateLimitError(
                "LLM provider rate limit exceeded.",
                error_code="LLM_RATE_LIMITED",
                retryable=True,
                retry_after_seconds=retry_after,
            )
        if status_code in (401, 403):
            raise LLMAuthenticationError(
                f"LLM provider authentication failed (HTTP {status_code}).",
                error_code=f"LLM_AUTH_HTTP_{status_code}",
                retryable=False,
            )
        if 400 <= status_code < 500:
            raise LLMValidationError(
                f"LLM provider rejected request (HTTP {status_code}).",
                error_code=f"LLM_CLIENT_HTTP_{status_code}",
                retryable=False,
            )
        if status_code >= 500:
            raise LLMProviderError(
                f"LLM provider upstream error (HTTP {status_code}).",
                error_code=f"LLM_HTTP_{status_code}",
                retryable=True,
            )

        try:
            payload = response.json()
            usage = _parse_usage_payload(payload)
            self._usage_tls.last_usage = usage
            content = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            self._usage_tls.last_usage = LLMTokenUsage(
                prompt_tokens=None,
                completion_tokens=None,
                total_tokens=None,
                usage_source="UNAVAILABLE",
            )
            raise LLMMalformedOutputError(
                "Unexpected LLM response envelope.",
                error_code="LLM_MALFORMED_OUTPUT",
                retryable=False,
            ) from exc

        if not isinstance(content, str) or not content.strip():
            raise LLMMalformedOutputError(
                "LLM returned empty message content.",
                error_code="LLM_MALFORMED_OUTPUT",
                retryable=False,
            )

        return _extract_json_object(content)

    def _compute_backoff_delay(
        self,
        *,
        attempt: int,
        err: LLMProviderError,
    ) -> float:
        policy = self._retry_policy
        exp_delay = min(
            policy.max_delay_seconds,
            policy.base_delay_seconds * (policy.backoff_multiplier ** max(0, attempt - 1)),
        )
        jitter_span = exp_delay * max(0.0, min(policy.jitter_ratio, 1.0))
        # Symmetric deterministic/mockable jitter in [-jitter_span, +jitter_span]
        rand_unit = max(0.0, min(1.0, float(self._random())))
        jittered = max(0.0, exp_delay + ((rand_unit * 2.0) - 1.0) * jitter_span)
        jittered = min(policy.max_delay_seconds, jittered)

        if err.retry_after_seconds is not None:
            bounded_ra = min(max(0.0, err.retry_after_seconds), policy.max_retry_after_seconds)
            return max(jittered, bounded_ra)
        return jittered

    def generate_structured_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        """Execute a single bounded retry + circuit-breaker protected LLM request."""
        policy = self._retry_policy
        max_attempts = max(1, int(policy.max_attempts))
        started = self._clock()
        deadline = policy.total_deadline_seconds

        if self._circuit_breaker is not None:
            try:
                self._circuit_breaker.before_call(self.service_key)
            except Exception as cb_exc:
                self._emit_telemetry(
                    status="BLOCKED",
                    attempt=1,
                    duration_ms=(self._clock() - started) * 1000.0,
                    error_code=getattr(cb_exc, "error_code", "CIRCUIT_OPEN"),
                    retryable=False,
                    metadata={"circuit_open": True},
                )
                raise LLMCircuitOpenError(str(cb_exc)) from cb_exc

        self._usage_tls.last_usage = None
        last_err: LLMProviderError | None = None
        for attempt in range(1, max_attempts + 1):
            attempt_start = self._clock()
            self._usage_tls.last_usage = None
            effective_timeout = max(0.05, float(timeout_seconds))
            if deadline is not None:
                remaining_for_call = deadline - (attempt_start - started)
                if remaining_for_call <= 0:
                    break
                effective_timeout = min(effective_timeout, remaining_for_call)

            try:
                parsed = self._single_attempt(
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    timeout_seconds=effective_timeout,
                )
                if self._circuit_breaker is not None:
                    self._circuit_breaker.record_success(self.service_key)
                self._emit_telemetry(
                    status="SUCCEEDED",
                    attempt=attempt,
                    duration_ms=(self._clock() - started) * 1000.0,
                    usage=self.last_usage,
                )
                return parsed
            except LLMProviderError as exc:
                last_err = exc
                if self._circuit_breaker is not None:
                    self._circuit_breaker.record_failure(
                        self.service_key,
                        error_code=exc.error_code,
                        transient=exc.retryable,
                    )
                self._emit_telemetry(
                    status="FAILED" if (not exc.retryable or attempt >= max_attempts) else "RETRYING",
                    attempt=attempt,
                    duration_ms=(self._clock() - attempt_start) * 1000.0,
                    error_code=exc.error_code,
                    retryable=exc.retryable,
                    usage=self.last_usage,
                )
                if not exc.retryable or attempt >= max_attempts:
                    raise

                delay = self._compute_backoff_delay(attempt=attempt, err=exc)
                if deadline is not None:
                    remaining = deadline - (self._clock() - started)
                    if remaining <= 0 or delay >= remaining:
                        raise
                if delay > 0:
                    self._sleep(delay)

        assert last_err is not None
        raise last_err

    def generate_structured_plan(
        self,
        prompt: str,
        *,
        max_tasks: int,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        """Call chat completions with JSON output for Planner task generation."""
        system_prompt = (
            "You are AgentFlow Planner. Output strictly valid JSON with "
            "plan_title, plan_summary, objective, goal_analysis, milestones, "
            f"tasks (a sensible non-duplicate count between 1 and {max_tasks} "
            "scaled to goal complexity; each task with temp_id, title, "
            "description, priority [LOW|MEDIUM|HIGH|URGENT], estimated_hours, "
            "milestone_key, dependencies, execution_order, "
            "requires_human_approval, subtasks), risks, and assumptions."
        )
        return self.generate_structured_json(
            system_prompt=system_prompt,
            user_prompt=prompt,
            timeout_seconds=timeout_seconds,
        )


def build_llm_provider(
    *,
    provider: str,
    api_key: str | None,
    base_url: str,
    model_name: str,
    retry_policy: LLMRetryPolicy | None = None,
    circuit_breaker: Any | None = None,
    telemetry_hook: Callable[[dict[str, Any]], None] | None = None,
) -> LLMProvider:
    """Instantiate the configured LLM provider or NullLLMProvider if offline."""
    normalized = provider.strip().lower()
    if normalized in ("", "fallback", "offline", "none") or not api_key:
        return NullLLMProvider()

    return OpenAICompatibleLLMProvider(
        api_key=api_key,
        base_url=base_url,
        model_name=model_name,
        provider_name=normalized,
        retry_policy=retry_policy,
        circuit_breaker=circuit_breaker,
        telemetry_hook=telemetry_hook,
    )
