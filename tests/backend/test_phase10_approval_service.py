"""Phase 10 Step 2 tests: Centralized ApprovalService lifecycle, concurrency, audit & notifications."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import uuid

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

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
    ExternalToolExecutionStatus,
    GovernanceNotificationType,
    RiskLevel,
)
from app.models.governance import (  # noqa: E402
    ApprovalAuditLog,
    ApprovalRequest,
    GovernanceNotification,
)
from app.models.tools import ExternalToolExecution  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.workflow import WorkflowRun  # noqa: E402
from app.services import approval_service as approval_service_module  # noqa: E402
from app.services.approval_policy_service import (  # noqa: E402
    ensure_system_default_policy,
    upsert_approval_policy,
)
from app.services.approval_service import ApprovalService  # noqa: E402
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
    WorkflowIntegrityError,
)

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


@pytest.fixture
def isolated_approval_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Isolated SQLite DB migrated to Alembic head (0011) with system default policy."""
    db_file = tmp_path / "phase10_approval_service.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase10-approval-service-secret-32-chars")
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    with get_session_factory()() as db:
        ensure_system_default_policy(db)
        db.commit()

    yield get_session_factory()
    reset_db_state()


def _create_user(db, email: str) -> User:
    user = User(
        email=email,
        full_name=f"User {email}",
        password_hash="test-hash",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


# ---------------------------------------------------------------------------
# 1-3. Creation, owner access, pagination/filtering, and cross-user isolation
# ---------------------------------------------------------------------------


def test_create_retrieve_list_and_cross_user_isolation(isolated_approval_db) -> None:
    session_factory = isolated_approval_db
    with session_factory() as db:
        owner = _create_user(db, "owner-a@example.com")
        other = _create_user(db, "owner-b@example.com")

        action_hash = ApprovalService.compute_canonical_action_hash(
            {"tool": "http_api_post", "url": "https://api.example.com/orders", "amount": 10}
        )
        req1 = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            requested_by_agent="execution_agent",
            action_spec_hash=action_hash,
            redacted_payload={"url": "https://api.example.com/orders?api_key=secret#frag"},
            tool_id="http_api_post",
            arguments={
                "url": "https://api.example.com/orders?api_key=secret#frag",
                "headers": {"Authorization": "Bearer supersecret"},
            },
        )
        req2 = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=uuid.uuid4(),
            requested_by_agent="planner_agent",
            task_count=4,
        )

        # Owner retrieval & filters
        loaded = ApprovalService.get_approval_request(db, request_id=req1.id, owner_id=owner.id)
        assert loaded.id == req1.id
        assert loaded.status == ApprovalStatus.PENDING
        assert loaded.risk_level == RiskLevel.CRITICAL
        assert loaded.policy_snapshot_json["policy_version"] == 1
        assert "supersecret" not in str(loaded.redacted_payload_json)
        assert "#frag" not in str(loaded.redacted_payload_json)

        filtered = ApprovalService.list_approval_requests(
            db,
            owner_id=owner.id,
            status=ApprovalStatus.PENDING,
            risk_level=RiskLevel.CRITICAL,
            limit=10,
            offset=0,
        )
        assert filtered.total == 1
        assert [item.id for item in filtered.items] == [req1.id]

        all_owner = ApprovalService.list_approval_requests(db, owner_id=owner.id, limit=1, offset=0)
        assert all_owner.total == 2
        assert len(all_owner.items) == 1

        # Cross-user denial across retrieval, decision, cancel, audit, notifications, listing
        with pytest.raises(ForbiddenError):
            ApprovalService.get_approval_request(db, request_id=req1.id, owner_id=other.id)
        with pytest.raises(ForbiddenError):
            ApprovalService.approve_request(
                db, request_id=req1.id, owner_id=other.id, comment="hijack"
            )
        with pytest.raises(ForbiddenError):
            ApprovalService.reject_request(
                db, request_id=req1.id, owner_id=other.id, comment="hijack"
            )
        with pytest.raises(ForbiddenError):
            ApprovalService.cancel_request(db, request_id=req1.id, owner_id=other.id)
        with pytest.raises(ForbiddenError):
            ApprovalService.get_request_audit_history(db, owner_id=other.id, request_id=req1.id)

        other_page = ApprovalService.list_approval_requests(db, owner_id=other.id)
        assert other_page.total == 0
        other_notifs = ApprovalService.list_notifications(db, owner_id=other.id)
        assert other_notifs.total == 0

        with pytest.raises(ResourceNotFoundError):
            ApprovalService.get_approval_request(db, request_id=uuid.uuid4(), owner_id=owner.id)


# ---------------------------------------------------------------------------
# 4-8. Approval, rejection, duplicate decision prevention, expiry, cancel
# ---------------------------------------------------------------------------


def test_approve_reject_duplicate_expiry_and_cancel_lifecycle(isolated_approval_db) -> None:
    session_factory = isolated_approval_db
    base_now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)

    with session_factory() as db:
        owner = _create_user(db, "lifecycle@example.com")
        spec_hash = ApprovalService.compute_canonical_action_hash({"tool": "workspace_write_file", "path": "a.md"})

        # 4. Successful approval + consumption
        req_ok = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXECUTION_SESSION,
            entity_id=uuid.uuid4(),
            action_spec_hash=spec_hash,
            tool_id="workspace_write_file",
            arguments={"relative_path": "notes/out.md"},
            now=base_now,
        )
        approved = ApprovalService.approve_request(
            db,
            request_id=req_ok.id,
            owner_id=owner.id,
            comment="Verified safe workspace note output.",
            expected_action_spec_hash=spec_hash,
            mark_consumed=True,
            now=base_now + timedelta(minutes=5),
        )
        assert approved.status == ApprovalStatus.APPROVED
        assert approved.decided_by_user_id == owner.id
        assert approved.consumed_at is not None

        # 6. Duplicate decision prevention (no extra audit or notifications)
        audit_before = ApprovalService.get_request_audit_history(db, owner_id=owner.id, request_id=req_ok.id)
        notif_before = ApprovalService.list_notifications(db, owner_id=owner.id).total
        with pytest.raises(ConflictError):
            ApprovalService.approve_request(
                db, request_id=req_ok.id, owner_id=owner.id, comment="duplicate"
            )
        with pytest.raises(ConflictError):
            ApprovalService.reject_request(
                db, request_id=req_ok.id, owner_id=owner.id, comment="late reject"
            )
        assert len(ApprovalService.get_request_audit_history(db, owner_id=owner.id, request_id=req_ok.id)) == len(
            audit_before
        )
        assert ApprovalService.list_notifications(db, owner_id=owner.id).total == notif_before

        # 5. Successful rejection (requires non-empty comment)
        req_rej = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            tool_id="http_api_post",
            arguments={"url": "https://api.example.com/hook"},
            now=base_now,
        )
        with pytest.raises(ConflictError, match="comment"):
            ApprovalService.reject_request(
                db,
                request_id=req_rej.id,
                owner_id=owner.id,
                comment="   ",
                now=base_now + timedelta(minutes=1),
            )

        rejected = ApprovalService.reject_request(
            db,
            request_id=req_rej.id,
            owner_id=owner.id,
            comment="Target endpoint not authorized for staging.",
            now=base_now + timedelta(minutes=2),
        )
        assert rejected.status == ApprovalStatus.REJECTED
        assert rejected.decision_comment == "Target endpoint not authorized for staging."

        # 7. Expired request rejection
        req_exp = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            tool_id="http_api_post",
            now=base_now,
        )
        with pytest.raises(ConflictError, match="expired"):
            ApprovalService.approve_request(
                db,
                request_id=req_exp.id,
                owner_id=owner.id,
                comment="Too late",
                now=base_now + timedelta(hours=2),
            )
        db.expire_all()
        reloaded_exp = ApprovalService.get_approval_request(db, request_id=req_exp.id, owner_id=owner.id)
        assert reloaded_exp.status == ApprovalStatus.EXPIRED

        # Batch expiration helper
        req_exp2 = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            tool_id="web_search",
            now=base_now,
        )
        expired_batch = ApprovalService.expire_overdue_requests(
            db, owner_id=owner.id, now=base_now + timedelta(hours=3)
        )
        assert [r.id for r in expired_batch] == [req_exp2.id]
        assert ApprovalService.get_approval_request(db, request_id=req_exp2.id, owner_id=owner.id).status == ApprovalStatus.EXPIRED

        # 8. Pending request cancellation
        req_cancel = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=uuid.uuid4(),
            task_count=3,
            now=base_now,
        )
        cancelled = ApprovalService.cancel_request(
            db,
            request_id=req_cancel.id,
            owner_id=owner.id,
            reason="Superseded by updated plan.",
            now=base_now + timedelta(minutes=1),
        )
        assert cancelled.status == ApprovalStatus.CANCELLED
        with pytest.raises(ConflictError):
            ApprovalService.cancel_request(db, request_id=req_cancel.id, owner_id=owner.id)


# ---------------------------------------------------------------------------
# 9-12. Audit persistence across history deletion, notifications, secret scrubbing
# ---------------------------------------------------------------------------


def test_audit_survives_execution_history_delete_notifications_and_scrubbing(
    isolated_approval_db,
) -> None:
    session_factory = isolated_approval_db
    with session_factory() as db:
        owner = _create_user(db, "audit-scrub@example.com")
        other = _create_user(db, "audit-other@example.com")

        # Create real Phase 9 tool execution & WorkflowRun history records
        wf = WorkflowRun(
            owner_id=owner.id,
            original_goal="Test workflow linkage",
        )
        db.add(wf)
        db.flush()

        tool_exec = ExternalToolExecution(
            owner_id=owner.id,
            workflow_run_id=wf.id,
            tool_id="http_api_post",
            tool_name="Controlled HTTP POST",
            category="http_api",
            permission_level="WRITE",
            requires_approval=True,
            status=ExternalToolExecutionStatus.SUCCEEDED,
        )
        db.add(tool_exec)
        db.commit()

        req = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=tool_exec.id,
            workflow_run_id=wf.id,
            requested_by_agent="tool_agent",
            tool_id="http_api_post",
            redacted_payload={
                "url": "https://api.example.com/pay?api_key=leak-url#secret-frag",
                "authorization": "Bearer secret-header-jwt",
            },
            arguments={
                "url": "https://api.example.com/pay?token=leak-arg#frag",
                "headers": {"Authorization": "Bearer secret-arg-jwt"},
            },
        )
        ApprovalService.approve_request(
            db,
            request_id=req.id,
            owner_id=owner.id,
            comment="Checked https://api.example.com/hook?api_key=leak-comment#frag with Bearer abcdefgh12345",
        )

        # Verify notifications created & read transitions (plus cross-user read denial)
        page = ApprovalService.list_notifications(db, owner_id=owner.id, unread_only=True)
        assert page.total == 2
        assert page.unread_count == 2
        for n in page.items:
            assert "secret" not in n.title.lower()
            assert "leak-" not in n.message.lower()

        with pytest.raises(ForbiddenError):
            ApprovalService.mark_notification_read(
                db, notification_id=page.items[0].id, owner_id=other.id
            )

        read_one = ApprovalService.mark_notification_read(
            db, notification_id=page.items[0].id, owner_id=owner.id
        )
        assert read_one.is_read is True
        assert read_one.read_at is not None

        marked_count = ApprovalService.mark_all_notifications_read(db, owner_id=owner.id)
        assert marked_count == 1
        assert ApprovalService.list_notifications(db, owner_id=owner.id, unread_only=True).unread_count == 0

        # Verify secret scrubbing in audit log & comments
        audits = ApprovalService.get_request_audit_history(db, owner_id=owner.id, request_id=req.id)
        event_types = [a.event_type for a in audits]
        assert len(event_types) == 3
        assert set(event_types[:2]) == {
            ApprovalAuditEventType.CREATED,
            ApprovalAuditEventType.POLICY_EVALUATED,
        }
        assert event_types[2] == ApprovalAuditEventType.APPROVED
        approved_audit = audits[-1]
        assert "leak-comment" not in (approved_audit.decision_comment or "")
        assert "abcdefgh12345" not in (approved_audit.decision_comment or "")
        assert "[REDACTED]" in (approved_audit.decision_comment or "")
        assert not hasattr(ApprovalService, "delete_audit_log")
        assert not hasattr(ApprovalService, "update_audit_log")

        # Record a sensitive details event and confirm raw credentials & blocked keys are stripped.
        sensitive_audit = ApprovalService.record_audit_event(
            db,
            owner_id=owner.id,
            approval_request_id=req.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=tool_exec.id,
            event_type=ApprovalAuditEventType.POLICY_EVALUATED,
            risk_level=RiskLevel.CRITICAL,
            details={
                "encrypted_task_specs": "should-be-dropped",
                "api_key": "sk-secret-raw-key-12345",
                "note": "Authorization: Bearer super-secret-token-value",
            },
        )
        db.commit()
        assert "encrypted_task_specs" not in sensitive_audit.details_json
        assert sensitive_audit.details_json["api_key"] == "[REDACTED]"
        assert "super-secret-token-value" not in sensitive_audit.details_json["note"]

        # 10. Delete related execution history & WorkflowRun -> audit records survive intact!
        tool_exec_id = tool_exec.id
        db.delete(tool_exec)
        db.delete(wf)
        db.commit()
        db.expire_all()

        surviving_audits = ApprovalService.get_request_audit_history(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=tool_exec_id,
        )
        assert len(surviving_audits) == 4
        assert all(a.entity_id == tool_exec_id for a in surviving_audits)


# ---------------------------------------------------------------------------
# 13-14. Atomic rollback on audit or notification failure
# ---------------------------------------------------------------------------


def test_rollback_if_audit_persistence_fails(isolated_approval_db, monkeypatch: pytest.MonkeyPatch) -> None:
    session_factory = isolated_approval_db
    with session_factory() as db:
        owner = _create_user(db, "rollback-audit@example.com")
        req = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            tool_id="http_api_post",
        )
        req_id = req.id
        initial_notif_count = ApprovalService.list_notifications(db, owner_id=owner.id).total

        def _boom_audit(*args, **kwargs):
            raise SQLAlchemyError("simulated audit write failure")

        monkeypatch.setattr(approval_service_module.ApprovalService, "record_audit_event", _boom_audit)

        with pytest.raises(ServiceDatabaseError):
            ApprovalService.approve_request(
                db, request_id=req_id, owner_id=owner.id, comment="Should roll back"
            )

        db.expire_all()
        refreshed = ApprovalService.get_approval_request(db, request_id=req_id, owner_id=owner.id)
        assert refreshed.status == ApprovalStatus.PENDING
        assert refreshed.decided_at is None
        assert ApprovalService.list_notifications(db, owner_id=owner.id).total == initial_notif_count


def test_rollback_if_notification_persistence_fails(
    isolated_approval_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory = isolated_approval_db
    with session_factory() as db:
        owner = _create_user(db, "rollback-notif@example.com")
        req = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            tool_id="http_api_post",
        )
        req_id = req.id
        initial_audit_count = len(
            ApprovalService.get_request_audit_history(db, owner_id=owner.id, request_id=req_id)
        )

        def _boom_notif(*args, **kwargs):
            raise RuntimeError("simulated notification failure")

        monkeypatch.setattr(approval_service_module.ApprovalService, "create_notification", _boom_notif)

        with pytest.raises(RuntimeError, match="simulated notification failure"):
            ApprovalService.approve_request(
                db, request_id=req_id, owner_id=owner.id, comment="Should roll back"
            )

        db.expire_all()
        refreshed = ApprovalService.get_approval_request(db, request_id=req_id, owner_id=owner.id)
        assert refreshed.status == ApprovalStatus.PENDING
        assert refreshed.decided_at is None
        assert (
            len(ApprovalService.get_request_audit_history(db, owner_id=owner.id, request_id=req_id))
            == initial_audit_count
        )


# ---------------------------------------------------------------------------
# 15-17. Concurrency protection, invalid hash blocking, mandatory safety floors
# ---------------------------------------------------------------------------


def test_concurrent_duplicate_decision_protection(
    isolated_approval_db, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two overlapping sessions seeing PENDING concurrently result in one APPROVED and one ConflictError."""
    session_factory = isolated_approval_db
    with session_factory() as db_setup:
        owner = _create_user(db_setup, "concurrent@example.com")
        req = ApprovalService.create_approval_request(
            db_setup,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            tool_id="http_api_post",
        )
        req_id = req.id
        owner_id = owner.id

    original_loader = approval_service_module._load_request_for_decision
    race_injected = {"done": False}

    def _racing_loader(db, *, request_id):
        loaded = original_loader(db, request_id=request_id)
        # While Session A holds stale PENDING snapshot in memory, Session B wins commit first.
        if not race_injected["done"]:
            race_injected["done"] = True
            with session_factory() as db_winner:
                winner = ApprovalService.approve_request(
                    db_winner,
                    request_id=request_id,
                    owner_id=owner_id,
                    comment="Winner session",
                )
                assert winner.status == ApprovalStatus.APPROVED
        return loaded

    monkeypatch.setattr(approval_service_module, "_load_request_for_decision", _racing_loader)

    with session_factory() as db_loser:
        with pytest.raises(ConflictError, match="already decided concurrently"):
            ApprovalService.approve_request(
                db_loser,
                request_id=req_id,
                owner_id=owner_id,
                comment="Conflicting loser session",
            )

    with session_factory() as db_verify:
        audits = ApprovalService.get_request_audit_history(
            db_verify, owner_id=owner_id, request_id=req_id
        )
        approved_events = [a for a in audits if a.event_type == ApprovalAuditEventType.APPROVED]
        assert len(approved_events) == 1
        assert approved_events[0].decision_comment == "Winner session"
        notifs = db_verify.scalars(
            select(GovernanceNotification).where(
                GovernanceNotification.approval_request_id == req_id,
                GovernanceNotification.notification_type == GovernanceNotificationType.APPROVAL_DECIDED,
            )
        ).all()
        assert len(notifs) == 1


def test_invalid_approval_hash_rejected_with_audit(isolated_approval_db) -> None:
    session_factory = isolated_approval_db
    with session_factory() as db:
        owner = _create_user(db, "hashguard@example.com")
        valid_hash = ApprovalService.compute_canonical_action_hash({"url": "https://api.example.com/v1"})
        wrong_hash = ApprovalService.compute_canonical_action_hash({"url": "https://api.example.com/v2"})

        req = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.WORKFLOW_TOOL,
            entity_id=uuid.uuid4(),
            action_spec_hash=valid_hash,
            tool_id="http_api_post",
        )

        # Mismatched expected hash is blocked and audited
        with pytest.raises(WorkflowIntegrityError, match="mismatch"):
            ApprovalService.approve_request(
                db,
                request_id=req.id,
                owner_id=owner.id,
                comment="Approve stale hash",
                expected_action_spec_hash=wrong_hash,
            )
        db.expire_all()
        assert ApprovalService.get_approval_request(db, request_id=req.id, owner_id=owner.id).status == ApprovalStatus.PENDING

        audits = ApprovalService.get_request_audit_history(db, owner_id=owner.id, request_id=req.id)
        assert any(a.event_type == ApprovalAuditEventType.HASH_MISMATCH_BLOCKED for a in audits)

        # Tampered malformed hash in DB also blocked on approve
        req.action_spec_hash = "corrupted-non-sha256"
        db.commit()
        with pytest.raises(WorkflowIntegrityError, match="malformed"):
            ApprovalService.approve_request(
                db, request_id=req.id, owner_id=owner.id, comment="Tampered hash"
            )


def test_mandatory_safety_floors_cannot_be_bypassed_at_request_or_decision_time(
    isolated_approval_db,
) -> None:
    session_factory = isolated_approval_db
    with session_factory() as db:
        owner = _create_user(db, "safety-floor@example.com")
        # Relax owner policy as far as allowed (MEDIUM), must still require human approval for WRITE/HIGH/CRITICAL.
        upsert_approval_policy(
            db,
            owner_id=owner.id,
            scope_type="GLOBAL",
            scope_key="DEFAULT",
            auto_approve_max_risk=RiskLevel.MEDIUM,
        )
        db.commit()

        req = ApprovalService.create_approval_request(
            db,
            owner_id=owner.id,
            entity_type=ApprovalEntityType.EXTERNAL_TOOL,
            entity_id=uuid.uuid4(),
            tool_id="http_api_post",
            arguments={
                "url": "https://api.example.com/transfer",
                "headers": {"Authorization": "Bearer live-secret"},
                "risk_level": "LOW",
                "bypass_approval": True,
            },
            untrusted_metadata={"risk_level": "LOW", "risk_score": 1},
        )
        assert req.risk_level == RiskLevel.CRITICAL
        assert req.policy_snapshot_json["requires_human_approval"] is True
        assert req.policy_snapshot_json["auto_approve_eligible"] is False

        # CRITICAL requires comment by mandatory safety floor default.
        with pytest.raises(ConflictError, match="CRITICAL-risk"):
            ApprovalService.approve_request(db, request_id=req.id, owner_id=owner.id, comment="")

        # Tampered snapshot claiming CRITICAL did not require human approval is blocked on approve.
        tampered_snap = dict(req.policy_snapshot_json)
        tampered_snap["requires_human_approval"] = False
        req.policy_snapshot_json = tampered_snap
        db.commit()

        with pytest.raises(WorkflowIntegrityError, match="Mandatory safety floor"):
            ApprovalService.approve_request(
                db, request_id=req.id, owner_id=owner.id, comment="Forced approve"
            )
