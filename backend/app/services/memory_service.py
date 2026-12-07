"""Persistence, document ingestion, RAG retrieval, and long-term memory services."""

import logging
from pathlib import Path
import shutil
import sys
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

# Ensure repository root (`ai_engine/`) is importable regardless of working directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.memory import (  # noqa: E402
    ChunkConfig,
    EmbeddingProvider,
    EmbeddingProviderError,
    NullEmbeddingProvider,
    RAGContextPacket,
    RetrievalModeLiteral,
    RetrievedChunk,
    RetrievedMemory,
    build_citations_from_chunks,
    build_embedding_provider,
    chunk_document,
    cosine_similarity,
    detect_sensitive_secret,
    extract_document_content,
    inspect_pgvector_capability,
    lexical_relevance_score,
)
from app.core.config import get_settings  # noqa: E402
from app.models.enums import DocumentStatus, MemoryScope  # noqa: E402
from app.models.memory import AgentMemory, DocumentChunk, KnowledgeDocument  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.schemas.memory import (  # noqa: E402
    AgentMemoryCreate,
    AgentMemoryListResponse,
    AgentMemoryRead,
    AgentMemoryUpdate,
    DocumentChunkRead,
    DocumentDeleteResponse,
    EmbeddingCapabilitiesRead,
    KnowledgeDocumentDetailRead,
    KnowledgeDocumentListResponse,
    KnowledgeDocumentSummary,
    MemoryDeleteResponse,
    MemorySearchRequest,
    MemorySearchResponse,
    RAGRetrieveRequest,
    RAGRetrieveResponse,
)
from app.services.exceptions import (  # noqa: E402
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)

logger = logging.getLogger(__name__)


class MemoryValidationError(ValueError):
    """Raised when document or memory payload fails business or security validation."""


def _resolve_rag_storage_root() -> Path:
    """Resolve user-scoped document storage directory inside workspace."""
    settings = get_settings()
    if settings.rag_storage_dir:
        base = Path(settings.rag_storage_dir).expanduser().resolve()
    else:
        base = (REPO_ROOT / "data" / "rag_documents").resolve()
    base.mkdir(parents=True, exist_ok=True)
    return base


def _build_default_embedding_provider() -> EmbeddingProvider:
    """Instantiate configured embedding provider without fabricating semantic vectors."""
    settings = get_settings()
    api_key = settings.embedding_api_key or (
        settings.llm_api_key
        if settings.embedding_provider in {"openai", "openai_compatible"}
        else None
    )
    return build_embedding_provider(
        provider=settings.embedding_provider,
        api_key=api_key,
        base_url=settings.embedding_base_url,
        model_name=settings.embedding_model,
        dimensions=settings.embedding_dimensions,
        timeout_seconds=settings.embedding_timeout_seconds,
    )


def _validate_owned_project_id(
    db: Session,
    *,
    owner_id: uuid.UUID,
    project_id: uuid.UUID | None,
) -> Project | None:
    """Ensure a referenced project exists and belongs to the authenticated user."""
    if project_id is None:
        return None
    project = db.scalar(select(Project).where(Project.id == project_id))
    if project is None:
        raise ResourceNotFoundError(f"Project '{project_id}' was not found.")
    if project.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to attach resources to this project.")
    return project


def get_owned_document_or_raise(
    db: Session,
    *,
    document_id: uuid.UUID,
    owner_id: uuid.UUID,
    load_chunks: bool = False,
) -> KnowledgeDocument:
    """Load a KnowledgeDocument and enforce strict owner isolation."""
    stmt = select(KnowledgeDocument).where(KnowledgeDocument.id == document_id)
    if load_chunks:
        stmt = stmt.options(selectinload(KnowledgeDocument.chunks))
    doc = db.scalar(stmt)
    if doc is None:
        raise ResourceNotFoundError(f"Knowledge document '{document_id}' was not found.")
    if doc.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this knowledge document.")
    return doc


def get_owned_memory_or_raise(
    db: Session,
    *,
    memory_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> AgentMemory:
    """Load an AgentMemory record and enforce strict owner isolation."""
    mem = db.scalar(select(AgentMemory).where(AgentMemory.id == memory_id))
    if mem is None:
        raise ResourceNotFoundError(f"Memory entry '{memory_id}' was not found.")
    if mem.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this memory entry.")
    return mem


def _serialize_doc_summary(doc: KnowledgeDocument) -> KnowledgeDocumentSummary:
    meta = dict(doc.metadata_json or {})
    warnings = [str(w) for w in (meta.get("warnings") or [])]
    return KnowledgeDocumentSummary(
        id=doc.id,
        owner_id=doc.owner_id,
        project_id=doc.project_id,
        title=doc.title,
        file_name=doc.file_name,
        file_format=doc.file_format,
        file_size_bytes=doc.file_size_bytes,
        page_count=doc.page_count,
        chunk_count=doc.chunk_count,
        status=doc.status,
        embedding_provider=doc.embedding_provider,
        embedding_model=doc.embedding_model,
        embedding_dimensions=doc.embedding_dimensions,
        is_test_embedding=doc.is_test_embedding,
        error_message=doc.error_message,
        warnings=warnings,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _serialize_doc_detail(doc: KnowledgeDocument) -> KnowledgeDocumentDetailRead:
    summary = _serialize_doc_summary(doc)
    sorted_chunks = sorted(doc.chunks, key=lambda c: c.chunk_index)
    chunk_reads = [
        DocumentChunkRead(
            id=ch.id,
            document_id=ch.document_id,
            chunk_index=ch.chunk_index,
            content=ch.content,
            token_count=ch.token_count,
            char_start=ch.char_start,
            char_end=ch.char_end,
            page_number=ch.page_number,
            section_title=ch.section_title,
            has_embedding=ch.embedding_json is not None,
            embedding_dimensions=ch.embedding_dimensions,
            is_test_embedding=ch.is_test_embedding,
            metadata=dict(ch.metadata_json or {}),
            created_at=ch.created_at,
        )
        for ch in sorted_chunks
    ]
    return KnowledgeDocumentDetailRead(
        **summary.model_dump(),
        content_sha256=doc.content_sha256,
        mime_type=doc.mime_type,
        chunks=chunk_reads,
    )


def _serialize_memory(mem: AgentMemory) -> AgentMemoryRead:
    return AgentMemoryRead(
        id=mem.id,
        owner_id=mem.owner_id,
        project_id=mem.project_id,
        scope=mem.scope,
        category=mem.category,
        title=mem.title,
        content=mem.content,
        source_type=mem.source_type,
        source_id=mem.source_id,
        tags=[str(t) for t in (mem.tags_json or [])],
        has_embedding=mem.embedding_json is not None,
        embedding_provider=mem.embedding_provider,
        is_test_embedding=mem.is_test_embedding,
        is_pinned=mem.is_pinned,
        created_at=mem.created_at,
        updated_at=mem.updated_at,
    )


def get_capabilities(
    db: Session,
    *,
    embedding_provider: EmbeddingProvider | None = None,
) -> EmbeddingCapabilitiesRead:
    """Return honest status of embedding configuration and PostgreSQL pgvector support."""
    settings = get_settings()
    provider = embedding_provider or _build_default_embedding_provider()
    probe = provider.embed_texts([]) if not isinstance(provider, NullEmbeddingProvider) else provider.embed_texts([])
    vector_cap = inspect_pgvector_capability(db)
    return EmbeddingCapabilitiesRead(
        embedding_provider=probe.provider,
        configured_embedding_provider=settings.embedding_provider,
        embedding_model=probe.model_name,
        embedding_dimensions=probe.dimensions,
        semantic_available=probe.semantic_available,
        is_test_embedding=probe.is_test_embedding,
        embedding_notice=probe.notice,
        max_file_bytes=settings.rag_max_file_bytes,
        database_vector_indexing_available=False,
        vector_backend=vector_cap,
    )


def ingest_document(
    db: Session,
    *,
    owner_id: uuid.UUID,
    file_name: str,
    raw_bytes: bytes,
    mime_type: str | None = None,
    title: str | None = None,
    project_id: uuid.UUID | None = None,
    chunk_size: int | None = None,
    chunk_overlap: int | None = None,
    embedding_provider: EmbeddingProvider | None = None,
) -> KnowledgeDocumentDetailRead:
    """Extract, chunk, optionally embed, safely store, and persist an uploaded document."""
    _validate_owned_project_id(db, owner_id=owner_id, project_id=project_id)
    settings = get_settings()

    try:
        extraction = extract_document_content(
            file_name=file_name,
            raw_bytes=raw_bytes,
            title=title,
            max_bytes=settings.rag_max_file_bytes,
        )
        cfg = ChunkConfig(
            chunk_size=chunk_size or settings.rag_chunk_size,
            chunk_overlap=chunk_overlap if chunk_overlap is not None else settings.rag_chunk_overlap,
        )
        chunk_specs = chunk_document(extraction, config=cfg)
        if not chunk_specs:
            raise MemoryValidationError("Document produced zero indexable text chunks.")
    except ValueError as exc:
        raise MemoryValidationError(str(exc)) from exc

    provider = embedding_provider or _build_default_embedding_provider()
    warnings = list(extraction.warnings)
    try:
        embed_res = provider.embed_texts([c.content for c in chunk_specs])
    except EmbeddingProviderError as exc:
        logger.warning("Embedding provider failed during ingestion, storing lexical-only: %s", exc)
        warnings.append(f"Embedding API failed ({exc}); stored with lexical indexing only.")
        embed_res = NullEmbeddingProvider().embed_texts([])

    doc_id = uuid.uuid4()
    storage_root = _resolve_rag_storage_root()
    owner_dir = storage_root / str(owner_id) / str(doc_id)
    owner_dir.mkdir(parents=True, exist_ok=True)
    disk_path = (owner_dir / extraction.file_name).resolve()
    if owner_dir.resolve() not in disk_path.parents:
        raise MemoryValidationError("Unsafe storage path rejected.")

    try:
        disk_path.write_bytes(raw_bytes)
        rel_storage = str(disk_path.relative_to(storage_root))

        doc = KnowledgeDocument(
            id=doc_id,
            owner_id=owner_id,
            project_id=project_id,
            title=extraction.title,
            file_name=extraction.file_name,
            file_format=extraction.file_format,
            mime_type=mime_type[:120] if mime_type else None,
            storage_path=rel_storage,
            file_size_bytes=extraction.size_bytes,
            content_sha256=extraction.sha256_hex,
            page_count=extraction.page_count,
            chunk_count=len(chunk_specs),
            status=DocumentStatus.INDEXED,
            embedding_provider=embed_res.provider,
            embedding_model=embed_res.model_name,
            embedding_dimensions=embed_res.dimensions,
            is_test_embedding=embed_res.is_test_embedding,
            metadata_json={"warnings": warnings, "notice": embed_res.notice},
        )
        db.add(doc)

        vectors = embed_res.vectors
        for idx, spec in enumerate(chunk_specs):
            vec = vectors[idx] if vectors is not None and idx < len(vectors) else None
            db.add(
                DocumentChunk(
                    document_id=doc.id,
                    owner_id=owner_id,
                    project_id=project_id,
                    chunk_index=spec.chunk_index,
                    content=spec.content,
                    token_count=spec.token_count,
                    char_start=spec.char_start,
                    char_end=spec.char_end,
                    page_number=spec.page_number,
                    section_title=spec.section_title,
                    embedding_json=vec,
                    embedding_dimensions=len(vec) if vec else 0,
                    is_test_embedding=embed_res.is_test_embedding if vec else False,
                    metadata_json=spec.metadata,
                )
            )

        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        shutil.rmtree(owner_dir, ignore_errors=True)
        logger.exception("Database error persisting uploaded document")
        raise ServiceDatabaseError("Could not persist knowledge document to database.") from exc
    except Exception:
        db.rollback()
        shutil.rmtree(owner_dir, ignore_errors=True)
        raise

    reloaded = get_owned_document_or_raise(
        db,
        document_id=doc.id,
        owner_id=owner_id,
        load_chunks=True,
    )
    return _serialize_doc_detail(reloaded)


def list_documents(
    db: Session,
    *,
    owner_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    status: DocumentStatus | None = None,
    limit: int = 20,
    offset: int = 0,
) -> KnowledgeDocumentListResponse:
    """List knowledge documents strictly owned by the authenticated user."""
    if project_id is not None:
        _validate_owned_project_id(db, owner_id=owner_id, project_id=project_id)

    filters = [KnowledgeDocument.owner_id == owner_id]
    if project_id is not None:
        filters.append(KnowledgeDocument.project_id == project_id)
    if status is not None:
        filters.append(KnowledgeDocument.status == status)

    total = db.scalar(select(func.count(KnowledgeDocument.id)).where(*filters)) or 0
    rows = list(
        db.scalars(
            select(KnowledgeDocument)
            .where(*filters)
            .order_by(KnowledgeDocument.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return KnowledgeDocumentListResponse(
        items=[_serialize_doc_summary(doc) for doc in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


def get_document_detail(
    db: Session,
    *,
    document_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> KnowledgeDocumentDetailRead:
    """Return full details and chunks for one owned document."""
    doc = get_owned_document_or_raise(
        db,
        document_id=document_id,
        owner_id=owner_id,
        load_chunks=True,
    )
    return _serialize_doc_detail(doc)


def delete_document(
    db: Session,
    *,
    document_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> DocumentDeleteResponse:
    """Delete an owned document, cascade chunks, and remove stored file cleanly."""
    doc = get_owned_document_or_raise(
        db,
        document_id=document_id,
        owner_id=owner_id,
        load_chunks=False,
    )
    chunks_removed = doc.chunk_count
    storage_rel = doc.storage_path
    try:
        db.delete(doc)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Database error deleting document '%s'", document_id)
        raise ServiceDatabaseError("Could not delete knowledge document.") from exc

    file_removed = False
    if storage_rel:
        storage_root = _resolve_rag_storage_root()
        target = (storage_root / storage_rel).resolve()
        if storage_root in target.parents and target.exists():
            parent_dir = target.parent
            target.unlink(missing_ok=True)
            file_removed = True
            if parent_dir.exists() and parent_dir != storage_root and not any(parent_dir.iterdir()):
                parent_dir.rmdir()

    return DocumentDeleteResponse(
        deleted_id=document_id,
        chunks_removed=chunks_removed,
        file_removed=file_removed,
        message=f"Deleted knowledge document and {chunks_removed} indexed chunk(s).",
    )


def _score_items(
    *,
    query: str,
    query_vector: list[float] | None,
    query_is_test: bool,
    query_semantic: bool,
    item_vector: list[float] | None,
    item_is_test: bool,
    item_text: str,
) -> tuple[float, RetrievalModeLiteral]:
    """Combine vector cosine similarity and lexical score without falsifying provenance."""
    lex = lexical_relevance_score(query, item_text)
    if (
        query_vector is not None
        and item_vector is not None
        and len(query_vector) == len(item_vector)
    ):
        cos = cosine_similarity(query_vector, item_vector)
        combined = round(min(1.0, cos * 0.72 + lex * 0.28), 4)
        if query_is_test or item_is_test:
            return combined, "test_deterministic"
        if query_semantic:
            return combined, "hybrid" if lex > 0 else "semantic"
    return lex, "lexical_fallback"


def retrieve_rag_context(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: RAGRetrieveRequest,
    embedding_provider: EmbeddingProvider | None = None,
) -> RAGContextPacket:
    """Retrieve strictly user/project-scoped knowledge chunks and long-term memories."""
    if payload.project_id is not None:
        _validate_owned_project_id(db, owner_id=owner_id, project_id=payload.project_id)

    provider = embedding_provider or _build_default_embedding_provider()
    query_vector: list[float] | None = None
    query_is_test = False
    query_semantic = False
    provider_notice: str | None = None

    if not isinstance(provider, NullEmbeddingProvider):
        try:
            q_res = provider.embed_texts([payload.query])
            if q_res.vectors:
                query_vector = q_res.vectors[0]
            query_is_test = q_res.is_test_embedding
            query_semantic = q_res.semantic_available
            provider_notice = q_res.notice
        except EmbeddingProviderError as exc:
            logger.warning("Query embedding failed, falling back to lexical search: %s", exc)
            provider_notice = f"Embedding API unavailable ({exc}); using lexical fallback."
    else:
        provider_notice = provider.embed_texts([]).notice

    chunk_stmt = (
        select(DocumentChunk, KnowledgeDocument)
        .join(KnowledgeDocument, DocumentChunk.document_id == KnowledgeDocument.id)
        .where(
            DocumentChunk.owner_id == owner_id,
            KnowledgeDocument.status == DocumentStatus.INDEXED,
        )
    )
    if payload.project_id is not None and payload.strict_project_scope:
        chunk_stmt = chunk_stmt.where(DocumentChunk.project_id == payload.project_id)
    elif payload.project_id is not None:
        chunk_stmt = chunk_stmt.where(
            or_(
                DocumentChunk.project_id == payload.project_id,
                DocumentChunk.project_id.is_(None),
            )
        )

    chunk_rows = list(db.execute(chunk_stmt).all())
    scored_chunks: list[RetrievedChunk] = []
    modes_used: set[RetrievalModeLiteral] = set()

    for ch, doc in chunk_rows:
        score, mode = _score_items(
            query=payload.query,
            query_vector=query_vector,
            query_is_test=query_is_test,
            query_semantic=query_semantic,
            item_vector=ch.embedding_json,
            item_is_test=ch.is_test_embedding,
            item_text=f"{doc.title} {ch.section_title or ''} {ch.content}",
        )
        # Do not return zero-relevance chunks unless vector similarity actually matched (> 0.05)
        if score <= 0.05:
            continue
        modes_used.add(mode)
        scored_chunks.append(
            RetrievedChunk(
                chunk_id=str(ch.id),
                document_id=str(doc.id),
                document_title=doc.title,
                file_name=doc.file_name,
                chunk_index=ch.chunk_index,
                page_number=ch.page_number,
                section_title=ch.section_title,
                snippet=ch.content,
                score=score,
                retrieval_mode=mode,
                is_test_embedding=ch.is_test_embedding,
                project_id=str(ch.project_id) if ch.project_id else None,
            )
        )

    scored_chunks.sort(key=lambda c: (-c.score, c.chunk_index))
    top_chunks = scored_chunks[: payload.top_k]

    top_memories: list[RetrievedMemory] = []
    if payload.include_memories:
        mem_packet = search_memories(
            db,
            owner_id=owner_id,
            payload=MemorySearchRequest(
                query=payload.query,
                project_id=payload.project_id,
                top_k=payload.top_k,
                strict_project_scope=payload.strict_project_scope,
            ),
            embedding_provider=provider,
        )
        top_memories = mem_packet.items
        if mem_packet.retrieval_mode != "none":
            modes_used.add(mem_packet.retrieval_mode)

    citations = build_citations_from_chunks(top_chunks)
    if "hybrid" in modes_used:
        overall_mode: RetrievalModeLiteral = "hybrid"
    elif "semantic" in modes_used:
        overall_mode = "semantic"
    elif "test_deterministic" in modes_used:
        overall_mode = "test_deterministic"
    elif "lexical_fallback" in modes_used:
        overall_mode = "lexical_fallback"
    else:
        overall_mode = "none"

    notice = provider_notice
    if not top_chunks and not top_memories:
        notice = (
            "No matching workspace knowledge chunks or memories were found for this query."
            + (f" ({provider_notice})" if provider_notice else "")
        )

    return RAGContextPacket(
        query=payload.query,
        chunks=top_chunks,
        memories=top_memories,
        citations=citations,
        semantic_available=query_semantic,
        retrieval_mode=overall_mode,
        notice=notice,
    )


def create_memory(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: AgentMemoryCreate,
    embedding_provider: EmbeddingProvider | None = None,
) -> AgentMemoryRead:
    """Create a secret-free user/project/workflow long-term memory record."""
    if payload.scope == MemoryScope.PROJECT and payload.project_id is None:
        raise MemoryValidationError("PROJECT-scoped memories require a valid project_id.")
    if payload.project_id is not None:
        _validate_owned_project_id(db, owner_id=owner_id, project_id=payload.project_id)

    for field_text in (payload.title, payload.content):
        secret_kind = detect_sensitive_secret(field_text)
        if secret_kind is not None:
            raise MemoryValidationError(
                f"Rejected memory entry because it appears to contain sensitive credential material ({secret_kind})."
            )

    provider = embedding_provider or _build_default_embedding_provider()
    embed_vec: list[float] | None = None
    embed_prov = "none"
    is_test = False
    if not isinstance(provider, NullEmbeddingProvider):
        try:
            res = provider.embed_texts([f"{payload.title}\n{payload.content}"])
            embed_vec = res.vectors[0] if res.vectors else None
            embed_prov = res.provider
            is_test = res.is_test_embedding
        except EmbeddingProviderError as exc:
            logger.warning("Embedding failed during memory creation: %s", exc)

    clean_tags = list(dict.fromkeys(t.strip() for t in payload.tags if t.strip()))
    mem = AgentMemory(
        owner_id=owner_id,
        project_id=payload.project_id,
        scope=payload.scope,
        category=payload.category.lower(),
        title=payload.title,
        content=payload.content,
        source_type=payload.source_type,
        source_id=payload.source_id,
        tags_json=clean_tags,
        embedding_json=embed_vec,
        embedding_provider=embed_prov,
        is_test_embedding=is_test if embed_vec else False,
        is_pinned=payload.is_pinned,
    )
    try:
        db.add(mem)
        db.commit()
        db.refresh(mem)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Database error creating memory")
        raise ServiceDatabaseError("Could not persist memory entry.") from exc
    return _serialize_memory(mem)


def list_memories(
    db: Session,
    *,
    owner_id: uuid.UUID,
    project_id: uuid.UUID | None = None,
    scope: MemoryScope | None = None,
    category: str | None = None,
    pinned_only: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> AgentMemoryListResponse:
    """List long-term memories owned by the authenticated user."""
    if project_id is not None:
        _validate_owned_project_id(db, owner_id=owner_id, project_id=project_id)

    filters = [AgentMemory.owner_id == owner_id]
    if project_id is not None:
        filters.append(AgentMemory.project_id == project_id)
    if scope is not None:
        filters.append(AgentMemory.scope == scope)
    if category:
        filters.append(AgentMemory.category == category.strip().lower())
    if pinned_only:
        filters.append(AgentMemory.is_pinned.is_(True))

    total = db.scalar(select(func.count(AgentMemory.id)).where(*filters)) or 0
    rows = list(
        db.scalars(
            select(AgentMemory)
            .where(*filters)
            .order_by(AgentMemory.is_pinned.desc(), AgentMemory.updated_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    return AgentMemoryListResponse(
        items=[_serialize_memory(m) for m in rows],
        total=int(total),
        limit=limit,
        offset=offset,
    )


def update_memory(
    db: Session,
    *,
    memory_id: uuid.UUID,
    owner_id: uuid.UUID,
    payload: AgentMemoryUpdate,
    embedding_provider: EmbeddingProvider | None = None,
) -> AgentMemoryRead:
    """Update an owned long-term memory entry with secret filtering and re-embedding."""
    mem = get_owned_memory_or_raise(db, memory_id=memory_id, owner_id=owner_id)
    fields = payload.model_fields_set

    if "project_id" in fields and payload.project_id is not None:
        _validate_owned_project_id(db, owner_id=owner_id, project_id=payload.project_id)

    next_scope = payload.scope if payload.scope is not None else mem.scope
    next_project_id = payload.project_id if "project_id" in fields else mem.project_id
    if next_scope == MemoryScope.PROJECT and next_project_id is None:
        raise MemoryValidationError("PROJECT-scoped memories require a valid project_id.")

    if payload.title is not None:
        if detect_sensitive_secret(payload.title):
            raise MemoryValidationError("Rejected memory title containing credential material.")
        mem.title = payload.title.strip()
    if payload.content is not None:
        if detect_sensitive_secret(payload.content):
            raise MemoryValidationError("Rejected memory content containing credential material.")
        mem.content = payload.content.strip()
    if payload.scope is not None:
        mem.scope = payload.scope
    if "project_id" in fields:
        mem.project_id = payload.project_id
    if payload.category is not None:
        mem.category = payload.category.strip().lower()
    if payload.tags is not None:
        mem.tags_json = list(dict.fromkeys(t.strip() for t in payload.tags if t.strip()))
    if payload.is_pinned is not None:
        mem.is_pinned = payload.is_pinned

    if payload.title is not None or payload.content is not None:
        provider = embedding_provider or _build_default_embedding_provider()
        if not isinstance(provider, NullEmbeddingProvider):
            try:
                res = provider.embed_texts([f"{mem.title}\n{mem.content}"])
                mem.embedding_json = res.vectors[0] if res.vectors else None
                mem.embedding_provider = res.provider
                mem.is_test_embedding = res.is_test_embedding if mem.embedding_json else False
            except EmbeddingProviderError:
                mem.embedding_json = None
                mem.embedding_provider = "none"
                mem.is_test_embedding = False

    try:
        db.commit()
        db.refresh(mem)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Database error updating memory '%s'", memory_id)
        raise ServiceDatabaseError("Could not update memory entry.") from exc

    return _serialize_memory(mem)


def delete_memory(
    db: Session,
    *,
    memory_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> MemoryDeleteResponse:
    """Delete an owned long-term memory entry."""
    mem = get_owned_memory_or_raise(db, memory_id=memory_id, owner_id=owner_id)
    try:
        db.delete(mem)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.exception("Database error deleting memory '%s'", memory_id)
        raise ServiceDatabaseError("Could not delete memory entry.") from exc
    return MemoryDeleteResponse(
        deleted_id=memory_id,
        message="Memory entry deleted successfully.",
    )


def search_memories(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: MemorySearchRequest,
    embedding_provider: EmbeddingProvider | None = None,
) -> MemorySearchResponse:
    """Search long-term memories with strict owner and project isolation."""
    if payload.project_id is not None:
        _validate_owned_project_id(db, owner_id=owner_id, project_id=payload.project_id)

    filters = [AgentMemory.owner_id == owner_id]
    if payload.scope is not None:
        filters.append(AgentMemory.scope == payload.scope)
    if payload.project_id is not None and payload.strict_project_scope:
        filters.append(AgentMemory.project_id == payload.project_id)
    elif payload.project_id is not None:
        filters.append(
            or_(
                AgentMemory.project_id == payload.project_id,
                AgentMemory.project_id.is_(None),
            )
        )

    rows = list(db.scalars(select(AgentMemory).where(*filters)).all())
    provider = embedding_provider or _build_default_embedding_provider()
    query_vec: list[float] | None = None
    query_is_test = False
    query_semantic = False
    notice: str | None = None

    if not isinstance(provider, NullEmbeddingProvider):
        try:
            q_res = provider.embed_texts([payload.query])
            if q_res.vectors:
                query_vec = q_res.vectors[0]
            query_is_test = q_res.is_test_embedding
            query_semantic = q_res.semantic_available
            notice = q_res.notice
        except EmbeddingProviderError as exc:
            notice = f"Embedding API unavailable ({exc}); using lexical fallback."
    else:
        notice = provider.embed_texts([]).notice

    scored: list[RetrievedMemory] = []
    modes: set[RetrievalModeLiteral] = set()
    for mem in rows:
        tag_text = " ".join(mem.tags_json or [])
        score, mode = _score_items(
            query=payload.query,
            query_vector=query_vec,
            query_is_test=query_is_test,
            query_semantic=query_semantic,
            item_vector=mem.embedding_json,
            item_is_test=mem.is_test_embedding,
            item_text=f"{mem.title} {mem.category} {tag_text} {mem.content}",
        )
        if score <= 0.05 and not mem.is_pinned:
            continue
        effective_score = max(score, 0.25 if mem.is_pinned else score)
        modes.add(mode)
        scored.append(
            RetrievedMemory(
                memory_id=str(mem.id),
                title=mem.title,
                content=mem.content,
                scope=mem.scope.value,  # type: ignore[arg-type]
                category=mem.category,
                project_id=str(mem.project_id) if mem.project_id else None,
                score=round(min(1.0, effective_score), 4),
                is_pinned=mem.is_pinned,
                retrieval_mode=mode,
            )
        )

    scored.sort(key=lambda m: (-m.score, not m.is_pinned))
    top_items = scored[: payload.top_k]

    if "hybrid" in modes:
        overall_mode: RetrievalModeLiteral = "hybrid"
    elif "semantic" in modes:
        overall_mode = "semantic"
    elif "test_deterministic" in modes:
        overall_mode = "test_deterministic"
    elif "lexical_fallback" in modes:
        overall_mode = "lexical_fallback"
    else:
        overall_mode = "none"

    return MemorySearchResponse(
        query=payload.query,
        items=top_items,
        semantic_available=query_semantic,
        retrieval_mode=overall_mode,
        notice=notice,
    )


__all__ = [
    "MemoryValidationError",
    "create_memory",
    "delete_document",
    "delete_memory",
    "get_capabilities",
    "get_document_detail",
    "get_owned_document_or_raise",
    "get_owned_memory_or_raise",
    "ingest_document",
    "list_documents",
    "list_memories",
    "retrieve_rag_context",
    "search_memories",
    "update_memory",
]
