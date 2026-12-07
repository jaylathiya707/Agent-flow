"""Add Phase 7 workflow_runs and workflow_checkpoints tables for LangGraph orchestration.

Revision ID: 0007_phase7_orchestration
Revises: 0006_phase6b_execution_tables
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0007_phase7_orchestration"
down_revision: Union[str, Sequence[str], None] = "0006_phase6b_execution_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Phase 7 workflow persistence and checkpoint tables."""
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("research_report_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("planning_session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("execution_session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("approved_project_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("original_goal", sa.Text(), nullable=False),
        sa.Column("constraints", sa.Text(), nullable=True),
        sa.Column("preferred_tech_stack", sa.String(length=255), nullable=True),
        sa.Column("max_tasks", sa.Integer(), server_default=sa.text("10"), nullable=False),
        sa.Column("granted_permissions_json", sa.JSON(), nullable=False),
        sa.Column("task_overrides_json", sa.JSON(), nullable=False),
        sa.Column(
            "current_stage",
            sa.String(length=64),
            server_default=sa.text("'INPUT_VALIDATION'"),
            nullable=False,
        ),
        sa.Column(
            "workflow_status",
            sa.Enum(
                "PENDING",
                "RUNNING",
                "AWAITING_APPROVAL",
                "APPROVED",
                "REJECTED",
                "COMPLETED",
                "FAILED",
                "CANCELLED",
                name="workflow_status",
                native_enum=False,
            ),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column(
            "human_approval_required",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.Column("approval_decision", sa.String(length=32), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column(
            "cancel_requested",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("max_retries", sa.Integer(), server_default=sa.text("2"), nullable=False),
        sa.Column("messages_json", sa.JSON(), nullable=False),
        sa.Column("errors_json", sa.JSON(), nullable=False),
        sa.Column("stage_history_json", sa.JSON(), nullable=False),
        sa.Column("research_summary_json", sa.JSON(), nullable=True),
        sa.Column("plan_summary_json", sa.JSON(), nullable=True),
        sa.Column("execution_summary_json", sa.JSON(), nullable=True),
        sa.Column("final_result_json", sa.JSON(), nullable=False),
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
            ["approved_project_id"],
            ["projects.id"],
            name=op.f("fk_workflow_runs_approved_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["execution_session_id"],
            ["execution_sessions.id"],
            name=op.f("fk_workflow_runs_execution_session_id_execution_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_workflow_runs_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["planning_session_id"],
            ["planning_sessions.id"],
            name=op.f("fk_workflow_runs_planning_session_id_planning_sessions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["research_report_id"],
            ["research_reports.id"],
            name=op.f("fk_workflow_runs_research_report_id_research_reports"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_runs")),
    )
    op.create_index(op.f("ix_workflow_runs_owner_id"), "workflow_runs", ["owner_id"], unique=False)
    op.create_index(
        op.f("ix_workflow_runs_research_report_id"),
        "workflow_runs",
        ["research_report_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_runs_planning_session_id"),
        "workflow_runs",
        ["planning_session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_runs_execution_session_id"),
        "workflow_runs",
        ["execution_session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_runs_approved_project_id"),
        "workflow_runs",
        ["approved_project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_runs_workflow_status"),
        "workflow_runs",
        ["workflow_status"],
        unique=False,
    )

    op.create_table(
        "workflow_checkpoints",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workflow_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("thread_id", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_ns", sa.String(length=128), nullable=False),
        sa.Column("checkpoint_id", sa.String(length=128), nullable=False),
        sa.Column("parent_checkpoint_id", sa.String(length=128), nullable=True),
        sa.Column("checkpoint_type", sa.String(length=64), nullable=False),
        sa.Column("checkpoint_b64", sa.Text(), nullable=False),
        sa.Column("metadata_type", sa.String(length=64), nullable=False),
        sa.Column("metadata_b64", sa.Text(), nullable=False),
        sa.Column("writes_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflow_runs.id"],
            name=op.f("fk_workflow_checkpoints_workflow_id_workflow_runs"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_checkpoints")),
        sa.UniqueConstraint(
            "thread_id",
            "checkpoint_ns",
            "checkpoint_id",
            name="uq_workflow_checkpoints_thread_ns_id",
        ),
    )
    op.create_index(
        op.f("ix_workflow_checkpoints_workflow_id"),
        "workflow_checkpoints",
        ["workflow_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_checkpoints_thread_id"),
        "workflow_checkpoints",
        ["thread_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_workflow_checkpoints_checkpoint_id"),
        "workflow_checkpoints",
        ["checkpoint_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Phase 7 workflow_checkpoints and workflow_runs tables."""
    op.drop_index(op.f("ix_workflow_checkpoints_checkpoint_id"), table_name="workflow_checkpoints")
    op.drop_index(op.f("ix_workflow_checkpoints_thread_id"), table_name="workflow_checkpoints")
    op.drop_index(op.f("ix_workflow_checkpoints_workflow_id"), table_name="workflow_checkpoints")
    op.drop_table("workflow_checkpoints")

    op.drop_index(op.f("ix_workflow_runs_workflow_status"), table_name="workflow_runs")
    op.drop_index(op.f("ix_workflow_runs_approved_project_id"), table_name="workflow_runs")
    op.drop_index(op.f("ix_workflow_runs_execution_session_id"), table_name="workflow_runs")
    op.drop_index(op.f("ix_workflow_runs_planning_session_id"), table_name="workflow_runs")
    op.drop_index(op.f("ix_workflow_runs_research_report_id"), table_name="workflow_runs")
    op.drop_index(op.f("ix_workflow_runs_owner_id"), table_name="workflow_runs")
    op.drop_table("workflow_runs")
