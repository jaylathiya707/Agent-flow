"""Phase 12 Step 2 tests: Evaluation models, migration 0013, token usage capture, cost estimator, and offline seed."""

from pathlib import Path
import sys
import uuid

from alembic import command
from alembic.config import Config
import httpx
import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.evaluation import (  # noqa: E402
    PRICING_TABLE_VERSION,
    estimate_llm_cost,
    get_builtin_offline_benchmark,
)
from ai_engine.planner import (  # noqa: E402
    LLMNotConfiguredError,
    LLMRetryPolicy,
    LLMTokenUsage,
    NullLLMProvider,
    OpenAICompatibleLLMProvider,
)
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.models import (  # noqa: E402
    BenchmarkReport,
    EvaluationCase,
    EvaluationDataset,
    EvaluationDifficulty,
    EvaluationExecutionMode,
    EvaluationExperiment,
    EvaluationMetric,
    EvaluationResult,
    EvaluationResultStatus,
    EvaluationRun,
    EvaluationRunStatus,
    EvaluationScorerType,
    ExecutionSession,
    ExecutionStatus,
    FailureCategory,
    Project,
    ReliabilityComponent,
    ReliabilityMetricEvent,
    UsageSource,
    User,
)
from app.services.reliability_telemetry import record_reliability_event  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _make_cfg(db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture
def phase12_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    """Isolated SQLite database upgraded through 0013_phase12_evaluation."""
    db_file = tmp_path / "phase12_step2.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase12-step2-jwt-secret-key-32bytes!")
    get_settings.cache_clear()
    reset_db_state()

    cfg = _make_cfg(db_url)
    command.upgrade(cfg, "head")
    yield cfg
    get_settings.cache_clear()
    reset_db_state()


def _seed_user(email: str = "eval_owner@agentflow.dev") -> User:
    with get_session_factory()() as db:
        u = User(
            full_name="Evaluation Owner",
            email=email,
            password_hash="not-a-real-hash",
            is_active=True,
        )
        db.add(u)
        db.commit()
        db.refresh(u)
        return u


# ---------------------------------------------------------------------------
# 1. Migration 0013 Upgrade, Downgrade & PostgreSQL Offline SQL
# ---------------------------------------------------------------------------


def test_migration_0013_upgrade_downgrade_and_postgres_sql_generation(
    phase12_db: Config,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Verify 0013 tables, telemetry columns, downgrade reversibility, and PostgreSQL offline DDL."""
    with get_session_factory()() as db:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        assert {
            "evaluation_datasets",
            "evaluation_cases",
            "evaluation_experiments",
            "evaluation_runs",
            "evaluation_results",
            "evaluation_metrics",
            "benchmark_reports",
        }.issubset(tables)

        rel_cols = {c["name"] for c in inspector.get_columns("reliability_metric_events")}
        assert {
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
            "usage_source",
            "estimated_cost_usd",
            "pricing_version",
        }.issubset(rel_cols)

    # Downgrade 0013 -> 0012 preserves all Phase 1-11 tables cleanly
    command.downgrade(phase12_db, "0012_phase11_reliability")
    reset_db_state()
    with get_session_factory()() as db:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        assert "reliability_metric_events" in tables
        assert "evaluation_datasets" not in tables
        assert "benchmark_reports" not in tables
        rel_cols = {c["name"] for c in inspector.get_columns("reliability_metric_events")}
        assert "prompt_tokens" not in rel_cols

    # Re-upgrade cleanly 0012 -> head (0013)
    command.upgrade(phase12_db, "head")

    # Verify PostgreSQL offline DDL renders cleanly without error
    pg_cfg = _make_cfg("postgresql+psycopg://postgres:dummy@localhost:5432/agentflow")
    command.upgrade(pg_cfg, "0012_phase11_reliability:0013_phase12_evaluation", sql=True)
    command.downgrade(pg_cfg, "0013_phase12_evaluation:0012_phase11_reliability", sql=True)
    captured = capsys.readouterr().out
    assert "CREATE TABLE evaluation_datasets" in captured
    assert "DROP TABLE benchmark_reports" in captured


# ---------------------------------------------------------------------------
# 2. ORM Models, Foreign Keys, Unique & Numeric Constraints, Redaction
# ---------------------------------------------------------------------------


def test_evaluation_models_relationships_constraints_and_redaction(
    phase12_db: Config,
) -> None:
    """Verify full evaluation model graph, duplicate-result rejection, score bounds, SET NULL FKs, and redaction."""
    owner = _seed_user("eval_model@agentflow.dev")
    secret_tok = "sk-live-secret-never-store-12345"
    secret_cipher = "AES256GCM:v1:encryptedblobpayload=="

    with get_session_factory()() as db:
        proj = Project(owner_id=owner.id, name="Eval Target Project", description="Phase 12")
        db.add(proj)
        db.flush()

        exec_sess = ExecutionSession(
            owner_id=owner.id,
            project_id=proj.id,
            status=ExecutionStatus.SUCCEEDED,
            total_tasks=1,
            completed_tasks=1,
            task_specs_json=[],
            structured_output_json={},
        )
        db.add(exec_sess)
        db.flush()

        dataset = EvaluationDataset(
            owner_id=owner.id,
            name="Core Offline Suite",
            slug="core-offline",
            description=f"Dataset avoiding {secret_tok}",
            version=1,
            category="EXECUTION",
            is_system=False,
            metadata_json={"api_key": secret_tok, "safe_note": "ok"},
        )
        db.add(dataset)
        db.flush()
        assert secret_tok not in dataset.description
        assert dataset.metadata_json["api_key"] == "[REDACTED]"

        case = EvaluationCase(
            dataset_id=dataset.id,
            owner_id=owner.id,
            case_key="calc_1",
            title="Basic Multiply",
            category="CALCULATION",
            difficulty=EvaluationDifficulty.EASY,
            input_payload_json={"expression": "6 * 7", "encrypted_arguments": secret_cipher},
            expected_output_json={"result": 42},
            validation_rules_json={"numeric_tolerance": 1e-6},
            scoring_profile="EXACT_MATCH_AND_RULE",
            has_ground_truth=True,
        )
        db.add(case)
        db.flush()
        assert case.input_payload_json["encrypted_arguments"] == "[REDACTED]"

        exp = EvaluationExperiment(
            owner_id=owner.id,
            dataset_id=dataset.id,
            name="Sequential Baseline",
            experiment_version=1,
            execution_mode=EvaluationExecutionMode.SEQUENTIAL_EXECUTION,
            config_snapshot_json={"provider": "deterministic_fallback", "token": secret_tok},
            config_hash="a" * 64,
        )
        db.add(exp)
        db.flush()
        assert exp.config_snapshot_json["token"] == "[REDACTED]"

        run_base = EvaluationRun(
            owner_id=owner.id,
            experiment_id=exp.id,
            status=EvaluationRunStatus.COMPLETED,
            repeat_index=1,
            config_hash=exp.config_hash,
            total_cases=1,
            completed_cases=1,
            passed_cases=1,
            failed_cases=0,
            total_duration_ms=15.5,
            total_tokens=0,
            estimated_cost_usd=0.0,
            pricing_version=PRICING_TABLE_VERSION,
        )
        run_cand = EvaluationRun(
            owner_id=owner.id,
            experiment_id=exp.id,
            status=EvaluationRunStatus.COMPLETED,
            repeat_index=2,
            config_hash=exp.config_hash,
            total_cases=1,
            completed_cases=1,
            passed_cases=1,
            failed_cases=0,
            total_duration_ms=12.0,
            total_tokens=None,
            estimated_cost_usd=None,
        )
        db.add_all([run_base, run_cand])
        db.flush()

        res1 = EvaluationResult(
            run_id=run_base.id,
            case_id=case.id,
            owner_id=owner.id,
            status=EvaluationResultStatus.PASSED,
            execution_session_id=exec_sess.id,
            actual_output_json={"result": 42, "note": f"Bearer {secret_tok}"},
            duration_ms=15.5,
            retry_count=0,
            tool_success_count=1,
            tool_failure_count=0,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            usage_source=UsageSource.FALLBACK_ZERO,
            estimated_cost_usd=0.0,
            pricing_version=PRICING_TABLE_VERSION,
        )
        db.add(res1)
        db.flush()
        assert secret_tok not in str(res1.actual_output_json)

        m1 = EvaluationMetric(
            result_id=res1.id,
            owner_id=owner.id,
            metric_name="exact_match",
            scorer_type=EvaluationScorerType.EXACT_MATCH,
            score_value=1.0,
            raw_value=1.0,
            unit="ratio",
            passed=True,
            rationale=f"Matched cleanly {secret_cipher}",
            scorer_version="v1",
        )
        db.add(m1)
        db.flush()
        assert secret_cipher not in (m1.rationale or "")

        report = BenchmarkReport(
            owner_id=owner.id,
            dataset_id=dataset.id,
            baseline_run_id=run_base.id,
            candidate_run_id=run_cand.id,
            title="Baseline vs Repeat",
            comparison_json={"duration_delta_ms": -3.5},
        )
        db.add(report)
        db.commit()

        # Duplicate EvaluationResult for same (run_id, case_id) MUST fail
        dup_res = EvaluationResult(
            run_id=run_base.id,
            case_id=case.id,
            owner_id=owner.id,
            status=EvaluationResultStatus.PASSED,
            actual_output_json={},
        )
        db.add(dup_res)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        # Score > 1.0 violates CheckConstraint
        bad_metric = EvaluationMetric(
            result_id=res1.id,
            owner_id=owner.id,
            metric_name="bad_score",
            scorer_type=EvaluationScorerType.EXACT_MATCH,
            score_value=1.5,
        )
        db.add(bad_metric)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

        # Deleting ExecutionSession preserves EvaluationResult via ON DELETE SET NULL
        db.execute(text("PRAGMA foreign_keys=ON"))
        db.delete(exec_sess)
        db.commit()
        db.expire_all()
        surviving_res = db.get(EvaluationResult, res1.id)
        assert surviving_res is not None
        assert surviving_res.execution_session_id is None


# ---------------------------------------------------------------------------
# 3. Token Usage Capture, NullProvider Compatibility & Telemetry Storage
# ---------------------------------------------------------------------------


def test_llm_token_usage_capture_missing_malformed_and_null_provider(
    phase12_db: Config,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify valid usage capture, derived totals, missing/malformed handling, NullLLMProvider, and DB telemetry."""
    null_provider = NullLLMProvider()
    assert null_provider.last_usage == LLMTokenUsage(
        prompt_tokens=0,
        completion_tokens=0,
        total_tokens=0,
        usage_source="FALLBACK_ZERO",
    )
    with pytest.raises(LLMNotConfiguredError):
        null_provider.generate_structured_plan("Goal", max_tasks=3, timeout_seconds=1.0)

    responses: list[dict] = [
        # 1. Complete valid usage
        {
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 45, "total_tokens": 165},
        },
        # 2. Missing total_tokens derived cleanly
        {
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 50, "completion_tokens": 25},
        },
        # 3. Missing usage block -> UNAVAILABLE (no fabricated zeros)
        {
            "choices": [{"message": {"content": '{"ok": true}'}}],
        },
        # 4. Malformed negative/bool usage -> UNAVAILABLE
        {
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": -5, "completion_tokens": True},
        },
    ]

    class _MockResp:
        status_code = 200
        headers: dict = {}

        def __init__(self, payload: dict):
            self._payload = payload

        def json(self) -> dict:
            return self._payload

    class _MockClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, *args, **kwargs):
            return _MockResp(responses.pop(0))

    monkeypatch.setattr(httpx, "Client", _MockClient)
    telemetry_events: list[dict] = []
    provider = OpenAICompatibleLLMProvider(
        api_key="sk-secret-eval-token",
        provider_name="openai",
        model_name="gpt-4o-mini",
        retry_policy=LLMRetryPolicy(max_attempts=1),
        telemetry_hook=telemetry_events.append,
    )

    out1 = provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=5.0)
    assert out1 == {"ok": True}
    assert provider.last_usage == LLMTokenUsage(
        prompt_tokens=120, completion_tokens=45, total_tokens=165, usage_source="PROVIDER"
    )

    provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=5.0)
    assert provider.last_usage == LLMTokenUsage(
        prompt_tokens=50, completion_tokens=25, total_tokens=75, usage_source="PROVIDER"
    )

    provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=5.0)
    assert provider.last_usage == LLMTokenUsage(
        prompt_tokens=None, completion_tokens=None, total_tokens=None, usage_source="UNAVAILABLE"
    )

    provider.generate_structured_json(system_prompt="s", user_prompt="u", timeout_seconds=5.0)
    assert provider.last_usage == LLMTokenUsage(
        prompt_tokens=None, completion_tokens=None, total_tokens=None, usage_source="UNAVAILABLE"
    )

    # Secrets must never appear in telemetry hook payloads
    assert "sk-secret-eval-token" not in str(telemetry_events)

    # Persist usage into ReliabilityMetricEvent via existing telemetry service
    owner = _seed_user("tel_usage@agentflow.dev")
    cost_ok = estimate_llm_cost(
        provider="openai",
        model_name="gpt-4o-mini",
        prompt_tokens=120,
        completion_tokens=45,
        usage_source="PROVIDER",
    )
    with get_session_factory()() as db:
        ev = record_reliability_event(
            db,
            owner_id=owner.id,
            component=ReliabilityComponent.LLM,
            operation="llm_call:openai",
            status="SUCCEEDED",
            failure_category=FailureCategory.NONE,
            prompt_tokens=120,
            completion_tokens=45,
            total_tokens=165,
            usage_source="PROVIDER",
            estimated_cost_usd=cost_ok.estimated_cost_usd,
            pricing_version=cost_ok.pricing_version,
            commit=True,
        )
        assert ev is not None
        loaded = db.scalar(select(ReliabilityMetricEvent).where(ReliabilityMetricEvent.id == ev.id))
        assert loaded is not None
        assert loaded.prompt_tokens == 120
        assert loaded.completion_tokens == 45
        assert loaded.total_tokens == 165
        assert loaded.usage_source == "PROVIDER"
        assert loaded.estimated_cost_usd == cost_ok.estimated_cost_usd
        assert loaded.pricing_version == PRICING_TABLE_VERSION


# ---------------------------------------------------------------------------
# 4. Cost Estimation & Offline Benchmark Seed Tests
# ---------------------------------------------------------------------------


def test_cost_estimation_foundation_and_unknown_pricing() -> None:
    """Cost estimation preserves unknown pricing as None and zero for offline fallback."""
    known = estimate_llm_cost(
        provider="openai",
        model_name="gpt-4o-mini-2026-01",
        prompt_tokens=1_000_000,
        completion_tokens=1_000_000,
        usage_source="PROVIDER",
    )
    assert known.is_estimated is True
    assert known.pricing_version == PRICING_TABLE_VERSION
    assert known.estimated_cost_usd == pytest.approx(0.75)

    unknown_model = estimate_llm_cost(
        provider="custom_vllm",
        model_name="llama-3-custom",
        prompt_tokens=500,
        completion_tokens=200,
        usage_source="PROVIDER",
    )
    assert unknown_model.is_estimated is False
    assert unknown_model.estimated_cost_usd is None
    assert unknown_model.pricing_version is None

    missing_tokens = estimate_llm_cost(
        provider="openai",
        model_name="gpt-4o-mini",
        prompt_tokens=None,
        completion_tokens=100,
        usage_source="UNAVAILABLE",
    )
    assert missing_tokens.is_estimated is False
    assert missing_tokens.estimated_cost_usd is None

    fallback = estimate_llm_cost(
        provider="deterministic_fallback",
        model_name=None,
        prompt_tokens=0,
        completion_tokens=0,
        usage_source="FALLBACK_ZERO",
    )
    assert fallback.is_estimated is True
    assert fallback.estimated_cost_usd == 0.0
    assert fallback.pricing_version == PRICING_TABLE_VERSION


def test_builtin_offline_benchmark_seed_is_safe_deterministic_and_honest() -> None:
    """Built-in benchmark uses offline safe tools only and explicitly distinguishes ground truth."""
    seed = get_builtin_offline_benchmark()
    assert seed.slug == "agentflow-offline-core"
    assert seed.version == 1
    assert len(seed.cases) >= 7

    keys = {c.case_key for c in seed.cases}
    assert len(keys) == len(seed.cases)

    forbidden_tools = {"http_api_post", "http_api_get", "web_search", "workspace_write_file"}
    for case in seed.cases:
        tool_name = case.input_payload.get("tool_name")
        assert tool_name not in forbidden_tools
        if not case.has_ground_truth:
            assert case.expected_output is None
        else:
            assert case.expected_output is not None

    # Confirm explicit planning/research cases exist without fabricated ground truth
    non_gt = [c for c in seed.cases if not c.has_ground_truth]
    assert {c.category for c in non_gt} >= {"PLANNING", "RESEARCH"}
