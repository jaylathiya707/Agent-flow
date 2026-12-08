"""Comprehensive tests for Phase 8 RAG Knowledge Base & Long-Term Agent Memory."""

from pathlib import Path
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.memory import (  # noqa: E402
    ChunkConfig,
    DeterministicTestEmbeddingProvider,
    DocumentIngestionError,
    NullEmbeddingProvider,
    OpenAICompatibleEmbeddingProvider,
    chunk_document,
    cosine_similarity,
    extract_document_content,
    inspect_pgvector_capability,
    lexical_relevance_score,
)
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.memory import DocumentChunk, KnowledgeDocument  # noqa: E402
from app.models.project import Project  # noqa: E402
from app.schemas.memory import AgentMemoryCreate, RAGRetrieveRequest  # noqa: E402
from app.services import memory_service  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


@pytest.fixture
def isolated_rag_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Apply migrations through 0008 on isolated SQLite DB and temp RAG directory."""
    db_file = tmp_path / "phase8_rag.db"
    rag_dir = tmp_path / "rag_storage"
    exec_dir = tmp_path / "exec_ws"
    rag_dir.mkdir(parents=True, exist_ok=True)
    exec_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase8-test-secret-key-at-least-32-chars")
    monkeypatch.setenv(
        "AGENTFLOW_WORKFLOW_ENCRYPTION_KEY",
        "phase8-test-workflow-encryption-key-32ch",
    )
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.setenv("AGENTFLOW_EMBEDDING_PROVIDER", "none")
    monkeypatch.delenv("AGENTFLOW_LLM_API_KEY", raising=False)
    monkeypatch.delenv("AGENTFLOW_EMBEDDING_API_KEY", raising=False)
    monkeypatch.setenv("AGENTFLOW_RAG_STORAGE_DIR", str(rag_dir))
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(exec_dir))
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return rag_dir


def _register_and_login(
    client: TestClient,
    *,
    email: str,
    full_name: str,
    password: str = "StrongPassword123!",
) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _build_minimal_text_pdf(text_line: str) -> bytes:
    """Construct a valid single-page PDF containing extractable text without external libs."""
    escaped = text_line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT\n/F1 12 Tf\n72 720 Td\n({escaped}) Tj\nET\n".encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(stream)} >>\nstream\n".encode("latin-1")
            + stream
            + b"endstream\nendobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        (
            f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(out)


def test_document_extraction_formats_and_validation_unit() -> None:
    """TXT, Markdown section parsing, PDF page extraction, and secret/format guards."""
    # Markdown sections + chunking overlap
    md_bytes = (
        "# Architecture\n"
        + ("FastAPI modular router design with SQLAlchemy transactions. " * 12)
        + "\n# Deployment\nUse Alembic migrations and PostgreSQL 18.\n"
    ).encode("utf-8")
    md_extract = extract_document_content(file_name="spec.md", raw_bytes=md_bytes)
    assert md_extract.file_format == "md"
    assert len(md_extract.pages) == 2
    assert md_extract.pages[0].section_title == "Architecture"
    assert md_extract.pages[1].section_title == "Deployment"

    chunks = chunk_document(md_extract, config=ChunkConfig(chunk_size=260, chunk_overlap=50))
    assert len(chunks) >= 3
    assert [c.chunk_index for c in chunks] == list(range(len(chunks)))
    assert chunks[0].section_title == "Architecture"
    assert chunks[-1].section_title == "Deployment"

    # Real PDF text extraction via pypdf
    pdf_bytes = _build_minimal_text_pdf("AgentFlow Phase 8 PDF Vector Retrieval Spec")
    pdf_extract = extract_document_content(file_name="rag_spec.pdf", raw_bytes=pdf_bytes)
    assert pdf_extract.file_format == "pdf"
    assert pdf_extract.page_count == 1
    assert "AgentFlow Phase 8 PDF Vector Retrieval Spec" in pdf_extract.raw_text

    # Reject unsupported extensions, empty bytes, and secret material
    with pytest.raises(DocumentIngestionError, match="Unsupported document extension"):
        extract_document_content(file_name="malware.exe", raw_bytes=b"hello")
    with pytest.raises(DocumentIngestionError, match="empty"):
        extract_document_content(file_name="empty.txt", raw_bytes=b"")
    with pytest.raises(DocumentIngestionError, match="sensitive credential material"):
        extract_document_content(
            file_name="secrets.txt",
            raw_bytes=b"OPENAI_KEY=sk-proj1234567890abcdef1234567890",
        )


def test_embedding_providers_honesty_and_cosine_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    """Null provider stays lexical; Test provider flags is_test_embedding; OpenAI provider calls API."""
    null_provider = NullEmbeddingProvider()
    null_res = null_provider.embed_texts(["agentflow memory"])
    assert null_res.vectors is None
    assert null_res.semantic_available is False
    assert null_res.is_test_embedding is False
    assert "lexical fallback" in (null_res.notice or "").lower()

    test_provider = DeterministicTestEmbeddingProvider(dimensions=16)
    test_res = test_provider.embed_texts(["FastAPI database", "FastAPI database", "React CSS"])
    assert test_res.vectors is not None
    assert len(test_res.vectors) == 3
    assert test_res.is_test_embedding is True
    assert test_res.semantic_available is False  # Never claim deterministic test hash is semantic
    assert cosine_similarity(test_res.vectors[0], test_res.vectors[1]) > 0.99
    assert lexical_relevance_score("FastAPI database", "FastAPI database schema") > 0.7

    # Mock OpenAI-compatible HTTP transport
    def _mock_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/embeddings")
        assert request.headers["Authorization"] == "Bearer test-real-key"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"index": 0, "embedding": [0.8, 0.6, 0.0]},
                    {"index": 1, "embedding": [0.0, 0.0, 1.0]},
                ]
            },
        )

    real_client = httpx.Client(transport=httpx.MockTransport(_mock_handler))
    monkeypatch.setattr(httpx, "Client", lambda **_kwargs: real_client)

    oa_provider = OpenAICompatibleEmbeddingProvider(
        api_key="test-real-key",
        model_name="text-embedding-3-small",
        dimensions=3,
    )
    oa_res = oa_provider.embed_texts(["alpha", "beta"])
    assert oa_res.semantic_available is True
    assert oa_res.is_test_embedding is False
    assert oa_res.vectors == [[0.8, 0.6, 0.0], [0.0, 0.0, 1.0]]


def test_phase8_api_rag_isolation_memory_and_agent_integration(
    isolated_rag_env: Path,
) -> None:
    """End-to-end API tests: docs, PDF/MD, RAG search, memory CRUD, isolation, delete, and agents."""
    rag_dir = isolated_rag_env
    client = TestClient(app)

    headers_a = _register_and_login(
        client,
        email="phase8_a@example.com",
        full_name="Phase Eight User A",
    )
    headers_b = _register_and_login(
        client,
        email="phase8_b@example.com",
        full_name="Phase Eight User B",
    )

    # Capabilities endpoint reports honest lexical fallback when no embedding API key configured
    cap_resp = client.get("/api/memory/capabilities", headers=headers_a)
    assert cap_resp.status_code == 200
    caps = cap_resp.json()
    assert caps["semantic_available"] is False
    assert caps["vector_backend"]["storage_mode"] == "json_cosine"

    # Create two projects owned by User A to test project isolation
    proj1 = client.post(
        "/api/projects",
        headers=headers_a,
        json={"name": "Alpha Billing Service", "description": "Billing API"},
    ).json()
    proj2 = client.post(
        "/api/projects",
        headers=headers_a,
        json={"name": "Beta Analytics", "description": "Analytics Engine"},
    ).json()

    # Upload Markdown document scoped to Project 1
    up_md = client.post(
        "/api/memory/documents",
        headers=headers_a,
        data={"title": "Alpha Architecture Guide", "project_id": proj1["id"]},
        files={
            "file": (
                "alpha_arch.md",
                b"# Payment Rules\nStripe idempotency keys must use UUIDv4.\n# Queueing\nUse Redis DLQ.",
                "text/markdown",
            )
        },
    )
    assert up_md.status_code == 201
    doc_alpha = up_md.json()
    assert doc_alpha["status"] == "INDEXED"
    assert doc_alpha["chunk_count"] >= 2
    assert len(doc_alpha["chunks"]) == doc_alpha["chunk_count"]

    # Upload PDF document scoped to Project 2
    pdf_bytes = _build_minimal_text_pdf("Beta ClickHouse columnar telemetry ingestion pipeline")
    up_pdf = client.post(
        "/api/memory/documents",
        headers=headers_a,
        data={"title": "Beta Telemetry PDF", "project_id": proj2["id"]},
        files={"file": ("telemetry.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_pdf.status_code == 201
    doc_beta = up_pdf.json()
    assert doc_beta["file_format"] == "pdf"
    assert doc_beta["page_count"] == 1

    # Unsupported upload fails cleanly with 422
    bad_up = client.post(
        "/api/memory/documents",
        headers=headers_a,
        files={"file": ("bad.exe", b"binary", "application/octet-stream")},
    )
    assert bad_up.status_code == 422

    # User B cannot list, read, or delete User A's documents
    list_b = client.get("/api/memory/documents", headers=headers_b)
    assert list_b.status_code == 200
    assert list_b.json()["total"] == 0

    forbid_detail = client.get(f"/api/memory/documents/{doc_alpha['id']}", headers=headers_b)
    assert forbid_detail.status_code == 403

    forbid_delete = client.delete(f"/api/memory/documents/{doc_alpha['id']}", headers=headers_b)
    assert forbid_delete.status_code == 403

    # Strict project isolation during RAG retrieval: query for ClickHouse inside Project 1 returns NO Beta chunks
    leak_check = client.post(
        "/api/memory/retrieve",
        headers=headers_a,
        json={
            "query": "ClickHouse telemetry ingestion",
            "project_id": proj1["id"],
            "strict_project_scope": True,
        },
    )
    assert leak_check.status_code == 200
    assert leak_check.json()["chunks"] == []

    # Retrieve inside Project 1 for Stripe idempotency returns verified Alpha citations
    hit_alpha = client.post(
        "/api/memory/retrieve",
        headers=headers_a,
        json={
            "query": "Stripe idempotency UUIDv4",
            "project_id": proj1["id"],
            "strict_project_scope": True,
        },
    )
    assert hit_alpha.status_code == 200
    rag_payload = hit_alpha.json()
    assert rag_payload["retrieval_mode"] == "lexical_fallback"
    assert len(rag_payload["chunks"]) >= 1
    assert rag_payload["citations"][0]["document_id"] == doc_alpha["id"]
    assert rag_payload["citations"][0]["file_name"] == "alpha_arch.md"

    # Unrelated query returns empty results cleanly with honest notice
    miss_resp = client.post(
        "/api/memory/retrieve",
        headers=headers_a,
        json={"query": "quantum submarine superconductivity"},
    )
    assert miss_resp.status_code == 200
    assert miss_resp.json()["chunks"] == []
    assert "no matching" in miss_resp.json()["notice"].lower()

    # Long-term memory CRUD + secret rejection + project isolation
    secret_mem = client.post(
        "/api/memory/memories",
        headers=headers_a,
        json={
            "title": "Leaked Credential",
            "content": "jwt_secret_key=super_secret_leaked_token_123456",
            "scope": "USER",
            "category": "security",
        },
    )
    assert secret_mem.status_code == 422

    mem_proj_missing_id = client.post(
        "/api/memory/memories",
        headers=headers_a,
        json={
            "title": "Missing Project",
            "content": "Requires project scope ID.",
            "scope": "PROJECT",
            "category": "architecture",
        },
    )
    assert mem_proj_missing_id.status_code == 422

    mem_create = client.post(
        "/api/memory/memories",
        headers=headers_a,
        json={
            "title": "Billing Idempotency Convention",
            "content": "All billing endpoints require idempotency keys and audit logging.",
            "scope": "PROJECT",
            "project_id": proj1["id"],
            "category": "architecture",
            "tags": ["billing", "idempotency"],
            "is_pinned": True,
        },
    )
    assert mem_create.status_code == 201
    mem_a = mem_create.json()

    # Update & search memory
    patch_mem = client.patch(
        f"/api/memory/memories/{mem_a['id']}",
        headers=headers_a,
        json={"content": "All Stripe billing endpoints require UUIDv4 idempotency keys."},
    )
    assert patch_mem.status_code == 200
    assert "UUIDv4" in patch_mem.json()["content"]

    mem_search_a = client.post(
        "/api/memory/memories/search",
        headers=headers_a,
        json={"query": "Stripe idempotency", "project_id": proj1["id"]},
    )
    assert mem_search_a.status_code == 200
    assert len(mem_search_a.json()["items"]) == 1

    # User B cannot access or search User A's memories
    mem_forbid = client.delete(f"/api/memory/memories/{mem_a['id']}", headers=headers_b)
    assert mem_forbid.status_code == 403
    mem_search_b = client.post(
        "/api/memory/memories/search",
        headers=headers_b,
        json={"query": "Stripe idempotency"},
    )
    assert mem_search_b.json()["items"] == []

    # Integrate RAG + Memory into Research Agent and Planner Agent
    research_resp = client.post(
        "/api/research/generate",
        headers=headers_a,
        json={
            "goal": "Design Stripe billing service with idempotency architecture",
            "project_id": proj1["id"],
            "use_rag": True,
        },
    )
    assert research_resp.status_code == 201
    research_data = research_resp.json()
    joined_hints = " ".join(research_data["planner_hints"])
    assert "Alpha Architecture Guide" in joined_hints or "Billing Idempotency Convention" in joined_hints

    planner_resp = client.post(
        "/api/planner/generate",
        headers=headers_a,
        json={
            "goal": "Implement Stripe billing service with idempotency keys",
            "project_id": proj1["id"],
            "max_tasks": 5,
            "use_rag": True,
        },
    )
    assert planner_resp.status_code == 201
    plan_data = planner_resp.json()
    assert len(plan_data["tasks"]) == 5
    assert "retrieved workspace knowledge" in plan_data["plan_summary"].lower()

    # Integrate RAG + Workflow completion memory with LangGraph Orchestration
    wf_start = client.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": "Build Stripe billing microservice with idempotency safeguards",
            "max_tasks": 4,
            "project_id": proj1["id"],
            "use_rag": True,
            "save_workflow_memory": True,
        },
    )
    assert wf_start.status_code == 201
    wf_id = wf_start.json()["id"]
    wf_app = client.post(
        f"/api/orchestration/{wf_id}/approve",
        headers=headers_a,
        json={"resume_immediately": True},
    )
    assert wf_app.status_code == 200
    assert wf_app.json()["workflow_status"] == "COMPLETED"

    # Verify WORKFLOW memory was captured after completion
    mem_list_after_wf = client.get(
        "/api/memory/memories",
        headers=headers_a,
        params={"scope": "WORKFLOW"},
    )
    assert mem_list_after_wf.status_code == 200
    assert mem_list_after_wf.json()["total"] >= 1
    assert mem_list_after_wf.json()["items"][0]["source_type"] == "workflow"

    # Delete document & confirm DB chunks + file on disk are removed
    uploaded_files_before = list(rag_dir.rglob("alpha_arch.md"))
    assert len(uploaded_files_before) == 1

    del_doc = client.delete(f"/api/memory/documents/{doc_alpha['id']}", headers=headers_a)
    assert del_doc.status_code == 200
    assert del_doc.json()["chunks_removed"] == doc_alpha["chunk_count"]
    assert del_doc.json()["file_removed"] is True
    assert list(rag_dir.rglob("alpha_arch.md")) == []

    with get_session_factory()() as db:
        remaining_chunks = db.scalars(
            select(DocumentChunk).where(DocumentChunk.document_id == uuid.UUID(doc_alpha["id"]))
        ).all()
        assert remaining_chunks == []

    # Delete memory entry cleanly
    del_mem = client.delete(f"/api/memory/memories/{mem_a['id']}", headers=headers_a)
    assert del_mem.status_code == 200


def test_deterministic_test_vector_retrieval_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify vector storage & cosine ranking in SQLAlchemy using explicit test embeddings."""
    from alembic import command
    from alembic.config import Config
    from app.models.user import User
    from app.core.security import hash_password

    db_file = tmp_path / "phase8_vec.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("AGENTFLOW_RAG_STORAGE_DIR", str(tmp_path / "rag_docs"))
    get_settings.cache_clear()
    reset_db_state()

    backend_dir = Path(__file__).resolve().parents[2] / "backend"
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    provider = DeterministicTestEmbeddingProvider(dimensions=32)
    with get_session_factory()() as db:
        cap = inspect_pgvector_capability(db)
        assert cap.dialect == "sqlite"
        assert cap.storage_mode == "json_cosine"

        user = User(
            email="vec_owner@example.com",
            full_name="Vector Owner",
            password_hash=hash_password("StrongPass123!"),
        )
        db.add(user)
        db.flush()
        proj = Project(owner_id=user.id, name="Vector Project")
        db.add(proj)
        db.commit()

        doc = memory_service.ingest_document(
            db,
            owner_id=user.id,
            file_name="redis.txt",
            raw_bytes=b"Redis Streams consumer groups and Redis DLQ retry queues.",
            project_id=proj.id,
            embedding_provider=provider,
        )
        assert doc.is_test_embedding is True
        assert doc.embedding_dimensions == 32
        assert doc.chunks[0].has_embedding is True

        mem = memory_service.create_memory(
            db,
            owner_id=user.id,
            payload=AgentMemoryCreate(
                title="Redis Queue Pattern",
                content="Use consumer groups for resilient retries.",
                scope="PROJECT",
                project_id=proj.id,
                category="infra",
            ),
            embedding_provider=provider,
        )
        assert mem.has_embedding is True
        assert mem.is_test_embedding is True

        packet = memory_service.retrieve_rag_context(
            db,
            owner_id=user.id,
            payload=RAGRetrieveRequest(
                query="Redis consumer groups",
                project_id=proj.id,
                top_k=3,
            ),
            embedding_provider=provider,
        )
        assert packet.retrieval_mode == "test_deterministic"
        assert packet.semantic_available is False
        assert len(packet.chunks) == 1
        assert len(packet.memories) == 1

    reset_db_state()
    command.downgrade(cfg, "0007_phase7_orchestration")
    reset_db_state()
    with get_session_factory()() as db:
        # Tables dropped cleanly on downgrade
        with pytest.raises(Exception):
            db.scalars(select(KnowledgeDocument)).all()
