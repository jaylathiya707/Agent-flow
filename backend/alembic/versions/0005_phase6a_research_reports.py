"""Add Phase 6A research_reports table and link planning_sessions.research_report_id.

Revision ID: 0005_phase6a_research_reports
Revises: 0004_phase5_planner_tables
Create Date: 2026-12-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0005_phase6a_research_reports"
down_revision: Union[str, Sequence[str], None] = "0004_phase5_planner_tables"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create research_reports table and optional research_report_id FK on planning_sessions."""
    op.create_table(
        "research_reports",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("constraints", sa.Text(), nullable=True),
        sa.Column("preferred_tech_stack", sa.String(length=255), nullable=True),
        sa.Column("report_title", sa.String(length=200), nullable=False),
        sa.Column("executive_summary", sa.Text(), nullable=False),
        sa.Column("objective", sa.Text(), nullable=False),
        sa.Column("domain", sa.String(length=120), nullable=False),
        sa.Column("sub_domains_json", sa.JSON(), nullable=False),
        sa.Column("domain_context", sa.Text(), nullable=False),
        sa.Column("functional_requirements_json", sa.JSON(), nullable=False),
        sa.Column("technical_requirements_json", sa.JSON(), nullable=False),
        sa.Column("non_functional_requirements_json", sa.JSON(), nullable=False),
        sa.Column("technology_recommendations_json", sa.JSON(), nullable=False),
        sa.Column("implementation_challenges_json", sa.JSON(), nullable=False),
        sa.Column("technical_risks_json", sa.JSON(), nullable=False),
        sa.Column("development_approach_json", sa.JSON(), nullable=False),
        sa.Column("assumptions_json", sa.JSON(), nullable=False),
        sa.Column("missing_information_json", sa.JSON(), nullable=False),
        sa.Column("planner_hints_json", sa.JSON(), nullable=False),
        sa.Column("knowledge_basis_note", sa.Text(), nullable=False),
        sa.Column(
            "validation_status",
            sa.Enum(
                "VALID",
                "REPAIRED",
                "INVALID",
                name="research_validation_status",
                native_enum=False,
            ),
            server_default=sa.text("'VALID'"),
            nullable=False,
        ),
        sa.Column("validation_warnings_json", sa.JSON(), nullable=False),
        sa.Column("repaired_issues_json", sa.JSON(), nullable=False),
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
            name=op.f("fk_research_reports_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_research_reports")),
    )
    op.create_index(
        op.f("ix_research_reports_owner_id"),
        "research_reports",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_research_reports_domain"),
        "research_reports",
        ["domain"],
        unique=False,
    )

    with op.batch_alter_table("planning_sessions") as batch_op:
        batch_op.add_column(
            sa.Column("research_report_id", sa.Uuid(as_uuid=True), nullable=True)
        )
        batch_op.create_index(
            op.f("ix_planning_sessions_research_report_id"),
            ["research_report_id"],
            unique=False,
        )
        batch_op.create_foreign_key(
            op.f("fk_planning_sessions_research_report_id_research_reports"),
            "research_reports",
            ["research_report_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    """Drop planning_sessions.research_report_id and research_reports table."""
    with op.batch_alter_table("planning_sessions") as batch_op:
        batch_op.drop_constraint(
            op.f("fk_planning_sessions_research_report_id_research_reports"),
            type_="foreignkey",
        )
        batch_op.drop_index(op.f("ix_planning_sessions_research_report_id"))
        batch_op.drop_column("research_report_id")

    op.drop_index(op.f("ix_research_reports_domain"), table_name="research_reports")
    op.drop_index(op.f("ix_research_reports_owner_id"), table_name="research_reports")
    op.drop_table("research_reports")
