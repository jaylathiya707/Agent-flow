"""Add planning_sessions, planning_milestones, planning_tasks, and planning_task_dependencies.

Revision ID: 0004_phase5_planner_tables
Revises: 0003_phase4_auth_sessions
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0004_phase5_planner_tables"
down_revision: Union[str, Sequence[str], None] = "0003_phase4_auth_sessions"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create Phase 5 persistent planner tables."""
    op.create_table(
        "planning_sessions",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("approved_project_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("constraints", sa.Text(), nullable=True),
        sa.Column("preferred_tech_stack", sa.String(length=255), nullable=True),
        sa.Column("max_tasks", sa.Integer(), nullable=False),
        sa.Column("plan_title", sa.String(length=200), nullable=False),
        sa.Column("plan_summary", sa.Text(), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("goal_analysis_json", sa.JSON(), nullable=False),
        sa.Column("risks_json", sa.JSON(), nullable=False),
        sa.Column("assumptions_json", sa.JSON(), nullable=False),
        sa.Column("validation_warnings_json", sa.JSON(), nullable=False),
        sa.Column("generation_provider", sa.String(length=64), nullable=False),
        sa.Column("model_name", sa.String(length=120), nullable=True),
        sa.Column(
            "is_fallback",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("fallback_reason", sa.String(length=255), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "DRAFT",
                "APPROVED",
                "REJECTED",
                name="plan_status",
                native_enum=False,
            ),
            server_default=sa.text("'DRAFT'"),
            nullable=False,
        ),
        sa.Column(
            "validation_status",
            sa.Enum(
                "VALID",
                "REPAIRED",
                "INVALID",
                name="plan_validation_status",
                native_enum=False,
            ),
            server_default=sa.text("'VALID'"),
            nullable=False,
        ),
        sa.Column(
            "total_estimated_hours",
            sa.Float(),
            server_default=sa.text("0"),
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
        sa.ForeignKeyConstraint(
            ["approved_project_id"],
            ["projects.id"],
            name=op.f("fk_planning_sessions_approved_project_id_projects"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_planning_sessions_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_sessions")),
    )
    op.create_index(
        op.f("ix_planning_sessions_approved_project_id"),
        "planning_sessions",
        ["approved_project_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_sessions_owner_id"),
        "planning_sessions",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_sessions_status"),
        "planning_sessions",
        ["status"],
        unique=False,
    )

    op.create_table(
        "planning_milestones",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("milestone_key", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("sequence_order", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["planning_sessions.id"],
            name=op.f("fk_planning_milestones_session_id_planning_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_milestones")),
        sa.UniqueConstraint(
            "session_id",
            "milestone_key",
            name="uq_planning_milestones_key",
        ),
    )
    op.create_index(
        op.f("ix_planning_milestones_session_id"),
        "planning_milestones",
        ["session_id"],
        unique=False,
    )

    op.create_table(
        "planning_tasks",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("milestone_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("approved_task_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("temp_id", sa.String(length=32), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "priority",
            sa.Enum(
                "LOW",
                "MEDIUM",
                "HIGH",
                "URGENT",
                name="planning_task_priority",
                native_enum=False,
            ),
            nullable=False,
        ),
        sa.Column("estimated_hours", sa.Float(), nullable=False),
        sa.Column("execution_order", sa.Integer(), nullable=False),
        sa.Column(
            "requires_human_approval",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
        sa.Column("subtasks_json", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(
            ["approved_task_id"],
            ["tasks.id"],
            name=op.f("fk_planning_tasks_approved_task_id_tasks"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["milestone_id"],
            ["planning_milestones.id"],
            name=op.f("fk_planning_tasks_milestone_id_planning_milestones"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["planning_sessions.id"],
            name=op.f("fk_planning_tasks_session_id_planning_sessions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_tasks")),
        sa.UniqueConstraint("session_id", "temp_id", name="uq_planning_tasks_temp_id"),
    )
    op.create_index(
        op.f("ix_planning_tasks_approved_task_id"),
        "planning_tasks",
        ["approved_task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_tasks_session_id"),
        "planning_tasks",
        ["session_id"],
        unique=False,
    )

    op.create_table(
        "planning_task_dependencies",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("session_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("task_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("depends_on_task_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.CheckConstraint(
            "task_id <> depends_on_task_id",
            name=op.f("ck_planning_task_dependencies_no_self_dependency"),
        ),
        sa.ForeignKeyConstraint(
            ["depends_on_task_id"],
            ["planning_tasks.id"],
            name=op.f("fk_planning_task_dependencies_depends_on_task_id_planning_tasks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["planning_sessions.id"],
            name=op.f("fk_planning_task_dependencies_session_id_planning_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["planning_tasks.id"],
            name=op.f("fk_planning_task_dependencies_task_id_planning_tasks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planning_task_dependencies")),
        sa.UniqueConstraint(
            "task_id",
            "depends_on_task_id",
            name="uq_planning_task_deps_edge",
        ),
    )
    op.create_index(
        op.f("ix_planning_task_dependencies_depends_on_task_id"),
        "planning_task_dependencies",
        ["depends_on_task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_task_dependencies_session_id"),
        "planning_task_dependencies",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_planning_task_dependencies_task_id"),
        "planning_task_dependencies",
        ["task_id"],
        unique=False,
    )


def downgrade() -> None:
    """Drop Phase 5 persistent planner tables."""
    op.drop_index(
        op.f("ix_planning_task_dependencies_task_id"),
        table_name="planning_task_dependencies",
    )
    op.drop_index(
        op.f("ix_planning_task_dependencies_session_id"),
        table_name="planning_task_dependencies",
    )
    op.drop_index(
        op.f("ix_planning_task_dependencies_depends_on_task_id"),
        table_name="planning_task_dependencies",
    )
    op.drop_table("planning_task_dependencies")

    op.drop_index(op.f("ix_planning_tasks_session_id"), table_name="planning_tasks")
    op.drop_index(
        op.f("ix_planning_tasks_approved_task_id"),
        table_name="planning_tasks",
    )
    op.drop_table("planning_tasks")

    op.drop_index(
        op.f("ix_planning_milestones_session_id"),
        table_name="planning_milestones",
    )
    op.drop_table("planning_milestones")

    op.drop_index(op.f("ix_planning_sessions_status"), table_name="planning_sessions")
    op.drop_index(op.f("ix_planning_sessions_owner_id"), table_name="planning_sessions")
    op.drop_index(
        op.f("ix_planning_sessions_approved_project_id"),
        table_name="planning_sessions",
    )
    op.drop_table("planning_sessions")
