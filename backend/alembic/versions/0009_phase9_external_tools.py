"""Add Phase 9 external_tool_configs and external_tool_executions tables.

Revision ID: 0009_phase9_external_tools
Revises: 0008_phase8_rag_memory
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0009_phase9_external_tools"
down_revision: Union[str, Sequence[str], None] = "0008_phase8_rag_memory"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Phase 9 external tool configuration and audit execution tables."""
    op.create_table(
        "external_tool_configs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tool_id", sa.String(length=100), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_id", "tool_id", name="uq_external_tool_configs_owner_tool"),
    )
    op.create_index(
        "ix_external_tool_configs_owner_id",
        "external_tool_configs",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_tool_configs_tool_id",
        "external_tool_configs",
        ["tool_id"],
        unique=False,
    )

    op.create_table(
        "external_tool_executions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("workflow_run_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("tool_id", sa.String(length=100), nullable=False),
        sa.Column("tool_name", sa.String(length=150), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("permission_level", sa.String(length=32), nullable=False),
        sa.Column("requires_approval", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "AWAITING_APPROVAL",
                "RUNNING",
                "SUCCEEDED",
                "FAILED",
                "CANCELLED",
                "REJECTED",
                name="external_tool_execution_status",
                native_enum=False,
                length=24,
            ),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column(
            "requested_by_agent",
            sa.String(length=64),
            server_default=sa.text("'user'"),
            nullable=False,
        ),
        sa.Column("granted_permissions_json", sa.JSON(), nullable=False),
        sa.Column("arguments_json", sa.JSON(), nullable=False),
        sa.Column("output_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("is_live_data", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("attempts_made", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("duration_ms", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("approved_by_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("approval_decision", sa.String(length=32), nullable=True),
        sa.Column("approval_reason", sa.Text(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["approved_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_external_tool_executions_owner_id",
        "external_tool_executions",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_tool_executions_project_id",
        "external_tool_executions",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_tool_executions_workflow_run_id",
        "external_tool_executions",
        ["workflow_run_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_tool_executions_tool_id",
        "external_tool_executions",
        ["tool_id"],
        unique=False,
    )
    op.create_index(
        "ix_external_tool_executions_category",
        "external_tool_executions",
        ["category"],
        unique=False,
    )
    op.create_index(
        "ix_external_tool_executions_status",
        "external_tool_executions",
        ["status"],
        unique=False,
    )
    op.create_index(
        "ix_external_tool_executions_idempotency_key",
        "external_tool_executions",
        ["idempotency_key"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Phase 9 external tool configuration and audit execution tables."""
    op.drop_index("ix_external_tool_executions_idempotency_key", table_name="external_tool_executions")
    op.drop_index("ix_external_tool_executions_status", table_name="external_tool_executions")
    op.drop_index("ix_external_tool_executions_category", table_name="external_tool_executions")
    op.drop_index("ix_external_tool_executions_tool_id", table_name="external_tool_executions")
    op.drop_index("ix_external_tool_executions_workflow_run_id", table_name="external_tool_executions")
    op.drop_index("ix_external_tool_executions_project_id", table_name="external_tool_executions")
    op.drop_index("ix_external_tool_executions_owner_id", table_name="external_tool_executions")
    op.drop_table("external_tool_executions")

    op.drop_index("ix_external_tool_configs_tool_id", table_name="external_tool_configs")
    op.drop_index("ix_external_tool_configs_owner_id", table_name="external_tool_configs")
    op.drop_table("external_tool_configs")
