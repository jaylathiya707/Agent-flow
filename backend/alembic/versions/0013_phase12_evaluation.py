"""Add Phase 12 evaluation, benchmarking tables, and telemetry token/cost columns.

Revision ID: 0013_phase12_evaluation
Revises: 0012_phase11_reliability
Create Date: 2026-12-15

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0013_phase12_evaluation"
down_revision: Union[str, Sequence[str], None] = "0012_phase11_reliability"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _existing_columns(table_name: str, *, offline_default: set[str] | None = None) -> set[str]:
    if context.is_offline_mode():
        return set(offline_default or ())
    inspector = sa.inspect(op.get_bind())
    return {str(col["name"]) for col in inspector.get_columns(table_name)}


def upgrade() -> None:
    """Create Phase 12 evaluation tables and add nullable token/cost columns to telemetry."""
    rel_cols = _existing_columns("reliability_metric_events")
    with op.batch_alter_table("reliability_metric_events") as batch_op:
        if "prompt_tokens" not in rel_cols:
            batch_op.add_column(sa.Column("prompt_tokens", sa.Integer(), nullable=True))
        if "completion_tokens" not in rel_cols:
            batch_op.add_column(sa.Column("completion_tokens", sa.Integer(), nullable=True))
        if "total_tokens" not in rel_cols:
            batch_op.add_column(sa.Column("total_tokens", sa.Integer(), nullable=True))
        if "usage_source" not in rel_cols:
            batch_op.add_column(sa.Column("usage_source", sa.String(length=24), nullable=True))
        if "estimated_cost_usd" not in rel_cols:
            batch_op.add_column(sa.Column("estimated_cost_usd", sa.Float(), nullable=True))
        if "pricing_version" not in rel_cols:
            batch_op.add_column(sa.Column("pricing_version", sa.String(length=48), nullable=True))

    # 1. evaluation_datasets
    op.create_table(
        "evaluation_datasets",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("category", sa.String(length=64), server_default=sa.text("'GENERAL'"), nullable=False),
        sa.Column("is_system", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("version >= 1", name=op.f("ck_evaluation_datasets_version_positive")),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_evaluation_datasets_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_datasets")),
        sa.UniqueConstraint("owner_id", "slug", "version", name="uq_evaluation_datasets_owner_slug_ver"),
    )
    op.create_index(op.f("ix_evaluation_datasets_owner_id"), "evaluation_datasets", ["owner_id"], unique=False)
    op.create_index(op.f("ix_evaluation_datasets_category"), "evaluation_datasets", ["category"], unique=False)
    op.create_index("ix_evaluation_datasets_owner_category", "evaluation_datasets", ["owner_id", "category"], unique=False)
    op.create_index(
        "ix_evaluation_datasets_system_slug_ver_unique",
        "evaluation_datasets",
        ["slug", "version"],
        unique=True,
        sqlite_where=sa.text("owner_id IS NULL"),
        postgresql_where=sa.text("owner_id IS NULL"),
    )

    # 2. evaluation_cases
    op.create_table(
        "evaluation_cases",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dataset_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("case_key", sa.String(length=100), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("category", sa.String(length=64), server_default=sa.text("'GENERAL'"), nullable=False),
        sa.Column(
            "difficulty",
            sa.Enum("EASY", "MEDIUM", "HARD", "ADVERSARIAL", name="evaluation_difficulty", native_enum=False, length=24),
            server_default=sa.text("'MEDIUM'"),
            nullable=False,
        ),
        sa.Column("input_payload_json", sa.JSON(), nullable=False),
        sa.Column("expected_output_json", sa.JSON(), nullable=True),
        sa.Column("validation_rules_json", sa.JSON(), nullable=False),
        sa.Column("scoring_profile", sa.String(length=48), server_default=sa.text("'RULE_ONLY'"), nullable=False),
        sa.Column("has_ground_truth", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["dataset_id"], ["evaluation_datasets.id"], name=op.f("fk_evaluation_cases_dataset_id_evaluation_datasets"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_evaluation_cases_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_cases")),
        sa.UniqueConstraint("dataset_id", "case_key", name="uq_evaluation_cases_dataset_key"),
    )
    op.create_index(op.f("ix_evaluation_cases_dataset_id"), "evaluation_cases", ["dataset_id"], unique=False)
    op.create_index(op.f("ix_evaluation_cases_owner_id"), "evaluation_cases", ["owner_id"], unique=False)
    op.create_index(op.f("ix_evaluation_cases_category"), "evaluation_cases", ["category"], unique=False)
    op.create_index("ix_evaluation_cases_dataset_active_cat", "evaluation_cases", ["dataset_id", "is_active", "category"], unique=False)

    # 3. evaluation_experiments
    op.create_table(
        "evaluation_experiments",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dataset_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("baseline_experiment_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("experiment_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "execution_mode",
            sa.Enum(
                "SEQUENTIAL_EXECUTION",
                "LANGGRAPH_ORCHESTRATION",
                "PLANNER_ONLY",
                "RESEARCH_AND_PLAN",
                name="evaluation_execution_mode",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("config_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("experiment_version >= 1", name=op.f("ck_evaluation_experiments_experiment_version_positive")),
        sa.ForeignKeyConstraint(["baseline_experiment_id"], ["evaluation_experiments.id"], name=op.f("fk_evaluation_experiments_baseline_experiment_id_evaluation_experiments"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["dataset_id"], ["evaluation_datasets.id"], name=op.f("fk_evaluation_experiments_dataset_id_evaluation_datasets"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_evaluation_experiments_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_experiments")),
        sa.UniqueConstraint("owner_id", "name", "experiment_version", name="uq_evaluation_experiments_owner_name_ver"),
    )
    op.create_index(op.f("ix_evaluation_experiments_owner_id"), "evaluation_experiments", ["owner_id"], unique=False)
    op.create_index(op.f("ix_evaluation_experiments_dataset_id"), "evaluation_experiments", ["dataset_id"], unique=False)
    op.create_index(op.f("ix_evaluation_experiments_config_hash"), "evaluation_experiments", ["config_hash"], unique=False)
    op.create_index("ix_evaluation_experiments_owner_dataset", "evaluation_experiments", ["owner_id", "dataset_id"], unique=False)

    # 4. evaluation_runs
    op.create_table(
        "evaluation_runs",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("experiment_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED", name="evaluation_run_status", native_enum=False, length=24),
            server_default=sa.text("'PENDING'"),
            nullable=False,
        ),
        sa.Column("repeat_index", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("config_hash", sa.String(length=64), nullable=False),
        sa.Column("total_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("completed_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("passed_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed_cases", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_duration_ms", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
        sa.Column("pricing_version", sa.String(length=48), nullable=True),
        sa.Column("summary_metrics_json", sa.JSON(), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("repeat_index >= 1", name=op.f("ck_evaluation_runs_repeat_index_positive")),
        sa.CheckConstraint("total_cases >= 0", name=op.f("ck_evaluation_runs_total_cases_non_negative")),
        sa.CheckConstraint("completed_cases >= 0", name=op.f("ck_evaluation_runs_completed_cases_non_negative")),
        sa.CheckConstraint("passed_cases >= 0", name=op.f("ck_evaluation_runs_passed_cases_non_negative")),
        sa.CheckConstraint("failed_cases >= 0", name=op.f("ck_evaluation_runs_failed_cases_non_negative")),
        sa.CheckConstraint("total_duration_ms >= 0.0", name=op.f("ck_evaluation_runs_total_duration_non_negative")),
        sa.CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name=op.f("ck_evaluation_runs_total_tokens_non_negative")),
        sa.CheckConstraint("estimated_cost_usd IS NULL OR estimated_cost_usd >= 0.0", name=op.f("ck_evaluation_runs_estimated_cost_non_negative")),
        sa.ForeignKeyConstraint(["experiment_id"], ["evaluation_experiments.id"], name=op.f("fk_evaluation_runs_experiment_id_evaluation_experiments"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_evaluation_runs_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_runs")),
    )
    op.create_index(op.f("ix_evaluation_runs_owner_id"), "evaluation_runs", ["owner_id"], unique=False)
    op.create_index(op.f("ix_evaluation_runs_experiment_id"), "evaluation_runs", ["experiment_id"], unique=False)
    op.create_index(op.f("ix_evaluation_runs_status"), "evaluation_runs", ["status"], unique=False)
    op.create_index("ix_evaluation_runs_owner_exp_created", "evaluation_runs", ["owner_id", "experiment_id", "created_at"], unique=False)
    op.create_index("ix_evaluation_runs_owner_status", "evaluation_runs", ["owner_id", "status"], unique=False)

    # 5. evaluation_results
    op.create_table(
        "evaluation_results",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("case_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column(
            "status",
            sa.Enum("PASSED", "FAILED", "ERROR", "SKIPPED", name="evaluation_result_status", native_enum=False, length=24),
            nullable=False,
        ),
        sa.Column("workflow_run_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("execution_session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("planning_session_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("actual_output_json", sa.JSON(), nullable=False),
        sa.Column("duration_ms", sa.Float(), server_default=sa.text("0"), nullable=False),
        sa.Column("retry_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("tool_success_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("tool_failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("approval_triggered", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=True),
        sa.Column("completion_tokens", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=True),
        sa.Column(
            "usage_source",
            sa.Enum("PROVIDER", "FALLBACK_ZERO", "UNAVAILABLE", name="usage_source", native_enum=False, length=24),
            nullable=True,
        ),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=True),
        sa.Column("pricing_version", sa.String(length=48), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("duration_ms >= 0.0", name=op.f("ck_evaluation_results_duration_non_negative")),
        sa.CheckConstraint("retry_count >= 0", name=op.f("ck_evaluation_results_retry_count_non_negative")),
        sa.CheckConstraint("tool_success_count >= 0", name=op.f("ck_evaluation_results_tool_success_non_negative")),
        sa.CheckConstraint("tool_failure_count >= 0", name=op.f("ck_evaluation_results_tool_failure_non_negative")),
        sa.CheckConstraint("prompt_tokens IS NULL OR prompt_tokens >= 0", name=op.f("ck_evaluation_results_prompt_tokens_non_neg")),
        sa.CheckConstraint("completion_tokens IS NULL OR completion_tokens >= 0", name=op.f("ck_evaluation_results_completion_tokens_non_neg")),
        sa.CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name=op.f("ck_evaluation_results_total_tokens_non_neg")),
        sa.CheckConstraint("estimated_cost_usd IS NULL OR estimated_cost_usd >= 0.0", name=op.f("ck_evaluation_results_result_cost_non_neg")),
        sa.ForeignKeyConstraint(["case_id"], ["evaluation_cases.id"], name=op.f("fk_evaluation_results_case_id_evaluation_cases"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["execution_session_id"], ["execution_sessions.id"], name=op.f("fk_evaluation_results_execution_session_id_execution_sessions"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_evaluation_results_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["planning_session_id"], ["planning_sessions.id"], name=op.f("fk_evaluation_results_planning_session_id_planning_sessions"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["run_id"], ["evaluation_runs.id"], name=op.f("fk_evaluation_results_run_id_evaluation_runs"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workflow_run_id"], ["workflow_runs.id"], name=op.f("fk_evaluation_results_workflow_run_id_workflow_runs"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_results")),
        sa.UniqueConstraint("run_id", "case_id", name="uq_evaluation_results_run_case"),
    )
    op.create_index(op.f("ix_evaluation_results_run_id"), "evaluation_results", ["run_id"], unique=False)
    op.create_index(op.f("ix_evaluation_results_case_id"), "evaluation_results", ["case_id"], unique=False)
    op.create_index(op.f("ix_evaluation_results_owner_id"), "evaluation_results", ["owner_id"], unique=False)
    op.create_index(op.f("ix_evaluation_results_status"), "evaluation_results", ["status"], unique=False)
    op.create_index(op.f("ix_evaluation_results_workflow_run_id"), "evaluation_results", ["workflow_run_id"], unique=False)
    op.create_index(op.f("ix_evaluation_results_execution_session_id"), "evaluation_results", ["execution_session_id"], unique=False)
    op.create_index(op.f("ix_evaluation_results_planning_session_id"), "evaluation_results", ["planning_session_id"], unique=False)
    op.create_index(op.f("ix_evaluation_results_created_at"), "evaluation_results", ["created_at"], unique=False)
    op.create_index("ix_evaluation_results_owner_status", "evaluation_results", ["owner_id", "status"], unique=False)

    # 6. evaluation_metrics
    op.create_table(
        "evaluation_metrics",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("result_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("metric_name", sa.String(length=64), nullable=False),
        sa.Column(
            "scorer_type",
            sa.Enum(
                "EXACT_MATCH",
                "RULE_ASSERTION",
                "SCHEMA_VALIDATOR",
                "SEMANTIC_SIMILARITY",
                "LLM_JUDGE",
                "HUMAN_REVIEW",
                "OPERATIONAL",
                name="evaluation_scorer_type",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("score_value", sa.Float(), nullable=True),
        sa.Column("raw_value", sa.Float(), nullable=True),
        sa.Column("unit", sa.String(length=24), server_default=sa.text("'ratio'"), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("scorer_version", sa.String(length=32), server_default=sa.text("'v1'"), nullable=False),
        sa.Column("evaluator_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("score_value IS NULL OR (score_value >= 0.0 AND score_value <= 1.0)", name=op.f("ck_evaluation_metrics_score_unit_interval")),
        sa.ForeignKeyConstraint(["evaluator_user_id"], ["users.id"], name=op.f("fk_evaluation_metrics_evaluator_user_id_users"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_evaluation_metrics_owner_id_users"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["result_id"], ["evaluation_results.id"], name=op.f("fk_evaluation_metrics_result_id_evaluation_results"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_evaluation_metrics")),
    )
    op.create_index(op.f("ix_evaluation_metrics_result_id"), "evaluation_metrics", ["result_id"], unique=False)
    op.create_index(op.f("ix_evaluation_metrics_owner_id"), "evaluation_metrics", ["owner_id"], unique=False)
    op.create_index(op.f("ix_evaluation_metrics_scorer_type"), "evaluation_metrics", ["scorer_type"], unique=False)
    op.create_index("ix_evaluation_metrics_result_scorer", "evaluation_metrics", ["result_id", "scorer_type"], unique=False)
    op.create_index("ix_evaluation_metrics_owner_name", "evaluation_metrics", ["owner_id", "metric_name"], unique=False)

    # 7. benchmark_reports
    op.create_table(
        "benchmark_reports",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("owner_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("dataset_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("baseline_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("candidate_run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("comparison_json", sa.JSON(), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.ForeignKeyConstraint(["baseline_run_id"], ["evaluation_runs.id"], name=op.f("fk_benchmark_reports_baseline_run_id_evaluation_runs"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["candidate_run_id"], ["evaluation_runs.id"], name=op.f("fk_benchmark_reports_candidate_run_id_evaluation_runs"), ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["dataset_id"], ["evaluation_datasets.id"], name=op.f("fk_benchmark_reports_dataset_id_evaluation_datasets"), ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["owner_id"], ["users.id"], name=op.f("fk_benchmark_reports_owner_id_users"), ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_benchmark_reports")),
    )
    op.create_index(op.f("ix_benchmark_reports_owner_id"), "benchmark_reports", ["owner_id"], unique=False)
    op.create_index(op.f("ix_benchmark_reports_dataset_id"), "benchmark_reports", ["dataset_id"], unique=False)
    op.create_index(op.f("ix_benchmark_reports_baseline_run_id"), "benchmark_reports", ["baseline_run_id"], unique=False)
    op.create_index(op.f("ix_benchmark_reports_candidate_run_id"), "benchmark_reports", ["candidate_run_id"], unique=False)
    op.create_index("ix_benchmark_reports_owner_created", "benchmark_reports", ["owner_id", "created_at"], unique=False)


def downgrade() -> None:
    """Revert Phase 12 evaluation tables and reliability token/cost columns."""
    op.drop_index("ix_benchmark_reports_owner_created", table_name="benchmark_reports")
    op.drop_index(op.f("ix_benchmark_reports_candidate_run_id"), table_name="benchmark_reports")
    op.drop_index(op.f("ix_benchmark_reports_baseline_run_id"), table_name="benchmark_reports")
    op.drop_index(op.f("ix_benchmark_reports_dataset_id"), table_name="benchmark_reports")
    op.drop_index(op.f("ix_benchmark_reports_owner_id"), table_name="benchmark_reports")
    op.drop_table("benchmark_reports")

    op.drop_index("ix_evaluation_metrics_owner_name", table_name="evaluation_metrics")
    op.drop_index("ix_evaluation_metrics_result_scorer", table_name="evaluation_metrics")
    op.drop_index(op.f("ix_evaluation_metrics_scorer_type"), table_name="evaluation_metrics")
    op.drop_index(op.f("ix_evaluation_metrics_owner_id"), table_name="evaluation_metrics")
    op.drop_index(op.f("ix_evaluation_metrics_result_id"), table_name="evaluation_metrics")
    op.drop_table("evaluation_metrics")

    op.drop_index("ix_evaluation_results_owner_status", table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_created_at"), table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_planning_session_id"), table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_execution_session_id"), table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_workflow_run_id"), table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_status"), table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_owner_id"), table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_case_id"), table_name="evaluation_results")
    op.drop_index(op.f("ix_evaluation_results_run_id"), table_name="evaluation_results")
    op.drop_table("evaluation_results")

    op.drop_index("ix_evaluation_runs_owner_status", table_name="evaluation_runs")
    op.drop_index("ix_evaluation_runs_owner_exp_created", table_name="evaluation_runs")
    op.drop_index(op.f("ix_evaluation_runs_status"), table_name="evaluation_runs")
    op.drop_index(op.f("ix_evaluation_runs_experiment_id"), table_name="evaluation_runs")
    op.drop_index(op.f("ix_evaluation_runs_owner_id"), table_name="evaluation_runs")
    op.drop_table("evaluation_runs")

    op.drop_index("ix_evaluation_experiments_owner_dataset", table_name="evaluation_experiments")
    op.drop_index(op.f("ix_evaluation_experiments_config_hash"), table_name="evaluation_experiments")
    op.drop_index(op.f("ix_evaluation_experiments_dataset_id"), table_name="evaluation_experiments")
    op.drop_index(op.f("ix_evaluation_experiments_owner_id"), table_name="evaluation_experiments")
    op.drop_table("evaluation_experiments")

    op.drop_index("ix_evaluation_cases_dataset_active_cat", table_name="evaluation_cases")
    op.drop_index(op.f("ix_evaluation_cases_category"), table_name="evaluation_cases")
    op.drop_index(op.f("ix_evaluation_cases_owner_id"), table_name="evaluation_cases")
    op.drop_index(op.f("ix_evaluation_cases_dataset_id"), table_name="evaluation_cases")
    op.drop_table("evaluation_cases")

    op.drop_index("ix_evaluation_datasets_system_slug_ver_unique", table_name="evaluation_datasets")
    op.drop_index("ix_evaluation_datasets_owner_category", table_name="evaluation_datasets")
    op.drop_index(op.f("ix_evaluation_datasets_category"), table_name="evaluation_datasets")
    op.drop_index(op.f("ix_evaluation_datasets_owner_id"), table_name="evaluation_datasets")
    op.drop_table("evaluation_datasets")

    rel_cols = _existing_columns(
        "reliability_metric_events",
        offline_default={
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "usage_source",
            "estimated_cost_usd",
            "pricing_version",
        },
    )
    with op.batch_alter_table("reliability_metric_events") as batch_op:
        for col_name in (
            "pricing_version",
            "estimated_cost_usd",
            "usage_source",
            "total_tokens",
            "completion_tokens",
            "prompt_tokens",
        ):
            if col_name in rel_cols:
                batch_op.drop_column(col_name)
