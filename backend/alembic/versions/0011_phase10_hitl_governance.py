"""Add Phase 10 HITL governance tables and compatibility approval columns.

Revision ID: 0011_phase10_hitl_governance
Revises: 0010_phase9_sec_hardening
Create Date: 2026-12-08

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0011_phase10_hitl_governance"
down_revision: Union[str, Sequence[str], None] = "0010_phase9_sec_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_columns(table_name: str, *, offline_default: set[str] | None = None) -> set[str]:
    if context.is_offline_mode():
        return set(offline_default or ())
    inspector = sa.inspect(op.get_bind())
    return {str(col["name"]) for col in inspector.get_columns(table_name)}


def _existing_fk_names(table_name: str, *, offline_default: set[str] | None = None) -> set[str]:
    if context.is_offline_mode():
        return set(offline_default or ())
    inspector = sa.inspect(op.get_bind())
    return {
        str(fk["name"])
        for fk in inspector.get_foreign_keys(table_name)
        if fk.get("name")
    }


def _risk_level_enum() -> sa.Enum:
    return sa.Enum(
        "LOW",
        "MEDIUM",
        "HIGH",
        "CRITICAL",
        name="risk_level",
        native_enum=False,
        length=16,
    )


def _entity_type_enum() -> sa.Enum:
    return sa.Enum(
        "PLANNING_SESSION",
        "EXECUTION_SESSION",
        "WORKFLOW_PLAN",
        "WORKFLOW_TOOL",
        "EXTERNAL_TOOL",
        name="approval_entity_type",
        native_enum=False,
        length=32,
    )


def upgrade() -> None:
    """Create Phase 10 governance tables and add nullable approval audit columns."""
    op.create_table(
        "approval_policies",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "scope_type",
            sa.String(length=32),
            server_default=sa.text("'GLOBAL'"),
            nullable=False,
        ),
        sa.Column(
            "scope_key",
            sa.String(length=120),
            server_default=sa.text("'DEFAULT'"),
            nullable=False,
        ),
        sa.Column(
            "auto_approve_max_risk",
            _risk_level_enum(),
            server_default=sa.text("'LOW'"),
            nullable=False,
        ),
        sa.Column(
            "require_comment_on_reject",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "require_comment_on_critical_approve",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "default_ttl_seconds",
            sa.Integer(),
            server_default=sa.text("3600"),
            nullable=False,
        ),
        sa.Column(
            "enabled",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "policy_version",
            sa.Integer(),
            server_default=sa.text("1"),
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
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_approval_policies_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_policies")),
        sa.UniqueConstraint(
            "owner_id",
            "scope_type",
            "scope_key",
            name="uq_approval_policies_owner_scope",
        ),
    )
    op.create_index(
        op.f("ix_approval_policies_owner_id"),
        "approval_policies",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        "ix_approval_policies_system_scope_unique",
        "approval_policies",
        ["scope_type", "scope_key"],
        unique=True,
        sqlite_where=sa.text("owner_id IS NULL"),
        postgresql_where=sa.text("owner_id IS NULL"),
    )
    op.create_index(
        "ix_approval_policies_owner_scope_enabled",
        "approval_policies",
        ["owner_id", "scope_type", "scope_key", "enabled"],
        unique=False,
    )

    op.create_table(
        "approval_requests",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("entity_type", _entity_type_enum(), nullable=False),
        sa.Column("entity_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("workflow_run_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "PENDING",
                "APPROVED",
                "REJECTED",
                "EXPIRED",
                "CANCELLED",
                name="approval_status",
                native_enum=False,
                length=24,
            ),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column("risk_level", _risk_level_enum(), nullable=False),
        sa.Column(
            "risk_score",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("risk_factors_json", sa.JSON(), nullable=False),
        sa.Column("policy_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("policy_snapshot_json", sa.JSON(), nullable=False),
        sa.Column(
            "requested_by_agent",
            sa.String(length=64),
            server_default=sa.text("'user'"),
            nullable=False,
        ),
        sa.Column("action_spec_hash", sa.String(length=64), nullable=True),
        sa.Column("redacted_payload_json", sa.JSON(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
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
            ["decided_by_user_id"],
            ["users.id"],
            name=op.f("fk_approval_requests_decided_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_approval_requests_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["approval_policies.id"],
            name=op.f("fk_approval_requests_policy_id_approval_policies"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_run_id"],
            ["workflow_runs.id"],
            name=op.f("fk_approval_requests_workflow_run_id_workflow_runs"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_requests")),
    )
    op.create_index(op.f("ix_approval_requests_owner_id"), "approval_requests", ["owner_id"], unique=False)
    op.create_index(
        op.f("ix_approval_requests_workflow_run_id"),
        "approval_requests",
        ["workflow_run_id"],
        unique=False,
    )
    op.create_index(op.f("ix_approval_requests_status"), "approval_requests", ["status"], unique=False)
    op.create_index(
        op.f("ix_approval_requests_risk_level"),
        "approval_requests",
        ["risk_level"],
        unique=False,
    )
    op.create_index(op.f("ix_approval_requests_policy_id"), "approval_requests", ["policy_id"], unique=False)
    op.create_index(
        op.f("ix_approval_requests_expires_at"),
        "approval_requests",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_approval_requests_owner_status",
        "approval_requests",
        ["owner_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_approval_requests_owner_risk",
        "approval_requests",
        ["owner_id", "risk_level"],
        unique=False,
    )
    op.create_index(
        "ix_approval_requests_entity",
        "approval_requests",
        ["entity_type", "entity_id"],
        unique=False,
    )

    op.create_table(
        "approval_audit_logs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("approval_request_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("entity_type", _entity_type_enum(), nullable=False),
        sa.Column("entity_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "event_type",
            sa.Enum(
                "CREATED",
                "POLICY_EVALUATED",
                "APPROVED",
                "REJECTED",
                "EXPIRED",
                "CANCELLED",
                "CONSUMED",
                "HASH_MISMATCH_BLOCKED",
                name="approval_audit_event_type",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("risk_level", _risk_level_enum(), nullable=False),
        sa.Column("action_spec_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "requested_by_agent",
            sa.String(length=64),
            server_default=sa.text("'user'"),
            nullable=False,
        ),
        sa.Column("decided_by_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("decision_comment", sa.Text(), nullable=True),
        sa.Column("details_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["approval_request_id"],
            ["approval_requests.id"],
            name=op.f("fk_approval_audit_logs_approval_request_id_approval_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by_user_id"],
            ["users.id"],
            name=op.f("fk_approval_audit_logs_decided_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_approval_audit_logs_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_audit_logs")),
    )
    op.create_index(
        op.f("ix_approval_audit_logs_owner_id"),
        "approval_audit_logs",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_approval_audit_logs_approval_request_id"),
        "approval_audit_logs",
        ["approval_request_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_approval_audit_logs_event_type"),
        "approval_audit_logs",
        ["event_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_approval_audit_logs_created_at"),
        "approval_audit_logs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_approval_audit_logs_owner_created",
        "approval_audit_logs",
        ["owner_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_approval_audit_logs_entity",
        "approval_audit_logs",
        ["entity_type", "entity_id"],
        unique=False,
    )

    op.create_table(
        "governance_notifications",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("approval_request_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column(
            "notification_type",
            sa.Enum(
                "APPROVAL_REQUIRED",
                "APPROVAL_EXPIRING_SOON",
                "APPROVAL_EXPIRED",
                "APPROVAL_DECIDED",
                name="governance_notification_type",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "severity",
            sa.String(length=24),
            server_default=sa.text("'INFO'"),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "is_read",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["approval_request_id"],
            ["approval_requests.id"],
            name=op.f("fk_governance_notifications_approval_request_id_approval_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_governance_notifications_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_governance_notifications")),
    )
    op.create_index(
        op.f("ix_governance_notifications_owner_id"),
        "governance_notifications",
        ["owner_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_governance_notifications_approval_request_id"),
        "governance_notifications",
        ["approval_request_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_governance_notifications_notification_type"),
        "governance_notifications",
        ["notification_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_governance_notifications_is_read"),
        "governance_notifications",
        ["is_read"],
        unique=False,
    )
    op.create_index(
        op.f("ix_governance_notifications_created_at"),
        "governance_notifications",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        "ix_governance_notifications_owner_unread_created",
        "governance_notifications",
        ["owner_id", "is_read", "created_at"],
        unique=False,
    )

    # Nullable compatibility columns on existing tables (checked defensively).
    plan_cols = _existing_columns("planning_sessions")
    with op.batch_alter_table("planning_sessions") as batch_op:
        if "approved_at" not in plan_cols:
            batch_op.add_column(sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
        if "approved_by_user_id" not in plan_cols:
            batch_op.add_column(sa.Column("approved_by_user_id", sa.Uuid(as_uuid=True), nullable=True))
            batch_op.create_foreign_key(
                "fk_planning_sessions_approved_by_user_id_users",
                "users",
                ["approved_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "rejection_reason" not in plan_cols:
            batch_op.add_column(sa.Column("rejection_reason", sa.Text(), nullable=True))

    exec_cols = _existing_columns("execution_sessions")
    with op.batch_alter_table("execution_sessions") as batch_op:
        if "approval_reason" not in exec_cols:
            batch_op.add_column(sa.Column("approval_reason", sa.Text(), nullable=True))
        if "approved_at" not in exec_cols:
            batch_op.add_column(sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
        if "approved_by_user_id" not in exec_cols:
            batch_op.add_column(sa.Column("approved_by_user_id", sa.Uuid(as_uuid=True), nullable=True))
            batch_op.create_foreign_key(
                "fk_execution_sessions_approved_by_user_id_users",
                "users",
                ["approved_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )

    wf_cols = _existing_columns("workflow_runs")
    with op.batch_alter_table("workflow_runs") as batch_op:
        if "approval_reason" not in wf_cols:
            batch_op.add_column(sa.Column("approval_reason", sa.Text(), nullable=True))
        if "approved_at" not in wf_cols:
            batch_op.add_column(sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True))
        if "approved_by_user_id" not in wf_cols:
            batch_op.add_column(sa.Column("approved_by_user_id", sa.Uuid(as_uuid=True), nullable=True))
            batch_op.create_foreign_key(
                "fk_workflow_runs_approved_by_user_id_users",
                "users",
                ["approved_by_user_id"],
                ["id"],
                ondelete="SET NULL",
            )
        if "claim_id" not in wf_cols:
            batch_op.add_column(sa.Column("claim_id", sa.String(length=64), nullable=True))
        if "claim_acquired_at" not in wf_cols:
            batch_op.add_column(sa.Column("claim_acquired_at", sa.DateTime(timezone=True), nullable=True))
        if "claim_expires_at" not in wf_cols:
            batch_op.add_column(sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        op.f("ix_workflow_runs_claim_expires_at"),
        "workflow_runs",
        ["claim_expires_at"],
        unique=False,
    )

    tool_exec_cols = _existing_columns("external_tool_executions")
    with op.batch_alter_table("external_tool_executions") as batch_op:
        if "encrypted_arguments" not in tool_exec_cols:
            batch_op.add_column(sa.Column("encrypted_arguments", sa.Text(), nullable=True))


def downgrade() -> None:
    """Revert Phase 10 governance tables and compatibility columns cleanly."""
    tool_exec_cols = _existing_columns(
        "external_tool_executions",
        offline_default={"encrypted_arguments"},
    )
    with op.batch_alter_table("external_tool_executions") as batch_op:
        if "encrypted_arguments" in tool_exec_cols:
            batch_op.drop_column("encrypted_arguments")

    op.drop_index(op.f("ix_workflow_runs_claim_expires_at"), table_name="workflow_runs")
    wf_cols = _existing_columns(
        "workflow_runs",
        offline_default={
            "approval_reason",
            "approved_at",
            "approved_by_user_id",
            "claim_id",
            "claim_acquired_at",
            "claim_expires_at",
        },
    )
    wf_fks = _existing_fk_names(
        "workflow_runs",
        offline_default={"fk_workflow_runs_approved_by_user_id_users"},
    )
    with op.batch_alter_table("workflow_runs") as batch_op:
        if "fk_workflow_runs_approved_by_user_id_users" in wf_fks:
            batch_op.drop_constraint("fk_workflow_runs_approved_by_user_id_users", type_="foreignkey")
        if "claim_expires_at" in wf_cols:
            batch_op.drop_column("claim_expires_at")
        if "claim_acquired_at" in wf_cols:
            batch_op.drop_column("claim_acquired_at")
        if "claim_id" in wf_cols:
            batch_op.drop_column("claim_id")
        if "approved_by_user_id" in wf_cols:
            batch_op.drop_column("approved_by_user_id")
        if "approved_at" in wf_cols:
            batch_op.drop_column("approved_at")
        if "approval_reason" in wf_cols:
            batch_op.drop_column("approval_reason")

    exec_cols = _existing_columns(
        "execution_sessions",
        offline_default={"approval_reason", "approved_at", "approved_by_user_id"},
    )
    exec_fks = _existing_fk_names(
        "execution_sessions",
        offline_default={"fk_execution_sessions_approved_by_user_id_users"},
    )
    with op.batch_alter_table("execution_sessions") as batch_op:
        if "fk_execution_sessions_approved_by_user_id_users" in exec_fks:
            batch_op.drop_constraint("fk_execution_sessions_approved_by_user_id_users", type_="foreignkey")
        if "approved_by_user_id" in exec_cols:
            batch_op.drop_column("approved_by_user_id")
        if "approved_at" in exec_cols:
            batch_op.drop_column("approved_at")
        if "approval_reason" in exec_cols:
            batch_op.drop_column("approval_reason")

    plan_cols = _existing_columns(
        "planning_sessions",
        offline_default={"approved_at", "approved_by_user_id", "rejection_reason"},
    )
    plan_fks = _existing_fk_names(
        "planning_sessions",
        offline_default={"fk_planning_sessions_approved_by_user_id_users"},
    )
    with op.batch_alter_table("planning_sessions") as batch_op:
        if "fk_planning_sessions_approved_by_user_id_users" in plan_fks:
            batch_op.drop_constraint("fk_planning_sessions_approved_by_user_id_users", type_="foreignkey")
        if "rejection_reason" in plan_cols:
            batch_op.drop_column("rejection_reason")
        if "approved_by_user_id" in plan_cols:
            batch_op.drop_column("approved_by_user_id")
        if "approved_at" in plan_cols:
            batch_op.drop_column("approved_at")

    op.drop_index("ix_governance_notifications_owner_unread_created", table_name="governance_notifications")
    op.drop_index(op.f("ix_governance_notifications_created_at"), table_name="governance_notifications")
    op.drop_index(op.f("ix_governance_notifications_is_read"), table_name="governance_notifications")
    op.drop_index(op.f("ix_governance_notifications_notification_type"), table_name="governance_notifications")
    op.drop_index(op.f("ix_governance_notifications_approval_request_id"), table_name="governance_notifications")
    op.drop_index(op.f("ix_governance_notifications_owner_id"), table_name="governance_notifications")
    op.drop_table("governance_notifications")

    op.drop_index("ix_approval_audit_logs_entity", table_name="approval_audit_logs")
    op.drop_index("ix_approval_audit_logs_owner_created", table_name="approval_audit_logs")
    op.drop_index(op.f("ix_approval_audit_logs_created_at"), table_name="approval_audit_logs")
    op.drop_index(op.f("ix_approval_audit_logs_event_type"), table_name="approval_audit_logs")
    op.drop_index(op.f("ix_approval_audit_logs_approval_request_id"), table_name="approval_audit_logs")
    op.drop_index(op.f("ix_approval_audit_logs_owner_id"), table_name="approval_audit_logs")
    op.drop_table("approval_audit_logs")

    op.drop_index("ix_approval_requests_entity", table_name="approval_requests")
    op.drop_index("ix_approval_requests_owner_risk", table_name="approval_requests")
    op.drop_index("ix_approval_requests_owner_status", table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_expires_at"), table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_policy_id"), table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_risk_level"), table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_status"), table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_workflow_run_id"), table_name="approval_requests")
    op.drop_index(op.f("ix_approval_requests_owner_id"), table_name="approval_requests")
    op.drop_table("approval_requests")

    op.drop_index("ix_approval_policies_owner_scope_enabled", table_name="approval_policies")
    op.drop_index("ix_approval_policies_system_scope_unique", table_name="approval_policies")
    op.drop_index(op.f("ix_approval_policies_owner_id"), table_name="approval_policies")
    op.drop_table("approval_policies")
