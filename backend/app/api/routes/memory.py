"""Authenticated FastAPI routes for Phase 8 RAG Knowledge Base & Long-Term Memory."""

from typing import Annotated
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import get_settings
from app.db.session import get_db
from app.models.enums import DocumentStatus, MemoryScope
from app.models.user import User
from app.schemas.memory import (
    AgentMemoryCreate,
    AgentMemoryListResponse,
    AgentMemoryRead,
    AgentMemoryUpdate,
    DocumentDeleteResponse,
    EmbeddingCapabilitiesRead,
    KnowledgeDocumentDetailRead,
    KnowledgeDocumentListResponse,
    MemoryDeleteResponse,
    MemorySearchRequest,
    MemorySearchResponse,
    RAGRetrieveRequest,
    RAGRetrieveResponse,
)
from app.services import memory_service
from app.services.memory_service import MemoryValidationError

router = APIRouter(prefix="/memory", tags=["memory"])

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/capabilities", response_model=EmbeddingCapabilitiesRead)
def read_memory_capabilities(
    _current_user: CurrentUser,
    db: DbSession,
) -> EmbeddingCapabilitiesRead:
    """Report live PostgreSQL pgvector status and configured embedding provider honesty."""
    return memory_service.get_capabilities(db)


@router.post(
    "/documents",
    response_model=KnowledgeDocumentDetailRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    current_user: CurrentUser,
    db: DbSession,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    project_id: uuid.UUID | None = Form(default=None),
    chunk_size: int | None = Form(default=None, ge=100, le=8000),
    chunk_overlap: int | None = Form(default=None, ge=0, le=4000),
) -> KnowledgeDocumentDetailRead:
    """Upload, extract, chunk, and index a TXT, Markdown, or PDF knowledge document."""
    settings = get_settings()
    max_bytes = settings.rag_max_file_bytes
    raw_bytes = await file.read(max_bytes + 1)
    if len(raw_bytes) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"Document exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MiB.",
        )

    try:
        return memory_service.ingest_document(
            db,
            owner_id=current_user.id,
            file_name=file.filename or "document.txt",
            raw_bytes=raw_bytes,
            mime_type=file.content_type,
            title=title,
            project_id=project_id,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
    except MemoryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get("/documents", response_model=KnowledgeDocumentListResponse)
def list_documents(
    current_user: CurrentUser,
    db: DbSession,
    project_id: uuid.UUID | None = None,
    document_status: DocumentStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> KnowledgeDocumentListResponse:
    """List documents owned by the authenticated user."""
    return memory_service.list_documents(
        db,
        owner_id=current_user.id,
        project_id=project_id,
        status=document_status,
        limit=limit,
        offset=offset,
    )


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentDetailRead)
def get_document_detail(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> KnowledgeDocumentDetailRead:
    """Inspect an owned knowledge document and all extracted chunks."""
    return memory_service.get_document_detail(
        db,
        document_id=document_id,
        owner_id=current_user.id,
    )


@router.delete("/documents/{document_id}", response_model=DocumentDeleteResponse)
def delete_document(
    document_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> DocumentDeleteResponse:
    """Delete an owned knowledge document, its chunks, and its stored file."""
    return memory_service.delete_document(
        db,
        document_id=document_id,
        owner_id=current_user.id,
    )


@router.post("/retrieve", response_model=RAGRetrieveResponse)
def retrieve_knowledge(
    payload: RAGRetrieveRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> RAGRetrieveResponse:
    """Retrieve ranked document chunks, verified citations, and matching memories."""
    packet = memory_service.retrieve_rag_context(
        db,
        owner_id=current_user.id,
        payload=payload,
    )
    return RAGRetrieveResponse(
        query=packet.query,
        project_id=payload.project_id,
        chunks=packet.chunks,
        memories=packet.memories,
        citations=packet.citations,
        semantic_available=packet.semantic_available,
        retrieval_mode=packet.retrieval_mode,
        notice=packet.notice,
    )


@router.post(
    "/memories",
    response_model=AgentMemoryRead,
    status_code=status.HTTP_201_CREATED,
)
def create_memory_entry(
    payload: AgentMemoryCreate,
    current_user: CurrentUser,
    db: DbSession,
) -> AgentMemoryRead:
    """Create a user-, project-, or workflow-scoped long-term memory entry."""
    try:
        return memory_service.create_memory(
            db,
            owner_id=current_user.id,
            payload=payload,
        )
    except MemoryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.get("/memories", response_model=AgentMemoryListResponse)
def list_memory_entries(
    current_user: CurrentUser,
    db: DbSession,
    project_id: uuid.UUID | None = None,
    scope: MemoryScope | None = None,
    category: str | None = None,
    pinned_only: bool = False,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> AgentMemoryListResponse:
    """List long-term memories owned by the authenticated user."""
    return memory_service.list_memories(
        db,
        owner_id=current_user.id,
        project_id=project_id,
        scope=scope,
        category=category,
        pinned_only=pinned_only,
        limit=limit,
        offset=offset,
    )


@router.post("/memories/search", response_model=MemorySearchResponse)
def search_memory_entries(
    payload: MemorySearchRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MemorySearchResponse:
    """Search long-term memories strictly within user/project boundaries."""
    return memory_service.search_memories(
        db,
        owner_id=current_user.id,
        payload=payload,
    )


@router.get("/memories/{memory_id}", response_model=AgentMemoryRead)
def get_memory_entry(
    memory_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> AgentMemoryRead:
    """Read a single owned long-term memory entry."""
    mem = memory_service.get_owned_memory_or_raise(
        db,
        memory_id=memory_id,
        owner_id=current_user.id,
    )
    return memory_service._serialize_memory(mem)


@router.patch("/memories/{memory_id}", response_model=AgentMemoryRead)
def update_memory_entry(
    memory_id: uuid.UUID,
    payload: AgentMemoryUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> AgentMemoryRead:
    """Update an owned long-term memory entry."""
    try:
        return memory_service.update_memory(
            db,
            memory_id=memory_id,
            owner_id=current_user.id,
            payload=payload,
        )
    except MemoryValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc


@router.delete("/memories/{memory_id}", response_model=MemoryDeleteResponse)
def delete_memory_entry(
    memory_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> MemoryDeleteResponse:
    """Delete an owned long-term memory entry."""
    return memory_service.delete_memory(
        db,
        memory_id=memory_id,
        owner_id=current_user.id,
    )
