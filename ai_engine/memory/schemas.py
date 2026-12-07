"""Pydantic schemas and security guards for Phase 8 RAG and Long-Term Memory."""

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

DocumentFormatLiteral = Literal["txt", "md", "pdf"]
DocumentStatusLiteral = Literal["PENDING", "INDEXED", "FAILED"]
MemoryScopeLiteral = Literal["USER", "PROJECT", "WORKFLOW"]
RetrievalModeLiteral = Literal[
    "semantic",
    "hybrid",
    "lexical_fallback",
    "test_deterministic",
    "none",
]

_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("OpenAI-style API key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{16,}\b")),
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Private key PEM block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("Bearer JWT token", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")),
    (
        "Credential assignment",
        re.compile(
            r"(?i)\b(?:password|passwd|jwt_secret_key|api_key|secret_key|access_token|refresh_token)\s*[:=]\s*['\"]?[^\s'\"]{8,}"
        ),
    ),
)


def detect_sensitive_secret(text: str) -> str | None:
    """Return a descriptive category name if text looks like a secret/credential, else None."""
    if not text:
        return None
    for label, pattern in _SECRET_PATTERNS:
        if pattern.search(text):
            return label
    return None


class ExtractedPage(BaseModel):
    """Single logical page (PDF) or heading section extracted from a document."""

    page_number: int | None = Field(default=None, ge=1)
    section_title: str | None = Field(default=None, max_length=255)
    text: str = Field(..., min_length=1)


class DocumentExtractionResult(BaseModel):
    """Structured output returned by document text extraction."""

    title: str = Field(..., min_length=1, max_length=255)
    file_name: str = Field(..., min_length=1, max_length=255)
    file_format: DocumentFormatLiteral
    size_bytes: int = Field(..., ge=1)
    sha256_hex: str = Field(..., min_length=64, max_length=64)
    page_count: int = Field(default=1, ge=1)
    raw_text: str = Field(..., min_length=1)
    pages: list[ExtractedPage] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class ChunkSpec(BaseModel):
    """Single overlapping text chunk prepared for indexing and retrieval."""

    chunk_index: int = Field(..., ge=0)
    content: str = Field(..., min_length=1)
    token_count: int = Field(..., ge=1)
    char_start: int = Field(..., ge=0)
    char_end: int = Field(..., ge=1)
    page_number: int | None = Field(default=None, ge=1)
    section_title: str | None = Field(default=None, max_length=255)
    metadata: dict[str, Any] = Field(default_factory=dict)


class EmbeddingBatchResult(BaseModel):
    """Embedding batch result with honest capability & provenance metadata."""

    vectors: list[list[float]] | None = None
    dimensions: int = Field(default=0, ge=0)
    provider: str
    model_name: str | None = None
    is_test_embedding: bool = False
    semantic_available: bool = False
    notice: str | None = None


class VectorBackendCapability(BaseModel):
    """Live database vector capability report."""

    dialect: str
    pgvector_available: bool = False
    pgvector_installed: bool = False
    storage_mode: Literal["pgvector", "json_cosine"] = "json_cosine"
    notice: str | None = None


class RetrievedChunk(BaseModel):
    """Ranked document chunk returned from RAG search with explicit source citation."""

    chunk_id: str
    document_id: str
    document_title: str
    file_name: str
    chunk_index: int = Field(..., ge=0)
    page_number: int | None = None
    section_title: str | None = None
    snippet: str
    score: float = Field(..., ge=0.0, le=1.0)
    retrieval_mode: RetrievalModeLiteral
    is_test_embedding: bool = False
    project_id: str | None = None


class RetrievedMemory(BaseModel):
    """Ranked long-term memory entry returned from user/project memory lookup."""

    memory_id: str
    title: str
    content: str
    scope: MemoryScopeLiteral
    category: str
    project_id: str | None = None
    score: float = Field(..., ge=0.0, le=1.0)
    is_pinned: bool = False
    retrieval_mode: RetrievalModeLiteral


class RAGCitation(BaseModel):
    """Verified source attribution referencing only retrieved workspace chunks."""

    document_id: str
    document_title: str
    file_name: str
    chunk_id: str
    chunk_index: int
    page_number: int | None = None
    section_title: str | None = None
    score: float


class RAGContextPacket(BaseModel):
    """Combined RAG + Long-Term Memory context packet consumed by agents & APIs."""

    query: str
    chunks: list[RetrievedChunk] = Field(default_factory=list)
    memories: list[RetrievedMemory] = Field(default_factory=list)
    citations: list[RAGCitation] = Field(default_factory=list)
    semantic_available: bool = False
    retrieval_mode: RetrievalModeLiteral = "none"
    notice: str | None = None


__all__ = [
    "ChunkSpec",
    "DocumentExtractionResult",
    "DocumentFormatLiteral",
    "DocumentStatusLiteral",
    "EmbeddingBatchResult",
    "ExtractedPage",
    "MemoryScopeLiteral",
    "RAGCitation",
    "RAGContextPacket",
    "RetrievalModeLiteral",
    "RetrievedChunk",
    "RetrievedMemory",
    "VectorBackendCapability",
    "detect_sensitive_secret",
]
