"""Add Phase 11 reliability telemetry, circuit-breaker, alert, and execution lease schema.

Revision ID: 0012_phase11_reliability
Revises: 0011_phase10_hitl_governance
Create Date: 2026-12-09

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0012_phase11_reliability"
down_revision: Union[str, Sequence[str], None] = "0011_phase10_hitl_governance"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_columns(table_name: str, *, offline_default: set[str] | None = None) -> set[str]:
    if context.is_offline_mode():
        return set(offline_default or ())
    inspector = sa.inspect(op.get_bind())
    return {str(col["name"]) for col in inspector.get_columns(table_name)}


def _existing_index_names(table_name: str, *, offline_default: set[str] | None = None) -> set[str]:
    if context.is_offline_mode():
        return set(offline_default or ())
    inspector = sa.inspect(op.get_bind())
    return {str(idx["name"]) for idx in inspector.get_indexes(table_name) if idx.get("name")}


def _assert_no_duplicate_constraint_violations() -> None:
    """Fail safely before creating partial unique indexes if duplicate rows already exist."""
    if context.is_offline_mode():
        return

    conn = op.get_bind()
    checks = (
        (
            "uq_external_tool_executions_owner_tool_idempotency",
            "SELECT COUNT(*) FROM ("
            "SELECT owner_id, tool_id, idempotency_key FROM external_tool_executions "
            "WHERE idempotency_key IS NOT NULL "
            "GROUP BY owner_id, tool_id, idempotency_key HAVING COUNT(*) > 1"
            ") dup",
        ),
        (
            "ix_execution_sessions_active_plan_unique",
            "SELECT COUNT(*) FROM ("
            "SELECT owner_id, planning_session_id FROM execution_sessions "
            "WHERE planning_session_id IS NOT NULL "
            "AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL') "
            "GROUP BY owner_id, planning_session_id HAVING COUNT(*) > 1"
            ") dup",
        ),
        (
            "ix_execution_sessions_active_task_unique",
            "SELECT COUNT(*) FROM ("
            "SELECT owner_id, task_id FROM execution_sessions "
            "WHERE task_id IS NOT NULL AND planning_session_id IS NULL "
            "AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL') "
            "GROUP BY owner_id, task_id HAVING COUNT(*) > 1"
            ") dup",
        ),
    )

    conflicts: list[str] = []
    for index_name, query in checks:
        dup_count = int(conn.execute(sa.text(query)).scalar() or 0)
        if dup_count > 0:
            conflicts.append(f"{index_name} ({dup_count} conflicting group(s))")

    if conflicts:
        raise RuntimeError(
            "Cannot apply Phase 11 unique indexes due to existing duplicate records: "
            + ", ".join(conflicts)
            + ". Resolve duplicates manually before retrying migration 0012."
        )


def _component_enum() -> sa.Enum:
    return sa.Enum(
        "WORKFLOW",
        "EXECUTION",
        "TOOL",
        "LLM",
        "GOVERNANCE",
        "API",
        "SYSTEM",
        name="reliability_component",
        native_enum=False,
        length=32,
    )


def upgrade() -> None:
    """Create Phase 11 reliability tables and add execution/tool hardening columns and indexes."""
    _assert_no_duplicate_constraint_violations()

    op.create_table(
        "reliability_metric_events",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("correlation_id", sa.String(length=64), nullable=True),
        sa.Column("component", _component_enum(), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("entity_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column(
            "failure_category",
            sa.Enum(
                "NONE",
                "TRANSIENT",
                "TIMEOUT",
                "RATE_LIMIT",
                "CIRCUIT_OPEN",
                "VALIDATION",
                "SECURITY",
                "CONFIGURATION",
                "APPROVAL",
                "CANCELLED",
                "DATABASE",
                "INTERNAL",
                name="failure_category",
                native_enum=False,
                length=32,
            ),
            nullable=True,
        ),
        sa.Column(
            "retry_attempt",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "duration_ms",
            sa.Float(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_reliability_metric_events_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reliability_metric_events")),
    )
    op.create_index(op.f("ix_reliability_metric_events_owner_id"), "reliability_metric_events", ["owner_id"], unique=False)
    op.create_index(op.f("ix_reliability_metric_events_correlation_id"), "reliability_metric_events", ["correlation_id"], unique=False)
    op.create_index(op.f("ix_reliability_metric_events_component"), "reliability_metric_events", ["component"], unique=False)
    op.create_index(op.f("ix_reliability_metric_events_entity_id"), "reliability_metric_events", ["entity_id"], unique=False)
    op.create_index(op.f("ix_reliability_metric_events_status"), "reliability_metric_events", ["status"], unique=False)
    op.create_index(op.f("ix_reliability_metric_events_error_code"), "reliability_metric_events", ["error_code"], unique=False)
    op.create_index(op.f("ix_reliability_metric_events_created_at"), "reliability_metric_events", ["created_at"], unique=False)
    op.create_index(
        "ix_reliability_metric_events_owner_component_created",
        "reliability_metric_events",
        ["owner_id", "component", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_reliability_metric_events_owner_status_created",
        "reliability_metric_events",
        ["owner_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_reliability_metric_events_error_created",
        "reliability_metric_events",
        ["error_code", "created_at"],
        unique=False,
    )

    op.create_table(
        "circuit_breaker_states",
        sa.Column("service_key", sa.String(length=100), nullable=False),
        sa.Column(
            "state",
            sa.Enum(
                "CLOSED",
                "OPEN",
                "HALF_OPEN",
                name="circuit_breaker_status",
                native_enum=False,
                length=16,
            ),
            server_default=sa.text("'CLOSED'"),
            nullable=False,
        ),
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("success_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_error_code", sa.String(length=64), nullable=True),
        sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("service_key", name=op.f("pk_circuit_breaker_states")),
    )
    op.create_index(op.f("ix_circuit_breaker_states_state"), "circuit_breaker_states", ["state"], unique=False)
    op.create_index(op.f("ix_circuit_breaker_states_next_retry_at"), "circuit_breaker_states", ["next_retry_at"], unique=False)

    op.create_table(
        "reliability_alerts",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("alert_type", sa.String(length=48), nullable=False),
        sa.Column(
            "severity",
            sa.Enum(
                "INFO",
                "WARNING",
                "CRITICAL",
                name="reliability_alert_severity",
                native_enum=False,
                length=16,
            ),
            server_default=sa.text("'WARNING'"),
            nullable=False,
        ),
        sa.Column("component", _component_enum(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("is_acknowledged", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_reliability_alerts_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reliability_alerts")),
    )
    op.create_index(op.f("ix_reliability_alerts_owner_id"), "reliability_alerts", ["owner_id"], unique=False)
    op.create_index(op.f("ix_reliability_alerts_alert_type"), "reliability_alerts", ["alert_type"], unique=False)
    op.create_index(op.f("ix_reliability_alerts_is_acknowledged"), "reliability_alerts", ["is_acknowledged"], unique=False)
    op.create_index(op.f("ix_reliability_alerts_created_at"), "reliability_alerts", ["created_at"], unique=False)
    op.create_index(
        "ix_reliability_alerts_owner_ack_created",
        "reliability_alerts",
        ["owner_id", "is_acknowledged", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_reliability_alerts_owner_severity_created",
        "reliability_alerts",
        ["owner_id", "severity", "created_at"],
        unique=False,
    )

    exec_cols = _existing_columns("execution_sessions")
    with op.batch_alter_table("execution_sessions") as batch_op:
        if "error_code" not in exec_cols:
            batch_op.add_column(sa.Column("error_code", sa.String(length=64), nullable=True))
        if "duration_ms" not in exec_cols:
            batch_op.add_column(sa.Column("duration_ms", sa.Float(), nullable=True))
        if "claim_id" not in exec_cols:
            batch_op.add_column(sa.Column("claim_id", sa.String(length=64), nullable=True))
        if "claim_expires_at" not in exec_cols:
            batch_op.add_column(sa.Column("claim_expires_at", sa.DateTime(timezone=True), nullable=True))

    exec_indexes = _existing_index_names("execution_sessions")
    if op.f("ix_execution_sessions_claim_expires_at") not in exec_indexes:
        op.create_index(
            op.f("ix_execution_sessions_claim_expires_at"),
            "execution_sessions",
            ["claim_expires_at"],
            unique=False,
        )
    if "ix_execution_sessions_active_plan_unique" not in exec_indexes:
        op.create_index(
            "ix_execution_sessions_active_plan_unique",
            "execution_sessions",
            ["owner_id", "planning_session_id"],
            unique=True,
            sqlite_where=sa.text(
                "planning_session_id IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
            postgresql_where=sa.text(
                "planning_session_id IS NOT NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
        )
    if "ix_execution_sessions_active_task_unique" not in exec_indexes:
        op.create_index(
            "ix_execution_sessions_active_task_unique",
            "execution_sessions",
            ["owner_id", "task_id"],
            unique=True,
            sqlite_where=sa.text(
                "task_id IS NOT NULL AND planning_session_id IS NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
            postgresql_where=sa.text(
                "task_id IS NOT NULL AND planning_session_id IS NULL AND status IN ('QUEUED', 'RUNNING', 'AWAITING_APPROVAL')"
            ),
        )

    tool_indexes = _existing_index_names("external_tool_executions")
    if "uq_external_tool_executions_owner_tool_idempotency" not in tool_indexes:
        op.create_index(
            "uq_external_tool_executions_owner_tool_idempotency",
            "external_tool_executions",
            ["owner_id", "tool_id", "idempotency_key"],
            unique=True,
            sqlite_where=sa.text("idempotency_key IS NOT NULL"),
            postgresql_where=sa.text("idempotency_key IS NOT NULL"),
        )


def downgrade() -> None:
    """Revert Phase 11 reliability tables and execution/tool hardening additions cleanly."""
    tool_indexes = _existing_index_names(
        "external_tool_executions",
        offline_default={"uq_external_tool_executions_owner_tool_idempotency"},
    )
    if "uq_external_tool_executions_owner_tool_idempotency" in tool_indexes:
        op.drop_index(
            "uq_external_tool_executions_owner_tool_idempotency",
            table_name="external_tool_executions",
        )

    exec_indexes = _existing_index_names(
        "execution_sessions",
        offline_default={
            "ix_execution_sessions_active_task_unique",
            "ix_execution_sessions_active_plan_unique",
            op.f("ix_execution_sessions_claim_expires_at"),
        },
    )
    if "ix_execution_sessions_active_task_unique" in exec_indexes:
        op.drop_index("ix_execution_sessions_active_task_unique", table_name="execution_sessions")
    if "ix_execution_sessions_active_plan_unique" in exec_indexes:
        op.drop_index("ix_execution_sessions_active_plan_unique", table_name="execution_sessions")
    if op.f("ix_execution_sessions_claim_expires_at") in exec_indexes:
        op.drop_index(op.f("ix_execution_sessions_claim_expires_at"), table_name="execution_sessions")

    exec_cols = _existing_columns(
        "execution_sessions",
        offline_default={"error_code", "duration_ms", "claim_id", "claim_expires_at"},
    )
    with op.batch_alter_table("execution_sessions") as batch_op:
        if "claim_expires_at" in exec_cols:
            batch_op.drop_column("claim_expires_at")
        if "claim_id" in exec_cols:
            batch_op.drop_column("claim_id")
        if "duration_ms" in exec_cols:
            batch_op.drop_column("duration_ms")
        if "error_code" in exec_cols:
            batch_op.drop_column("error_code")

    op.drop_index("ix_reliability_alerts_owner_severity_created", table_name="reliability_alerts")
    op.drop_index("ix_reliability_alerts_owner_ack_created", table_name="reliability_alerts")
    op.drop_index(op.f("ix_reliability_alerts_created_at"), table_name="reliability_alerts")
    op.drop_index(op.f("ix_reliability_alerts_is_acknowledged"), table_name="reliability_alerts")
    op.drop_index(op.f("ix_reliability_alerts_alert_type"), table_name="reliability_alerts")
    op.drop_index(op.f("ix_reliability_alerts_owner_id"), table_name="reliability_alerts")
    op.drop_table("reliability_alerts")

    op.drop_index(op.f("ix_circuit_breaker_states_next_retry_at"), table_name="circuit_breaker_states")
    op.drop_index(op.f("ix_circuit_breaker_states_state"), table_name="circuit_breaker_states")
    op.drop_table("circuit_breaker_states")

    op.drop_index("ix_reliability_metric_events_error_created", table_name="reliability_metric_events")
    op.drop_index("ix_reliability_metric_events_owner_status_created", table_name="reliability_metric_events")
    op.drop_index("ix_reliability_metric_events_owner_component_created", table_name="reliability_metric_events")
    op.drop_index(op.f("ix_reliability_metric_events_created_at"), table_name="reliability_metric_events")
    op.drop_index(op.f("ix_reliability_metric_events_error_code"), table_name="reliability_metric_events")
    op.drop_index(op.f("ix_reliability_metric_events_status"), table_name="reliability_metric_events")
    op.drop_index(op.f("ix_reliability_metric_events_entity_id"), table_name="reliability_metric_events")
    op.drop_index(op.f("ix_reliability_metric_events_component"), table_name="reliability_metric_events")
    op.drop_index(op.f("ix_reliability_metric_events_correlation_id"), table_name="reliability_metric_events")
    op.drop_index(op.f("ix_reliability_metric_events_owner_id"), table_name="reliability_metric_events")
    op.drop_table("reliability_metric_events")
