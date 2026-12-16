"""SQLAlchemy ORM models for Phase 12 Evaluation, Benchmarking & Performance Intelligence."""

from datetime import datetime
from typing import TYPE_CHECKING, Any
import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum as SqlEnum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from app.db.base import Base, TimestampMixin, utc_now
from app.models.enums import (
    EvaluationDifficulty,
    EvaluationExecutionMode,
    EvaluationResultStatus,
    EvaluationRunStatus,
    EvaluationScorerType,
    UsageSource,
)
from app.models.reliability import (
    sanitize_reliability_metadata,
    sanitize_reliability_text,
)

if TYPE_CHECKING:
    from app.models.execution import ExecutionSession
    from app.models.planner import PlanningSession
    from app.models.user import User
    from app.models.workflow import WorkflowRun


def _enum_type(enum_cls: type[Any], *, name: str, length: int = 32) -> SqlEnum:
    return SqlEnum(
        enum_cls,
        name=name,
        native_enum=False,
        length=length,
        values_callable=lambda cls: [member.value for member in cls],
    )


class EvaluationDataset(Base, TimestampMixin):
    """Versioned collection of reproducible evaluation test cases."""

    __tablename__ = "evaluation_datasets"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "slug",
            "version",
            name="uq_evaluation_datasets_owner_slug_ver",
        ),
        Index(
            "ix_evaluation_datasets_system_slug_ver_unique",
            "slug",
            "version",
            unique=True,
            sqlite_where=text("owner_id IS NULL"),
            postgresql_where=text("owner_id IS NULL"),
        ),
        Index("ix_evaluation_datasets_owner_category", "owner_id", "category"),
        CheckConstraint("version >= 1", name="version_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    category: Mapped[str] = mapped_column(
        String(64),
        default="GENERAL",
        server_default=text("'GENERAL'"),
        index=True,
        nullable=False,
    )
    is_system: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )

    owner: Mapped["User | None"] = relationship(
        foreign_keys=[owner_id],
        back_populates="evaluation_datasets",
    )
    cases: Mapped[list["EvaluationCase"]] = relationship(
        back_populates="dataset",
        cascade="all, delete-orphan",
        order_by="EvaluationCase.case_key",
    )
    experiments: Mapped[list["EvaluationExperiment"]] = relationship(
        back_populates="dataset",
    )

    @validates("name", "slug", "description", "category")
    def _validate_text(self, key: str, value: str) -> str:
        cleaned = sanitize_reliability_text(value)
        if key == "name":
            return cleaned[:160]
        if key == "slug":
            return cleaned[:120]
        if key == "category":
            return cleaned[:64]
        return cleaned

    @validates("metadata_json")
    def _validate_meta(self, _key: str, value: Any) -> dict[str, Any]:
        cleaned = sanitize_reliability_metadata(value or {})
        return cleaned if isinstance(cleaned, dict) else {}


class EvaluationCase(Base, TimestampMixin):
    """Single repeatable benchmark case with explicit ground-truth flag and assertions."""

    __tablename__ = "evaluation_cases"
    __table_args__ = (
        UniqueConstraint("dataset_id", "case_key", name="uq_evaluation_cases_dataset_key"),
        Index("ix_evaluation_cases_dataset_active_cat", "dataset_id", "is_active", "category"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_datasets.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    case_key: Mapped[str] = mapped_column(String(100), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(
        String(64),
        default="GENERAL",
        server_default=text("'GENERAL'"),
        index=True,
        nullable=False,
    )
    difficulty: Mapped[EvaluationDifficulty] = mapped_column(
        _enum_type(EvaluationDifficulty, name="evaluation_difficulty", length=24),
        default=EvaluationDifficulty.MEDIUM,
        server_default=text("'MEDIUM'"),
        nullable=False,
    )
    input_payload_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    expected_output_json: Mapped[dict[str, Any] | None] = mapped_column(
        JSON,
        nullable=True,
    )
    validation_rules_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    scoring_profile: Mapped[str] = mapped_column(
        String(48),
        default="RULE_ONLY",
        server_default=text("'RULE_ONLY'"),
        nullable=False,
    )
    has_ground_truth: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        default=True,
        server_default=text("true"),
        nullable=False,
    )

    dataset: Mapped["EvaluationDataset"] = relationship(back_populates="cases")

    @validates("case_key", "title", "category", "scoring_profile")
    def _validate_text(self, key: str, value: str) -> str:
        cleaned = sanitize_reliability_text(value)
        if key == "case_key":
            return cleaned[:100]
        if key == "title":
            return cleaned[:200]
        if key == "category":
            return cleaned[:64]
        return cleaned[:48]

    @validates("input_payload_json", "expected_output_json", "validation_rules_json")
    def _validate_json(self, key: str, value: Any) -> dict[str, Any] | None:
        if value is None and key == "expected_output_json":
            return None
        cleaned = sanitize_reliability_metadata(value or {})
        return cleaned if isinstance(cleaned, dict) else {}


class EvaluationExperiment(Base, TimestampMixin):
    """Versioned experiment definition binding a dataset and frozen configuration hash."""

    __tablename__ = "evaluation_experiments"
    __table_args__ = (
        UniqueConstraint(
            "owner_id",
            "name",
            "experiment_version",
            name="uq_evaluation_experiments_owner_name_ver",
        ),
        Index("ix_evaluation_experiments_owner_dataset", "owner_id", "dataset_id"),
        CheckConstraint("experiment_version >= 1", name="experiment_version_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_datasets.id", ondelete="RESTRICT"),
        index=True,
        nullable=False,
    )
    baseline_experiment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_experiments.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    experiment_version: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    execution_mode: Mapped[EvaluationExecutionMode] = mapped_column(
        _enum_type(EvaluationExecutionMode, name="evaluation_execution_mode", length=32),
        nullable=False,
    )
    config_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    config_hash: Mapped[str] = mapped_column(
        String(64),
        index=True,
        nullable=False,
    )

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="evaluation_experiments",
    )
    dataset: Mapped["EvaluationDataset"] = relationship(back_populates="experiments")
    baseline_experiment: Mapped["EvaluationExperiment | None"] = relationship(
        remote_side=[id],
    )
    runs: Mapped[list["EvaluationRun"]] = relationship(
        back_populates="experiment",
        cascade="all, delete-orphan",
        order_by="EvaluationRun.created_at",
    )

    @validates("name", "description")
    def _validate_text(self, key: str, value: str) -> str:
        cleaned = sanitize_reliability_text(value)
        return cleaned[:160] if key == "name" else cleaned

    @validates("config_snapshot_json")
    def _validate_cfg(self, _key: str, value: Any) -> dict[str, Any]:
        cleaned = sanitize_reliability_metadata(value or {})
        return cleaned if isinstance(cleaned, dict) else {}


class EvaluationRun(Base, TimestampMixin):
    """Single reproducible execution of an EvaluationExperiment."""

    __tablename__ = "evaluation_runs"
    __table_args__ = (
        Index("ix_evaluation_runs_owner_exp_created", "owner_id", "experiment_id", "created_at"),
        Index("ix_evaluation_runs_owner_status", "owner_id", "status"),
        CheckConstraint("repeat_index >= 1", name="repeat_index_positive"),
        CheckConstraint("total_cases >= 0", name="total_cases_non_negative"),
        CheckConstraint("completed_cases >= 0", name="completed_cases_non_negative"),
        CheckConstraint("passed_cases >= 0", name="passed_cases_non_negative"),
        CheckConstraint("failed_cases >= 0", name="failed_cases_non_negative"),
        CheckConstraint("total_duration_ms >= 0.0", name="total_duration_non_negative"),
        CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name="total_tokens_non_negative"),
        CheckConstraint(
            "estimated_cost_usd IS NULL OR estimated_cost_usd >= 0.0",
            name="estimated_cost_non_negative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_experiments.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    status: Mapped[EvaluationRunStatus] = mapped_column(
        _enum_type(EvaluationRunStatus, name="evaluation_run_status", length=24),
        default=EvaluationRunStatus.PENDING,
        server_default=text("'PENDING'"),
        index=True,
        nullable=False,
    )
    repeat_index: Mapped[int] = mapped_column(
        Integer,
        default=1,
        server_default=text("1"),
        nullable=False,
    )
    config_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    total_cases: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    completed_cases: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    passed_cases: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    failed_cases: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    total_duration_ms: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        server_default=text("0"),
        nullable=False,
    )
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    pricing_version: Mapped[str | None] = mapped_column(String(48), nullable=True)
    summary_metrics_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="evaluation_runs",
    )
    experiment: Mapped["EvaluationExperiment"] = relationship(back_populates="runs")
    results: Mapped[list["EvaluationResult"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
        order_by="EvaluationResult.created_at",
    )

    @validates("error_message")
    def _validate_err(self, _key: str, value: str | None) -> str | None:
        return sanitize_reliability_text(value) if value is not None else None

    @validates("summary_metrics_json")
    def _validate_summary(self, _key: str, value: Any) -> dict[str, Any]:
        cleaned = sanitize_reliability_metadata(value or {})
        return cleaned if isinstance(cleaned, dict) else {}


class EvaluationResult(Base):
    """Per-case outcome linking cleanly to existing Workflow/Execution/Planning records."""

    __tablename__ = "evaluation_results"
    __table_args__ = (
        UniqueConstraint("run_id", "case_id", name="uq_evaluation_results_run_case"),
        Index("ix_evaluation_results_owner_status", "owner_id", "status"),
        CheckConstraint("duration_ms >= 0.0", name="duration_non_negative"),
        CheckConstraint("retry_count >= 0", name="retry_count_non_negative"),
        CheckConstraint("tool_success_count >= 0", name="tool_success_non_negative"),
        CheckConstraint("tool_failure_count >= 0", name="tool_failure_non_negative"),
        CheckConstraint("prompt_tokens IS NULL OR prompt_tokens >= 0", name="prompt_tokens_non_neg"),
        CheckConstraint(
            "completion_tokens IS NULL OR completion_tokens >= 0",
            name="completion_tokens_non_neg",
        ),
        CheckConstraint("total_tokens IS NULL OR total_tokens >= 0", name="total_tokens_non_neg"),
        CheckConstraint(
            "estimated_cost_usd IS NULL OR estimated_cost_usd >= 0.0",
            name="result_cost_non_neg",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    case_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_cases.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    status: Mapped[EvaluationResultStatus] = mapped_column(
        _enum_type(EvaluationResultStatus, name="evaluation_result_status", length=24),
        index=True,
        nullable=False,
    )
    workflow_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("workflow_runs.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    execution_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("execution_sessions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    planning_session_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("planning_sessions.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    actual_output_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    duration_ms: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        server_default=text("0"),
        nullable=False,
    )
    retry_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    tool_success_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    tool_failure_count: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default=text("0"),
        nullable=False,
    )
    approval_triggered: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default=text("false"),
        nullable=False,
    )
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    usage_source: Mapped[UsageSource | None] = mapped_column(
        _enum_type(UsageSource, name="usage_source", length=24),
        nullable=True,
    )
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    pricing_version: Mapped[str | None] = mapped_column(String(48), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        index=True,
        nullable=False,
    )

    run: Mapped["EvaluationRun"] = relationship(back_populates="results")
    case: Mapped["EvaluationCase"] = relationship()
    workflow_run: Mapped["WorkflowRun | None"] = relationship()
    execution_session: Mapped["ExecutionSession | None"] = relationship()
    planning_session: Mapped["PlanningSession | None"] = relationship()
    metrics: Mapped[list["EvaluationMetric"]] = relationship(
        back_populates="result",
        cascade="all, delete-orphan",
        order_by="EvaluationMetric.created_at",
    )

    @validates("actual_output_json")
    def _validate_actual(self, _key: str, value: Any) -> dict[str, Any]:
        cleaned = sanitize_reliability_metadata(value or {})
        return cleaned if isinstance(cleaned, dict) else {}

    @validates("error_code")
    def _validate_code(self, _key: str, value: str | None) -> str | None:
        return sanitize_reliability_text(value)[:64] if value is not None else None


class EvaluationMetric(Base):
    """Disaggregated per-dimension evaluation score attached to an EvaluationResult."""

    __tablename__ = "evaluation_metrics"
    __table_args__ = (
        Index("ix_evaluation_metrics_result_scorer", "result_id", "scorer_type"),
        Index("ix_evaluation_metrics_owner_name", "owner_id", "metric_name"),
        CheckConstraint(
            "score_value IS NULL OR (score_value >= 0.0 AND score_value <= 1.0)",
            name="score_unit_interval",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    result_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_results.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    metric_name: Mapped[str] = mapped_column(String(64), nullable=False)
    scorer_type: Mapped[EvaluationScorerType] = mapped_column(
        _enum_type(EvaluationScorerType, name="evaluation_scorer_type", length=32),
        index=True,
        nullable=False,
    )
    score_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    raw_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    unit: Mapped[str] = mapped_column(
        String(24),
        default="ratio",
        server_default=text("'ratio'"),
        nullable=False,
    )
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    scorer_version: Mapped[str] = mapped_column(
        String(32),
        default="v1",
        server_default=text("'v1'"),
        nullable=False,
    )
    evaluator_user_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    result: Mapped["EvaluationResult"] = relationship(back_populates="metrics")

    @validates("metric_name", "unit", "rationale", "scorer_version")
    def _validate_text(self, key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = sanitize_reliability_text(value)
        if key == "metric_name":
            return cleaned[:64]
        if key == "unit":
            return cleaned[:24]
        if key == "scorer_version":
            return cleaned[:32]
        return cleaned


class BenchmarkReport(Base):
    """Immutable comparative benchmark report contrasting baseline and candidate runs."""

    __tablename__ = "benchmark_reports"
    __table_args__ = (
        Index("ix_benchmark_reports_owner_created", "owner_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    dataset_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_datasets.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    baseline_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    candidate_run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    comparison_json: Mapped[dict[str, Any]] = mapped_column(
        JSON,
        default=dict,
        nullable=False,
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        server_default=func.now(),
        nullable=False,
    )

    owner: Mapped["User"] = relationship(
        foreign_keys=[owner_id],
        back_populates="benchmark_reports",
    )
    dataset: Mapped["EvaluationDataset | None"] = relationship()
    baseline_run: Mapped["EvaluationRun"] = relationship(foreign_keys=[baseline_run_id])
    candidate_run: Mapped["EvaluationRun"] = relationship(foreign_keys=[candidate_run_id])

    @validates("title", "notes")
    def _validate_text(self, key: str, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = sanitize_reliability_text(value)
        return cleaned[:200] if key == "title" else cleaned

    @validates("comparison_json")
    def _validate_cmp(self, _key: str, value: Any) -> dict[str, Any]:
        cleaned = sanitize_reliability_metadata(value or {})
        return cleaned if isinstance(cleaned, dict) else {}


__all__ = [
    "BenchmarkReport",
    "EvaluationCase",
    "EvaluationDataset",
    "EvaluationExperiment",
    "EvaluationMetric",
    "EvaluationResult",
    "EvaluationRun",
]
