"""Embedding provider abstraction for Phase 8 RAG and Agent Memory.

CRITICAL HONESTY GUARANTEE:
- `OpenAICompatibleEmbeddingProvider` generates real semantic embeddings via a configured
  external `/embeddings` API endpoint.
- `NullEmbeddingProvider` is used when no real embedding API key/endpoint is configured;
  it returns `vectors=None` (`semantic_available=False`) so retrieval transparently falls back
  to lexical search and never fabricates semantic similarity.
- `DeterministicTestEmbeddingProvider` is ONLY for automated unit tests (`test_deterministic`)
  and sets `is_test_embedding=True`, `semantic_available=False`.
"""

import hashlib
import math
from typing import Protocol

import httpx

from ai_engine.memory.schemas import EmbeddingBatchResult


class EmbeddingProviderError(RuntimeError):
    """Raised when a configured external embedding provider fails."""


class EmbeddingProvider(Protocol):
    """Common interface implemented by all embedding providers."""

    provider_name: str
    model_name: str | None
    dimensions: int
    is_test_embedding: bool
    semantic_available: bool

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        """Compute embedding vectors (or honest unavailability) for a batch of texts."""
        ...


class NullEmbeddingProvider:
    """Explicitly reports that no real embedding provider is configured."""

    provider_name = "none"
    model_name = None
    dimensions = 0
    is_test_embedding = False
    semantic_available = False

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        _ = texts
        return EmbeddingBatchResult(
            vectors=None,
            dimensions=0,
            provider=self.provider_name,
            model_name=None,
            is_test_embedding=False,
            semantic_available=False,
            notice=(
                "No real embedding provider is configured. Set AGENTFLOW_EMBEDDING_PROVIDER "
                "and AGENTFLOW_EMBEDDING_API_KEY (or LLM API key) for semantic vector embeddings; "
                "using transparent lexical fallback in the meantime."
            ),
        )


class DeterministicTestEmbeddingProvider:
    """Unit-test-only deterministic projection vectors (NEVER real semantic embeddings)."""

    provider_name = "deterministic_test"
    model_name = "sha256-test-projection-v1"
    is_test_embedding = True
    semantic_available = False

    def __init__(self, dimensions: int = 32) -> None:
        if dimensions < 8 or dimensions > 1536:
            raise ValueError("Test embedding dimensions must be between 8 and 1536.")
        self.dimensions = dimensions

    def _project_text(self, text: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = [t.lower() for t in text.split() if t.strip()] or ["__empty__"]
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            bucket = int.from_bytes(digest[:2], "big") % self.dimensions
            sign = 1.0 if (digest[2] % 2 == 0) else -1.0
            vec[bucket] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [round(v / norm, 6) for v in vec]

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        vectors = [self._project_text(t) for t in texts]
        return EmbeddingBatchResult(
            vectors=vectors,
            dimensions=self.dimensions,
            provider=self.provider_name,
            model_name=self.model_name,
            is_test_embedding=True,
            semantic_available=False,
            notice=(
                "Unit-test deterministic token projection vectors (is_test_embedding=True); "
                "not real semantic embeddings."
            ),
        )


class OpenAICompatibleEmbeddingProvider:
    """Calls an OpenAI-compatible `/embeddings` endpoint using httpx."""

    provider_name = "openai_compatible"
    is_test_embedding = False
    semantic_available = True

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        model_name: str = "text-embedding-3-small",
        dimensions: int | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise EmbeddingProviderError("Embedding API key is required.")
        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self.model_name = model_name
        self.dimensions = dimensions or 1536
        self._timeout = timeout_seconds

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        if not texts:
            return EmbeddingBatchResult(
                vectors=[],
                dimensions=self.dimensions,
                provider=self.provider_name,
                model_name=self.model_name,
                is_test_embedding=False,
                semantic_available=True,
            )

        url = f"{self._base_url}/embeddings"
        payload: dict[str, object] = {
            "model": self.model_name,
            "input": texts,
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(timeout=self._timeout) as client:
                response = client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                body = response.json()
        except httpx.HTTPError as exc:
            raise EmbeddingProviderError(f"Embedding HTTP request failed: {exc}") from exc
        except ValueError as exc:
            raise EmbeddingProviderError(f"Invalid JSON from embedding API: {exc}") from exc

        data = body.get("data")
        if not isinstance(data, list) or len(data) != len(texts):
            raise EmbeddingProviderError(
                "Embedding API response did not contain matching vector count."
            )

        sorted_items = sorted(data, key=lambda item: int(item.get("index", 0)))
        vectors = [[float(v) for v in item["embedding"]] for item in sorted_items]
        actual_dim = len(vectors[0]) if vectors else self.dimensions
        self.dimensions = actual_dim
        return EmbeddingBatchResult(
            vectors=vectors,
            dimensions=actual_dim,
            provider=self.provider_name,
            model_name=self.model_name,
            is_test_embedding=False,
            semantic_available=True,
            notice=None,
        )


def build_embedding_provider(
    *,
    provider: str = "none",
    api_key: str | None = None,
    base_url: str = "https://api.openai.com/v1",
    model_name: str = "text-embedding-3-small",
    dimensions: int | None = None,
    timeout_seconds: float = 20.0,
) -> EmbeddingProvider:
    """Instantiate configured embedding provider without faking semantic vectors."""
    normalized = (provider or "none").strip().lower()
    if normalized in {"openai", "openai_compatible"}:
        if api_key and api_key.strip() and not api_key.strip().startswith("<"):
            return OpenAICompatibleEmbeddingProvider(
                api_key=api_key,
                base_url=base_url,
                model_name=model_name,
                dimensions=dimensions,
                timeout_seconds=timeout_seconds,
            )
        return NullEmbeddingProvider()

    if normalized == "test_deterministic":
        return DeterministicTestEmbeddingProvider(dimensions=dimensions or 32)

    return NullEmbeddingProvider()


__all__ = [
    "DeterministicTestEmbeddingProvider",
    "EmbeddingProvider",
    "EmbeddingProviderError",
    "NullEmbeddingProvider",
    "OpenAICompatibleEmbeddingProvider",
    "build_embedding_provider",
]
