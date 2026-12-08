"""Environment-configured, provider-based Web Search adapter (no HTML scraping)."""

from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field

from ai_engine.tools.schemas import (
    ExternalToolConfigurationError,
    ExternalToolError,
    ExternalToolRateLimitError,
    ExternalToolTimeoutError,
    ExternalToolTransientError,
    redact_sensitive_text,
)


class WebSearchArgs(BaseModel):
    """Input schema for web_search tool."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(..., min_length=2, max_length=400)
    max_results: int = Field(default=5, ge=1, le=10)


class WebSearchHit(BaseModel):
    """Single normalized external web search hit with preserved source URL."""

    title: str
    url: str
    snippet: str
    provider: str
    is_live_result: bool = True
    retrieved_at: str


class WebSearchOutput(BaseModel):
    """Validated output schema returned by WebSearchProvider adapters."""

    query: str
    provider: str
    is_live_result: bool = True
    data_freshness: str = "LIVE_SEARCH"
    retrieved_at: str
    result_count: int = Field(ge=0)
    results: list[WebSearchHit] = Field(default_factory=list)


def _is_valid_http_url(raw_url: str | None) -> bool:
    if not raw_url or not isinstance(raw_url, str):
        return False
    parsed = urlparse(raw_url.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


class WebSearchProvider(Protocol):
    """Protocol implemented by external web search providers."""

    provider_name: str
    is_configured: bool

    def search(
        self,
        *,
        query: str,
        max_results: int = 5,
        timeout_seconds: float = 10.0,
    ) -> WebSearchOutput:
        """Execute a live search query and return normalized results."""


class NullWebSearchProvider:
    """Safe unconfigured provider allowing startup without paid web search credentials."""

    provider_name = "none"
    is_configured = False

    def search(
        self,
        *,
        query: str,
        max_results: int = 5,
        timeout_seconds: float = 10.0,
    ) -> WebSearchOutput:
        _ = (query, max_results, timeout_seconds)
        raise ExternalToolConfigurationError(
            "Web search provider is not configured. Set AGENTFLOW_WEB_SEARCH_PROVIDER "
            "(tavily | serper | custom_json) and AGENTFLOW_WEB_SEARCH_API_KEY."
        )


class HttpApiWebSearchProvider:
    """Lightweight REST JSON adapter supporting Tavily, Serper, or compatible search endpoints."""

    def __init__(
        self,
        *,
        provider_name: str,
        api_key: str,
        base_url: str | None = None,
    ) -> None:
        cleaned_key = (api_key or "").strip()
        if not cleaned_key or cleaned_key.startswith("<"):
            raise ExternalToolConfigurationError("Valid web search API key is required.")
        self.provider_name = provider_name.strip().lower()
        self.is_configured = True
        self._api_key = cleaned_key
        if self.provider_name == "tavily":
            self._endpoint = (base_url or "https://api.tavily.com/search").rstrip("/")
        elif self.provider_name == "serper":
            self._endpoint = (base_url or "https://google.serper.dev/search").rstrip("/")
        else:
            if not base_url or not _is_valid_http_url(base_url):
                raise ExternalToolConfigurationError(
                    "custom_json web search requires a valid AGENTFLOW_WEB_SEARCH_BASE_URL."
                )
            self._endpoint = base_url.rstrip("/")

    def search(
        self,
        *,
        query: str,
        max_results: int = 5,
        timeout_seconds: float = 10.0,
    ) -> WebSearchOutput:
        now_iso = datetime.now(timezone.utc).isoformat()
        headers: dict[str, str] = {"Content-Type": "application/json", "Accept": "application/json"}
        payload: dict[str, Any]

        if self.provider_name == "tavily":
            headers["Authorization"] = f"Bearer {self._api_key}"
            payload = {
                "api_key": self._api_key,
                "query": query,
                "max_results": max_results,
                "include_answer": False,
            }
        elif self.provider_name == "serper":
            headers["X-API-KEY"] = self._api_key
            payload = {"q": query, "num": max_results}
        else:
            headers["Authorization"] = f"Bearer {self._api_key}"
            payload = {"query": query, "max_results": max_results}

        try:
            with httpx.Client(timeout=timeout_seconds, follow_redirects=False) as client:
                response = client.post(self._endpoint, json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise ExternalToolTimeoutError(
                f"Web search provider '{self.provider_name}' timed out after {timeout_seconds}s."
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalToolTransientError(
                f"Web search transport error ({self.provider_name}): "
                f"{redact_sensitive_text(str(exc))}"
            ) from exc

        if response.status_code == 429:
            raise ExternalToolRateLimitError(
                f"Web search provider '{self.provider_name}' rate limit exceeded (HTTP 429)."
            )
        if response.status_code in {401, 403}:
            raise ExternalToolConfigurationError(
                f"Web search provider '{self.provider_name}' rejected credentials (HTTP {response.status_code})."
            )
        if response.status_code >= 500:
            raise ExternalToolTransientError(
                f"Web search provider '{self.provider_name}' upstream error (HTTP {response.status_code})."
            )
        if response.status_code >= 400:
            raise ExternalToolError(
                f"Web search provider '{self.provider_name}' returned HTTP {response.status_code}.",
                error_code="PROVIDER_ERROR",
                retryable=False,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise ExternalToolError(
                f"Web search provider '{self.provider_name}' returned invalid JSON.",
                error_code="INVALID_PROVIDER_RESPONSE",
            ) from exc

        raw_items = data.get("results") or data.get("organic") or data.get("items") or []
        if not isinstance(raw_items, list):
            raise ExternalToolError(
                f"Web search provider '{self.provider_name}' returned malformed results list.",
                error_code="INVALID_PROVIDER_RESPONSE",
            )

        hits: list[WebSearchHit] = []
        for item in raw_items[:max_results]:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url") or item.get("link") or "").strip()
            if not _is_valid_http_url(url):
                continue
            title = str(item.get("title") or url).strip()[:250]
            snippet = str(
                item.get("content") or item.get("snippet") or item.get("description") or ""
            ).strip()[:600]
            hits.append(
                WebSearchHit(
                    title=title,
                    url=url,
                    snippet=snippet,
                    provider=self.provider_name,
                    is_live_result=True,
                    retrieved_at=now_iso,
                )
            )

        return WebSearchOutput(
            query=query,
            provider=self.provider_name,
            is_live_result=True,
            data_freshness="LIVE_SEARCH",
            retrieved_at=now_iso,
            result_count=len(hits),
            results=hits,
        )


def build_web_search_provider(
    *,
    provider: str = "none",
    api_key: str | None = None,
    base_url: str | None = None,
) -> WebSearchProvider:
    """Build configured WebSearchProvider cleanly without failing startup when unconfigured."""
    normalized = (provider or "none").strip().lower()
    if normalized in {"none", "", "disabled"}:
        return NullWebSearchProvider()
    if not api_key or not api_key.strip() or api_key.strip().startswith("<"):
        return NullWebSearchProvider()
    if normalized in {"tavily", "serper", "custom_json"}:
        return HttpApiWebSearchProvider(
            provider_name=normalized,
            api_key=api_key,
            base_url=base_url,
        )
    return NullWebSearchProvider()


__all__ = [
    "HttpApiWebSearchProvider",
    "NullWebSearchProvider",
    "WebSearchArgs",
    "WebSearchHit",
    "WebSearchOutput",
    "WebSearchProvider",
    "build_web_search_provider",
]
