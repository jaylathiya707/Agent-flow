"""Pydantic request and response schemas for Phase 8 RAG and Long-Term Memory APIs."""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ai_engine.memory.schemas import (
    DocumentFormatLiteral,
    RAGCitation,
    RetrievalModeLiteral,
    RetrievedChunk,
    RetrievedMemory,
    VectorBackendCapability,
)
from app.models.enums import DocumentStatus, MemoryScope


class EmbeddingCapabilitiesRead(BaseModel):
    """Honest runtime status of embedding generation and vector storage backends."""

    embedding_provider: str
    configured_embedding_provider: str | None = None
    embedding_model: str | None = None
    embedding_dimensions: int = 0
    semantic_available: bool = False
    is_test_embedding: bool = False
    embedding_notice: str | None = None
    max_file_bytes: int | None = None
    database_vector_indexing_available: bool = False
    vector_backend: VectorBackendCapability


class DocumentChunkRead(BaseModel):
    """Serialized document chunk returned inside document details."""

    id: uuid.UUID
    document_id: uuid.UUID
    chunk_index: int
    content: str
    token_count: int
    char_start: int
    char_end: int
    page_number: int | None = None
    section_title: str | None = None
    has_embedding: bool = False
    embedding_dimensions: int = 0
    is_test_embedding: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class KnowledgeDocumentSummary(BaseModel):
    """Compact summary item returned by document upload/list endpoints."""

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None = None
    title: str
    file_name: str
    file_format: DocumentFormatLiteral | str
    file_size_bytes: int
    page_count: int
    chunk_count: int
    status: DocumentStatus
    embedding_provider: str
    embedding_model: str | None = None
    embedding_dimensions: int = 0
    is_test_embedding: bool = False
    error_message: str | None = None
    warnings: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class KnowledgeDocumentDetailRead(KnowledgeDocumentSummary):
    """Full document detail including extracted chunks and provenance metadata."""

    content_sha256: str
    mime_type: str | None = None
    chunks: list[DocumentChunkRead] = Field(default_factory=list)


class KnowledgeDocumentListResponse(BaseModel):
    """Paginated list of documents owned by the authenticated user."""

    items: list[KnowledgeDocumentSummary]
    total: int
    limit: int
    offset: int


class DocumentDeleteResponse(BaseModel):
    """Confirmation payload after deleting an indexed document."""

    deleted_id: uuid.UUID
    chunks_removed: int
    file_removed: bool
    message: str


class RAGRetrieveRequest(BaseModel):
    """Input payload for POST /api/memory/retrieve."""

    query: str = Field(..., min_length=2, max_length=2000)
    project_id: uuid.UUID | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    include_memories: bool = True
    strict_project_scope: bool = True

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Search query must contain at least 2 non-whitespace characters.")
        return cleaned


class RAGRetrieveResponse(BaseModel):
    """Grounded RAG search output with explicit retrieval mode and source citations."""

    query: str
    project_id: uuid.UUID | None = None
    chunks: list[RetrievedChunk] = Field(default_factory=list)
    memories: list[RetrievedMemory] = Field(default_factory=list)
    citations: list[RAGCitation] = Field(default_factory=list)
    semantic_available: bool = False
    retrieval_mode: RetrievalModeLiteral = "none"
    notice: str | None = None


class AgentMemoryCreate(BaseModel):
    """Input payload for creating a long-term memory entry."""

    title: str = Field(..., min_length=2, max_length=200)
    content: str = Field(..., min_length=3, max_length=8000)
    scope: MemoryScope = MemoryScope.USER
    category: str = Field(default="general", min_length=1, max_length=64)
    project_id: uuid.UUID | None = None
    tags: list[str] = Field(default_factory=list, max_length=15)
    source_type: str = Field(default="manual", min_length=1, max_length=64)
    source_id: str | None = Field(default=None, max_length=64)
    is_pinned: bool = False

    @field_validator("title", "content", "category")
    @classmethod
    def strip_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field must not be blank.")
        return stripped


class AgentMemoryUpdate(BaseModel):
    """Partial update payload for an existing long-term memory entry."""

    title: str | None = Field(default=None, min_length=2, max_length=200)
    content: str | None = Field(default=None, min_length=3, max_length=8000)
    scope: MemoryScope | None = None
    category: str | None = Field(default=None, min_length=1, max_length=64)
    project_id: uuid.UUID | None = None
    tags: list[str] | None = Field(default=None, max_length=15)
    is_pinned: bool | None = None


class AgentMemoryRead(BaseModel):
    """Serialized long-term memory record."""

    id: uuid.UUID
    owner_id: uuid.UUID
    project_id: uuid.UUID | None = None
    scope: MemoryScope
    category: str
    title: str
    content: str
    source_type: str
    source_id: str | None = None
    tags: list[str] = Field(default_factory=list)
    has_embedding: bool = False
    embedding_provider: str = "none"
    is_test_embedding: bool = False
    is_pinned: bool = False
    created_at: datetime
    updated_at: datetime


class AgentMemoryListResponse(BaseModel):
    """Paginated list of long-term memories owned by the authenticated user."""

    items: list[AgentMemoryRead]
    total: int
    limit: int
    offset: int


class MemorySearchRequest(BaseModel):
    """Input payload for POST /api/memory/memories/search."""

    query: str = Field(..., min_length=2, max_length=1000)
    project_id: uuid.UUID | None = None
    scope: MemoryScope | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    strict_project_scope: bool = True

    @field_validator("query")
    @classmethod
    def validate_query(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Search query must contain at least 2 non-whitespace characters.")
        return cleaned


class MemorySearchResponse(BaseModel):
    """Ranked long-term memory search response."""

    query: str
    items: list[RetrievedMemory] = Field(default_factory=list)
    semantic_available: bool = False
    retrieval_mode: RetrievalModeLiteral = "none"
    notice: str | None = None


class MemoryDeleteResponse(BaseModel):
    """Confirmation payload after deleting a memory record."""

    deleted_id: uuid.UUID
    message: str


__all__ = [
    "AgentMemoryCreate",
    "AgentMemoryListResponse",
    "AgentMemoryRead",
    "AgentMemoryUpdate",
    "DocumentChunkRead",
    "DocumentDeleteResponse",
    "EmbeddingCapabilitiesRead",
    "KnowledgeDocumentDetailRead",
    "KnowledgeDocumentListResponse",
    "KnowledgeDocumentSummary",
    "MemoryDeleteResponse",
    "MemorySearchRequest",
    "MemorySearchResponse",
    "RAGRetrieveRequest",
    "RAGRetrieveResponse",
]
