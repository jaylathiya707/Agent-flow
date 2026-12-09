"""Phase 10 Step 1 tests: Governance ORM models, Migration 0011, Risk Classifier, and Policies."""

from contextlib import redirect_stdout
from datetime import datetime, timezone
import io
from pathlib import Path
import sys
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    GovernanceNotificationType,
    RiskLevel,
)
from app.models.governance import (  # noqa: E402
    ApprovalAuditLog,
    ApprovalPolicy,
    ApprovalRequest,
    GovernanceNotification,
)
from app.models.user import User  # noqa: E402
from app.services.approval_policy_service import (  # noqa: E402
    PolicySafetyViolationError,
    ensure_system_default_policy,
    evaluate_approval_policy,
    resolve_applicable_policy,
    upsert_approval_policy,
)
from app.services.risk_classifier import classify_action_risk  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


def _alembic_config(db_url: str) -> Config:
    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    return cfg


@pytest.fixture
def phase10_db_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """Isolated SQLite database migrated to Alembic head (0011)."""
    db_file = tmp_path / "phase10_governance.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase10-test-jwt-secret-key-at-least-32chars")
    get_settings.cache_clear()
    reset_db_state()

    command.upgrade(_alembic_config(db_url), "head")
    yield db_url
    reset_db_state()


def _create_user(db, email: str = "gov-owner@example.com") -> User:
    user = User(
        email=email,
        full_name="Governance Tester",
        password_hash="not-used-in-orm-test",
    )
    db.add(user)
    db.flush()
    return user


# ---------------------------------------------------------------------------
# 1. Migration 0011 upgrade & downgrade verification
# ---------------------------------------------------------------------------


def test_migration_0011_upgrade_and_downgrade_reversible(phase10_db_url: str) -> None:
    session_factory = get_session_factory()
    with session_factory() as db:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        assert {
            "approval_policies",
            "approval_requests",
            "approval_audit_logs",
            "governance_notifications",
        }.issubset(tables)

        plan_cols = {c["name"] for c in inspector.get_columns("planning_sessions")}
        assert {"approved_at", "approved_by_user_id", "rejection_reason"}.issubset(plan_cols)

        exec_cols = {c["name"] for c in inspector.get_columns("execution_sessions")}
        assert {"approval_reason", "approved_at", "approved_by_user_id"}.issubset(exec_cols)

        wf_cols = {c["name"] for c in inspector.get_columns("workflow_runs")}
        assert {
            "approval_reason",
            "approved_at",
            "approved_by_user_id",
            "claim_id",
            "claim_acquired_at",
            "claim_expires_at",
        }.issubset(wf_cols)

        tool_exec_cols = {c["name"] for c in inspector.get_columns("external_tool_executions")}
        assert "encrypted_arguments" in tool_exec_cols

    # Downgrade cleanly back to 0010 and re-upgrade to head.
    reset_db_state()
    command.downgrade(_alembic_config(phase10_db_url), "0010_phase9_sec_hardening")

    with get_session_factory()() as db:
        inspector = inspect(db.bind)
        tables = set(inspector.get_table_names())
        assert "approval_policies" not in tables
        assert "approval_requests" not in tables
        assert "approval_audit_logs" not in tables
        assert "governance_notifications" not in tables
        # Pre-existing Phase 1-9 tables remain intact.
        assert {"users", "planning_sessions", "execution_sessions", "workflow_runs"}.issubset(tables)
        assert "rejection_reason" in {c["name"] for c in inspector.get_columns("workflow_runs")}
        assert "claim_id" not in {c["name"] for c in inspector.get_columns("workflow_runs")}
        assert "rejection_reason" not in {c["name"] for c in inspector.get_columns("planning_sessions")}
        assert "encrypted_arguments" not in {
            c["name"] for c in inspector.get_columns("external_tool_executions")
        }

    reset_db_state()
    command.upgrade(_alembic_config(phase10_db_url), "head")

    # Verify PostgreSQL offline SQL generation (both upgrade and downgrade 0010 <-> 0011)
    pg_url = "postgresql+psycopg://postgres:postgres@localhost:5432/agentflow"
    pg_up_buf = io.StringIO()
    pg_up_cfg = Config(str(ALEMBIC_INI))
    pg_up_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    pg_up_cfg.set_main_option("sqlalchemy.url", pg_url)
    with redirect_stdout(pg_up_buf):
        command.upgrade(pg_up_cfg, "0010_phase9_sec_hardening:0011_phase10_hitl_governance", sql=True)
    up_sql = pg_up_buf.getvalue()
    assert "CREATE TABLE approval_requests" in up_sql
    assert "ALTER TABLE external_tool_executions ADD COLUMN encrypted_arguments TEXT" in up_sql
    assert "claim_expires_at" in up_sql

    pg_down_buf = io.StringIO()
    pg_down_cfg = Config(str(ALEMBIC_INI))
    pg_down_cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    pg_down_cfg.set_main_option("sqlalchemy.url", pg_url)
    with redirect_stdout(pg_down_buf):
        command.downgrade(pg_down_cfg, "0011_phase10_hitl_governance:0010_phase9_sec_hardening", sql=True)
    down_sql = pg_down_buf.getvalue()
    assert "ALTER TABLE external_tool_executions DROP COLUMN encrypted_arguments" in down_sql
    assert "DROP TABLE approval_policies" in down_sql


# ---------------------------------------------------------------------------
# 2. Enum serialization, ORM models, uniqueness & sanitization
# ---------------------------------------------------------------------------


def test_orm_models_enum_serialization_and_audit_preservation(phase10_db_url: str) -> None:
    with get_session_factory()() as db:
        user = _create_user(db)
        policy = ensure_system_default_policy(db)
        risk = classify_action_risk(
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="http_api_post",
            arguments={"url": "https://api.example.com/orders", "headers": {"Authorization": "Bearer s3cr3t"}},
        )
        evaluation = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=risk,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="http_api_post",
        )

        entity_id = uuid.uuid4()
        req = ApprovalRequest(
            owner_id=user.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=entity_id,
            status=ApprovalStatus.PENDING,
            risk_level=risk.risk_level,
            risk_score=risk.risk_score,
            risk_factors_json=risk.risk_factors,
            policy_id=policy.id,
            policy_snapshot_json=evaluation.copy_snapshot(),
            requested_by_agent="execution_agent",
            action_spec_hash="a" * 64,
            redacted_payload_json={"url": "https://api.example.com/orders"},
            expires_at=evaluation.expires_at,
        )
        db.add(req)
        db.flush()

        audit = ApprovalAuditLog(
            owner_id=user.id,
            approval_request_id=req.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=entity_id,
            event_type=ApprovalAuditEventType.CREATED,
            risk_level=risk.risk_level,
            action_spec_hash=req.action_spec_hash,
            requested_by_agent="execution_agent",
            details_json={"snapshot_version": evaluation.policy_version},
        )
        notif = GovernanceNotification(
            owner_id=user.id,
            approval_request_id=req.id,
            notification_type=GovernanceNotificationType.APPROVAL_REQUIRED,
            severity="CRITICAL",
            title="Approval needed with Authorization: Bearer super-secret-jwt",
            message="Please review https://api.example.com/orders?api_key=leak-me before running.",
        )
        db.add_all([audit, notif])
        db.commit()

        loaded_req = db.scalar(select(ApprovalRequest).where(ApprovalRequest.id == req.id))
        assert loaded_req is not None
        assert loaded_req.entity_type == ApprovalEntityType.EXTERNAL_TOOL
        assert loaded_req.status == ApprovalStatus.PENDING
        assert loaded_req.risk_level == RiskLevel.CRITICAL

        loaded_notif = db.scalar(select(GovernanceNotification).where(GovernanceNotification.id == notif.id))
        assert loaded_notif is not None
        assert loaded_notif.notification_type == GovernanceNotificationType.APPROVAL_REQUIRED
        assert "super-secret-jwt" not in loaded_notif.title
        assert "leak-me" not in loaded_notif.message
        assert "[REDACTED]" in loaded_notif.title
        assert "[REDACTED]" in loaded_notif.message

        # Deleting the request keeps the audit log row with approval_request_id set NULL.
        audit_id = audit.id
        db.delete(loaded_req)
        db.commit()
        db.expire_all()

        persisted_audit = db.scalar(select(ApprovalAuditLog).where(ApprovalAuditLog.id == audit_id))
        assert persisted_audit is not None
        assert persisted_audit.approval_request_id is None
        assert persisted_audit.entity_id == entity_id
        assert persisted_audit.event_type == ApprovalAuditEventType.CREATED


def test_policy_uniqueness_constraints_for_user_and_system_defaults(phase10_db_url: str) -> None:
    with get_session_factory()() as db:
        user = _create_user(db, email="uniq@example.com")
        db.add(ApprovalPolicy(owner_id=None, scope_type="GLOBAL", scope_key="DEFAULT"))
        db.commit()

        # Second system default with same scope fails unique partial index.
        db.add(ApprovalPolicy(owner_id=None, scope_type="GLOBAL", scope_key="DEFAULT"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        db.add(ApprovalPolicy(owner_id=user.id, scope_type="TOOL", scope_key="web_search"))
        db.commit()

        db.add(ApprovalPolicy(owner_id=user.id, scope_type="TOOL", scope_key="web_search"))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


# ---------------------------------------------------------------------------
# 3. Deterministic Risk Classifier tests
# ---------------------------------------------------------------------------


def test_risk_classification_all_tiers_and_determinism() -> None:
    low_calc = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="python_calculate",
        arguments={"expression": "2 + 2"},
    )
    assert low_calc.risk_level == RiskLevel.LOW
    assert 0 <= low_calc.risk_score < 30

    low_read = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="workspace_read_file",
        arguments={"relative_path": "notes/summary.md"},
    )
    assert low_read.risk_level == RiskLevel.LOW

    med_http_get = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="http_api_get",
        arguments={"url": "https://api.example.com/status"},
    )
    assert med_http_get.risk_level == RiskLevel.MEDIUM
    assert 30 <= med_http_get.risk_score < 60

    med_plan = classify_action_risk(
        entity_type=ApprovalEntityType.PLANNING_SESSION,
        task_count=4,
    )
    assert med_plan.risk_level == RiskLevel.MEDIUM

    med_workflow_plan = classify_action_risk(
        entity_type=ApprovalEntityType.WORKFLOW_PLAN,
        task_count=3,
    )
    assert med_workflow_plan.risk_level == RiskLevel.MEDIUM

    high_post = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="http_api_post",
        arguments={"url": "https://api.example.com/events", "json_body": {"ok": True}},
    )
    assert high_post.risk_level == RiskLevel.HIGH
    assert 60 <= high_post.risk_score < 85

    high_wf_tool = classify_action_risk(
        entity_type=ApprovalEntityType.WORKFLOW_TOOL,
        tool_id="web_search",
    )
    assert high_wf_tool.risk_level == RiskLevel.HIGH

    crit_destructive = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="workspace_write_file",
        permission_level="DESTRUCTIVE",
        arguments={"relative_path": "notes/out.md"},
    )
    assert crit_destructive.risk_level == RiskLevel.CRITICAL
    assert crit_destructive.risk_score >= 85

    crit_cred_mutation = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="http_api_post",
        arguments={
            "url": "https://api.example.com/charges",
            "headers": {"Authorization": "Bearer live-token"},
        },
    )
    assert crit_cred_mutation.risk_level == RiskLevel.CRITICAL

    crit_dangerous_write = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="workspace_write_file",
        arguments={"relative_path": "../.env"},
    )
    assert crit_dangerous_write.risk_level == RiskLevel.CRITICAL

    crit_substitution = classify_action_risk(
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        task_specs=[{"tool_name": "python_calculate", "arguments": {"expression": "1+1"}}],
        parameter_substituted=True,
    )
    assert crit_substitution.risk_level == RiskLevel.CRITICAL

    # Determinism check
    assert high_post == classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="http_api_post",
        arguments={"url": "https://api.example.com/events", "json_body": {"ok": True}},
    )


def test_risk_classifier_ignores_agent_downgrades_and_fails_closed_on_unknown() -> None:
    spoofed = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="http_api_post",
        permission_level="READ",  # Agent attempts downgrade vs catalog WRITE
        arguments={
            "url": "https://api.example.com/deploy",
            "headers": {"X-API-Key": "topsecret"},
            "risk_level": "LOW",
            "bypass_approval": True,
        },
        untrusted_metadata={"risk_level": "LOW", "risk_score": 0},
    )
    assert spoofed.risk_level == RiskLevel.CRITICAL
    assert any("Ignored untrusted client/agent hint" in f for f in spoofed.risk_factors)

    unknown = classify_action_risk(
        entity_type=ApprovalEntityType.EXTERNAL_TOOL,
        tool_id="unregistered_shell_tool",
    )
    assert unknown.risk_level == RiskLevel.HIGH

    retry_escalated = classify_action_risk(
        entity_type=ApprovalEntityType.EXECUTION_SESSION,
        task_specs=[{"tool_name": "python_calculate"}],
        retry_count=2,
    )
    assert retry_escalated.risk_level == RiskLevel.MEDIUM


# ---------------------------------------------------------------------------
# 4. Approval Policy evaluation, safety floors & snapshot stability
# ---------------------------------------------------------------------------


def test_policy_fail_closed_when_missing_or_disabled(phase10_db_url: str) -> None:
    with get_session_factory()() as db:
        user = _create_user(db, email="failclosed@example.com")
        low_risk = classify_action_risk(
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="python_calculate",
        )

        # No policy rows at all -> fail closed.
        missing_eval = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=low_risk,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="python_calculate",
        )
        assert missing_eval.fail_closed is True
        assert missing_eval.requires_human_approval is True
        assert missing_eval.auto_approve_eligible is False
        assert missing_eval.policy_version == 0

        # System policy present -> LOW auto-approve eligible.
        ensure_system_default_policy(db)
        db.commit()
        enabled_eval = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=low_risk,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="python_calculate",
        )
        assert enabled_eval.fail_closed is False
        assert enabled_eval.requires_human_approval is False
        assert enabled_eval.auto_approve_eligible is True
        assert enabled_eval.policy_version == 1

        # User disabled policy -> must fail closed rather than falling back to enabled default.
        upsert_approval_policy(
            db,
            owner_id=user.id,
            scope_type="GLOBAL",
            scope_key="DEFAULT",
            enabled=False,
        )
        db.commit()
        disabled_eval = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=low_risk,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="python_calculate",
        )
        assert disabled_eval.fail_closed is True
        assert disabled_eval.requires_human_approval is True
        assert disabled_eval.auto_approve_eligible is False


def test_policy_mandatory_safety_floors_and_reject_weakening(phase10_db_url: str) -> None:
    with get_session_factory()() as db:
        user = _create_user(db, email="floors@example.com")

        # Cannot set HIGH/CRITICAL auto-approval or disable gates on restricted HTTP/WRITE tools.
        with pytest.raises(PolicySafetyViolationError):
            upsert_approval_policy(
                db,
                owner_id=user.id,
                auto_approve_max_risk=RiskLevel.HIGH,
            )
        with pytest.raises(PolicySafetyViolationError):
            upsert_approval_policy(
                db,
                owner_id=user.id,
                auto_approve_max_risk=RiskLevel.CRITICAL,
            )
        with pytest.raises(PolicySafetyViolationError):
            upsert_approval_policy(
                db,
                owner_id=user.id,
                scope_type="TOOL",
                scope_key="http_api_post",
                auto_approve_max_risk=RiskLevel.MEDIUM,
            )
        with pytest.raises(PolicySafetyViolationError):
            upsert_approval_policy(
                db,
                owner_id=user.id,
                default_ttl_seconds=5,
            )

        # Permissive valid MEDIUM user policy cannot bypass HIGH/CRITICAL/WRITE/DESTRUCTIVE/HTTP POST.
        upsert_approval_policy(
            db,
            owner_id=user.id,
            scope_type="GLOBAL",
            scope_key="DEFAULT",
            auto_approve_max_risk=RiskLevel.MEDIUM,
        )
        db.commit()

        high_risk = classify_action_risk(
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="workspace_write_file",
            arguments={"relative_path": "notes/out.md"},
        )
        write_eval = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=high_risk,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="workspace_write_file",
            permission_level="WRITE",
        )
        assert write_eval.requires_human_approval is True
        assert write_eval.auto_approve_eligible is False
        assert "MANDATORY_HUMAN_APPROVAL_WRITE_DESTRUCTIVE" in write_eval.safety_floors_triggered

        crit_eval = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=classify_action_risk(
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                tool_id="http_api_post",
                arguments={"url": "https://api.example.com/hook", "headers": {"Authorization": "Bearer tok"}},
            ),
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="http_api_post",
            is_restricted_external_http=True,
        )
        assert crit_eval.requires_human_approval is True
        assert "MANDATORY_HUMAN_APPROVAL_HIGH_CRITICAL" in crit_eval.safety_floors_triggered
        assert "MANDATORY_HUMAN_APPROVAL_RESTRICTED_HTTP" in crit_eval.safety_floors_triggered

        # Low-risk action forced to human approval if DESTRUCTIVE permission is asserted.
        low_with_destructive = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=classify_action_risk(
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                tool_id="python_calculate",
            ),
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="python_calculate",
            granted_permissions=["DESTRUCTIVE"],
        )
        assert low_with_destructive.requires_human_approval is True


def test_policy_snapshot_stability_across_policy_version_updates(phase10_db_url: str) -> None:
    with get_session_factory()() as db:
        user = _create_user(db, email="snapshot@example.com")
        v1 = upsert_approval_policy(
            db,
            owner_id=user.id,
            scope_type="GLOBAL",
            scope_key="DEFAULT",
            auto_approve_max_risk=RiskLevel.LOW,
            default_ttl_seconds=1800,
        )
        db.commit()
        assert v1.policy_version == 1

        risk = classify_action_risk(
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="http_api_post",
        )
        eval_v1 = evaluate_approval_policy(
            db,
            owner_id=user.id,
            risk_assessment=risk,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            tool_id="http_api_post",
            now=datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc),
        )
        req = ApprovalRequest(
            owner_id=user.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            status=ApprovalStatus.PENDING,
            risk_level=risk.risk_level,
            risk_score=risk.risk_score,
            risk_factors_json=risk.risk_factors,
            policy_id=v1.id,
            policy_snapshot_json=eval_v1.copy_snapshot(),
            expires_at=eval_v1.expires_at,
        )
        db.add(req)
        db.commit()

        # Update policy -> version bumps to 2, TTL changes to 7200.
        v2 = upsert_approval_policy(
            db,
            owner_id=user.id,
            scope_type="GLOBAL",
            scope_key="DEFAULT",
            auto_approve_max_risk=RiskLevel.MEDIUM,
            default_ttl_seconds=7200,
        )
        db.commit()
        assert v2.policy_version == 2
        assert resolve_applicable_policy(db, owner_id=user.id).policy_version == 2

        # Stored snapshot on existing request remains immutable at v1.
        db.refresh(req)
        assert req.policy_snapshot_json["policy_version"] == 1
        assert req.policy_snapshot_json["default_ttl_seconds"] == 1800
        assert req.policy_snapshot_json["auto_approve_max_risk"] == "LOW"
