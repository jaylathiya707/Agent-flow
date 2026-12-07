"""Add Phase 8 knowledge_documents, document_chunks, and agent_memories tables.

Revision ID: 0008_phase8_rag_memory
Revises: 0007_phase7_orchestration
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0008_phase8_rag_memory"
down_revision: Union[str, Sequence[str], None] = "0007_phase7_orchestration"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Phase 8 RAG document, chunk, and long-term memory tables."""
    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("file_name", sa.String(length=255), nullable=False),
        sa.Column("file_format", sa.String(length=16), nullable=False),
        sa.Column("mime_type", sa.String(length=120), nullable=True),
        sa.Column("storage_path", sa.String(length=500), nullable=True),
        sa.Column("file_size_bytes", sa.Integer(), nullable=False),
        sa.Column("content_sha256", sa.String(length=64), nullable=False),
        sa.Column("page_count", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("chunk_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "INDEXED",
                "FAILED",
                name="document_status",
                native_enum=False,
            ),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column(
            "embedding_provider",
            sa.String(length=64),
            server_default=sa.text("'none'"),
            nullable=False,
        ),
        sa.Column("embedding_model", sa.String(length=120), nullable=True),
        sa.Column(
            "embedding_dimensions",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "is_test_embedding",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_knowledge_documents_owner_id",
        "knowledge_documents",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        "ix_knowledge_documents_project_id",
        "knowledge_documents",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_knowledge_documents_status",
        "knowledge_documents",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_knowledge_documents_content_sha256",
        "knowledge_documents",
        ["content_sha256"],
        unique=False,
    )

    op.create_table(
        "document_chunks",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("document_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("char_start", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("char_end", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("section_title", sa.String(length=255), nullable=True),
        sa.Column("embedding_json", sa.JSON(), nullable=True),
        sa.Column(
            "embedding_dimensions",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "is_test_embedding",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["document_id"], ["knowledge_documents.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_document_chunks_document_id",
        "document_chunks",
        ["document_id"],
        unique=False,
    )
    op.create_index(
        "ix_document_chunks_owner_id",
        "document_chunks",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        "ix_document_chunks_project_id",
        "document_chunks",
        ["project_id"],
        unique=False,
    )

    op.create_table(
        "agent_memories",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "scope",
            sa.Enum(
                "USER",
                "PROJECT",
                "WORKFLOW",
                name="memory_scope",
                native_enum=False,
            ),
            server_default=sa.text("'USER'"),
            nullable=False,
        ),
        sa.Column(
            "category",
            sa.String(length=64),
            server_default=sa.text("'general'"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "source_type",
            sa.String(length=64),
            server_default=sa.text("'manual'"),
            nullable=False,
        ),
        sa.Column("source_id", sa.String(length=64), nullable=True),
        sa.Column("tags_json", sa.JSON(), nullable=False),
        sa.Column("embedding_json", sa.JSON(), nullable=True),
        sa.Column(
            "embedding_provider",
            sa.String(length=64),
            server_default=sa.text("'none'"),
            nullable=False,
        ),
        sa.Column(
            "is_test_embedding",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "is_pinned",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_memories_owner_id", "agent_memories", ["owner_id"], unique=False)
    op.create_index("ix_agent_memories_project_id", "agent_memories", ["project_id"], unique=False)
    op.create_index("ix_agent_memories_scope", "agent_memories", ["scope"], unique=False)
    op.create_index("ix_agent_memories_category", "agent_memories", ["category"], unique=False)


def downgrade() -> None:
    """Drop Phase 8 RAG and memory tables in reverse dependency order."""
    op.drop_index("ix_agent_memories_category", table_name="agent_memories")
    op.drop_index("ix_agent_memories_scope", table_name="agent_memories")
    op.drop_index("ix_agent_memories_project_id", table_name="agent_memories")
    op.drop_index("ix_agent_memories_owner_id", table_name="agent_memories")
    op.drop_table("agent_memories")

    op.drop_index("ix_document_chunks_project_id", table_name="document_chunks")
    op.drop_index("ix_document_chunks_owner_id", table_name="document_chunks")
    op.drop_index("ix_document_chunks_document_id", table_name="document_chunks")
    op.drop_table("document_chunks")

    op.drop_index("ix_knowledge_documents_content_sha256", table_name="knowledge_documents")
    op.drop_index("ix_knowledge_documents_status", table_name="knowledge_documents")
    op.drop_index("ix_knowledge_documents_project_id", table_name="knowledge_documents")
    op.drop_index("ix_knowledge_documents_owner_id", table_name="knowledge_documents")
    op.drop_table("knowledge_documents")
