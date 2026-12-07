"""Add Phase 6B execution_sessions, execution_task_attempts, execution_events, and tool_execution_records.

Revision ID: 0006_phase6b_execution_tables
Revises: 0005_phase6a_research_reports
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0006_phase6b_execution_tables"
down_revision: Union[str, Sequence[str], None] = "0005_phase6a_research_reports"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Phase 6B persistent execution tables."""
    op.create_table(
        "execution_sessions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("project_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("planning_session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("task_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "QUEUED",
                "RUNNING",
                "SUCCEEDED",
                "FAILED",
                "CANCELLED",
                "AWAITING_APPROVAL",
                name="execution_status",
                native_enum=False,
            ),
            server_default=sa.text("'QUEUED'"),
            nullable=False,
        ),
        sa.Column("granted_permissions_json", sa.JSON(), nullable=False),
        sa.Column(
            "human_approved",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "cancel_requested",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column("total_tasks", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("completed_tasks", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("task_specs_json", sa.JSON(), nullable=False),
        sa.Column("structured_output_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_execution_sessions_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["planning_session_id"],
            ["planning_sessions.id"],
            name=op.f("fk_execution_sessions_planning_session_id_planning_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
            name=op.f("fk_execution_sessions_project_id_projects"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("fk_execution_sessions_task_id_tasks"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_execution_sessions")),
    )
    op.create_index(
        op.f("ix_execution_sessions_owner_id"),
        "execution_sessions",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_execution_sessions_project_id"),
        "execution_sessions",
        ["project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_execution_sessions_planning_session_id"),
        "execution_sessions",
        ["planning_session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_execution_sessions_task_id"),
        "execution_sessions",
        ["task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_execution_sessions_status"),
        "execution_sessions",
        ["status"],
        unique=False,
    )

    op.create_table(
        "execution_task_attempts",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("execution_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("task_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("task_title", sa.String(length=200), nullable=False),
        sa.Column("attempt_number", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("execution_order", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "QUEUED",
                "RUNNING",
                "SUCCEEDED",
                "FAILED",
                "CANCELLED",
                "AWAITING_APPROVAL",
                name="execution_status",
                native_enum=False,
            ),
            server_default=sa.text("'QUEUED'"),
            nullable=False,
        ),
        sa.Column("tool_name", sa.String(length=100), nullable=True),
        sa.Column("tool_input_json", sa.JSON(), nullable=False),
        sa.Column("tool_output_json", sa.JSON(), nullable=False),
        sa.Column("structured_output_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["execution_sessions.id"],
            name=op.f("fk_execution_task_attempts_execution_id_execution_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["tasks.id"],
            name=op.f("fk_execution_task_attempts_task_id_tasks"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_execution_task_attempts")),
    )
    op.create_index(
        op.f("ix_execution_task_attempts_execution_id"),
        "execution_task_attempts",
        ["execution_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_execution_task_attempts_task_id"),
        "execution_task_attempts",
        ["task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_execution_task_attempts_status"),
        "execution_task_attempts",
        ["status"],
        unique=False,
    )

    op.create_table(
        "execution_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("execution_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("attempt_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("sequence_no", sa.Integer(), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["execution_task_attempts.id"],
            name=op.f("fk_execution_events_attempt_id_execution_task_attempts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["execution_sessions.id"],
            name=op.f("fk_execution_events_execution_id_execution_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_execution_events")),
    )
    op.create_index(
        op.f("ix_execution_events_execution_id"),
        "execution_events",
        ["execution_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_execution_events_attempt_id"),
        "execution_events",
        ["attempt_id"],
        unique=False,
    )

    op.create_table(
        "tool_execution_records",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("execution_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("attempt_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("tool_name", sa.String(length=100), nullable=False),
        sa.Column("permission", sa.String(length=32), nullable=False),
        sa.Column(
            "requires_approval",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "human_approved",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column(
            "success",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column("arguments_json", sa.JSON(), nullable=False),
        sa.Column("output_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["attempt_id"],
            ["execution_task_attempts.id"],
            name=op.f("fk_tool_execution_records_attempt_id_execution_task_attempts"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["execution_sessions.id"],
            name=op.f("fk_tool_execution_records_execution_id_execution_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_tool_execution_records_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tool_execution_records")),
    )
    op.create_index(
        op.f("ix_tool_execution_records_execution_id"),
        "tool_execution_records",
        ["execution_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tool_execution_records_attempt_id"),
        "tool_execution_records",
        ["attempt_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tool_execution_records_owner_id"),
        "tool_execution_records",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_tool_execution_records_tool_name"),
        "tool_execution_records",
        ["tool_name"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Phase 6B persistent execution tables."""
    op.drop_index(op.f("ix_tool_execution_records_tool_name"), table_name="tool_execution_records")
    op.drop_index(op.f("ix_tool_execution_records_owner_id"), table_name="tool_execution_records")
    op.drop_index(op.f("ix_tool_execution_records_attempt_id"), table_name="tool_execution_records")
    op.drop_index(op.f("ix_tool_execution_records_execution_id"), table_name="tool_execution_records")
    op.drop_table("tool_execution_records")

    op.drop_index(op.f("ix_execution_events_attempt_id"), table_name="execution_events")
    op.drop_index(op.f("ix_execution_events_execution_id"), table_name="execution_events")
    op.drop_table("execution_events")

    op.drop_index(op.f("ix_execution_task_attempts_status"), table_name="execution_task_attempts")
    op.drop_index(op.f("ix_execution_task_attempts_task_id"), table_name="execution_task_attempts")
    op.drop_index(op.f("ix_execution_task_attempts_execution_id"), table_name="execution_task_attempts")
    op.drop_table("execution_task_attempts")

    op.drop_index(op.f("ix_execution_sessions_status"), table_name="execution_sessions")
    op.drop_index(op.f("ix_execution_sessions_task_id"), table_name="execution_sessions")
    op.drop_index(op.f("ix_execution_sessions_planning_session_id"), table_name="execution_sessions")
    op.drop_index(op.f("ix_execution_sessions_project_id"), table_name="execution_sessions")
    op.drop_index(op.f("ix_execution_sessions_owner_id"), table_name="execution_sessions")
    op.drop_table("execution_sessions")
