"""Provider-independent LLM abstraction with timeout, error, and JSON handling."""

from abc import ABC, abstractmethod
import json
from typing import Any

import httpx


class LLMProviderError(RuntimeError):
    """Base error for external LLM provider failures."""


class LLMNotConfiguredError(LLMProviderError):
    """Raised when no external LLM API key or provider is configured."""


class LLMTimeoutError(LLMProviderError):
    """Raised when an LLM request exceeds the configured timeout."""


class LLMRateLimitError(LLMProviderError):
    """Raised when an LLM provider returns HTTP 429 rate-limiting."""


class LLMMalformedOutputError(LLMProviderError):
    """Raised when an LLM returns invalid or non-object JSON output."""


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
    """HTTP client for OpenAI-compatible chat completion JSON endpoints."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model_name: str = "gpt-4o-mini",
        provider_name: str = "openai_compatible",
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.provider_name = provider_name

    def generate_structured_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float,
    ) -> dict[str, Any]:
        """Call chat completions with JSON output and handle failures safely."""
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
            raise LLMTimeoutError("LLM request timed out.") from exc
        except httpx.HTTPError as exc:
            raise LLMProviderError("Network error communicating with LLM provider.") from exc

        if response.status_code == 429:
            raise LLMRateLimitError("LLM provider rate limit exceeded.")
        if response.status_code >= 400:
            raise LLMProviderError(f"LLM provider returned HTTP {response.status_code}.")

        try:
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMMalformedOutputError("Unexpected LLM response envelope.") from exc

        if not isinstance(content, str) or not content.strip():
            raise LLMMalformedOutputError("LLM returned empty message content.")

        return _extract_json_object(content)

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
    )
