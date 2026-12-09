"""Phase 10 Step 4 API tests: Governance endpoints for Approvals, Policies, Audit, and Notifications."""

import base64
from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.tools.http_client import ControlledHttpClient  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    ExecutionStatus,
    PlanStatus,
    RiskLevel,
)
from app.models.governance import ApprovalAuditLog, ApprovalRequest, GovernanceNotification  # noqa: E402
from app.models.tools import ExternalToolExecution  # noqa: E402
from app.services import tool_service  # noqa: E402
from app.services.approval_policy_service import ensure_system_default_policy  # noqa: E402
from app.services.approval_service import ApprovalService  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
SAMPLE_GOAL = "Build a secure analytics platform with audited external integrations."


@pytest.fixture
def governance_api_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated SQLite database migrated to Alembic head (0011) with system default policy."""
    db_file = tmp_path / "phase10_step4_api.db"
    exec_ws = tmp_path / "exec_ws"
    rag_ws = tmp_path / "rag_ws"
    exec_ws.mkdir(parents=True, exist_ok=True)
    rag_ws.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    enc_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase10-step4-api-jwt-secret-key-32ch")
    monkeypatch.setenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", enc_key)
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.setenv("AGENTFLOW_EMBEDDING_PROVIDER", "none")
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_PROVIDER", "none")
    monkeypatch.setenv("AGENTFLOW_HTTP_TOOL_ALLOWED_HOSTS", "api.example.com")
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(exec_ws))
    monkeypatch.setenv("AGENTFLOW_RAG_STORAGE_DIR", str(rag_ws))
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")

    with get_session_factory()() as db:
        ensure_system_default_policy(db)
        db.commit()

    yield exec_ws
    reset_db_state()


def _register_and_login(
    client: TestClient,
    *,
    email: str,
    full_name: str,
    password: str = "StrongPassword123!",
) -> tuple[dict[str, str], uuid.UUID]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg.status_code == 201
    user_id = uuid.UUID(reg.json()["id"])
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}, user_id


def test_governance_endpoints_require_authentication(governance_api_db: Path) -> None:
    """Every Governance API endpoint must fail closed with 401 when unauthenticated."""
    rand_id = uuid.uuid4()
    with TestClient(app) as client:
        checks = [
            client.get("/api/governance/approvals"),
            client.get(f"/api/governance/approvals/{rand_id}"),
            client.post(f"/api/governance/approvals/{rand_id}/approve", json={"comment": "x"}),
            client.post(f"/api/governance/approvals/{rand_id}/reject", json={"reason": "x"}),
            client.get(f"/api/governance/approvals/{rand_id}/audit"),
            client.get("/api/governance/policies"),
            client.get(f"/api/governance/policies/{rand_id}"),
            client.post("/api/governance/policies", json={"scope_type": "GLOBAL", "scope_key": "DEFAULT"}),
            client.put(f"/api/governance/policies/{rand_id}", json={"enabled": True}),
            client.get("/api/governance/audit"),
            client.get("/api/governance/notifications"),
            client.get(f"/api/governance/notifications/{rand_id}"),
            client.post(f"/api/governance/notifications/{rand_id}/read"),
            client.post("/api/governance/notifications/read-all"),
        ]
        for resp in checks:
            assert resp.status_code == 401


def test_governance_approvals_lifecycle_domain_checks_and_isolation(
    governance_api_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify listing, filters, CRITICAL/reject policy enforcement, duplicate/expired/cancelled guards, domain execution, and isolation."""
    sent_requests: list[tuple[str, str]] = []

    def _mock_http(request: httpx.Request) -> httpx.Response:
        sent_requests.append((str(request.url), str(request.headers.get("authorization", ""))))
        return httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})

    orig_builder = tool_service.build_external_tool_registry_for_user

    def _patched_registry(owner_id, **kwargs):
        if kwargs.get("http_client") is None:
            kwargs["http_client"] = ControlledHttpClient(
                allowed_hosts=["api.example.com"],
                dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
                transport=httpx.MockTransport(_mock_http),
            )
        return orig_builder(owner_id, **kwargs)

    monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", _patched_registry)

    with TestClient(app) as client:
        headers_a, owner_a = _register_and_login(
            client, email="gov-api-a@example.com", full_name="Owner A"
        )
        headers_b, _ = _register_and_login(
            client, email="gov-api-b@example.com", full_name="Owner B"
        )

        # Stage a CRITICAL external tool execution + a PlanningSession
        tool_secret = "gov-api-live-secret-9876"
        staged_tool = client.post(
            "/api/tools/execute",
            headers=headers_a,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {
                    "url": "https://api.example.com/gov-hook",
                    "headers": {"Authorization": f"Bearer {tool_secret}"},
                    "json_body": {"step": "deploy"},
                },
            },
        )
        assert staged_tool.status_code == 201
        tool_exec_id = uuid.UUID(staged_tool.json()["id"])

        plan_resp = client.post(
            "/api/planner/generate",
            headers=headers_a,
            json={"goal": SAMPLE_GOAL, "max_tasks": 3},
        )
        assert plan_resp.status_code == 201
        plan_id = uuid.UUID(plan_resp.json()["id"])

        # List approvals for A & B (owner isolation + filters + pagination)
        list_a = client.get("/api/governance/approvals?limit=1&offset=0", headers=headers_a)
        assert list_a.status_code == 200
        assert list_a.json()["total"] == 2
        assert len(list_a.json()["items"]) == 1

        list_tool = client.get(
            "/api/governance/approvals?entity_type=EXTERNAL_TOOL&status=PENDING",
            headers=headers_a,
        )
        assert list_tool.status_code == 200
        assert list_tool.json()["total"] == 1
        tool_req_id = uuid.UUID(list_tool.json()["items"][0]["id"])
        assert tool_req_id

        # Zero secret or ciphertext leakage in approval list & detail
        detail_a = client.get(f"/api/governance/approvals/{tool_req_id}", headers=headers_a)
        assert detail_a.status_code == 200
        assert tool_secret not in detail_a.text
        assert "AES256GCM:v1:" not in detail_a.text

        # Owner B cannot list or distinguish cross-user approval requests from nonexistent IDs (identical 404)
        missing_req_id = uuid.uuid4()
        list_b = client.get("/api/governance/approvals", headers=headers_b)
        assert list_b.status_code == 200 and list_b.json()["total"] == 0

        cross_get = client.get(f"/api/governance/approvals/{tool_req_id}", headers=headers_b)
        miss_get = client.get(f"/api/governance/approvals/{missing_req_id}", headers=headers_b)
        assert cross_get.status_code == 404 and miss_get.status_code == 404
        assert cross_get.json() == miss_get.json()

        cross_app = client.post(
            f"/api/governance/approvals/{tool_req_id}/approve",
            headers=headers_b,
            json={"comment": "hijack"},
        )
        miss_app = client.post(
            f"/api/governance/approvals/{missing_req_id}/approve",
            headers=headers_b,
            json={"comment": "hijack"},
        )
        assert cross_app.status_code == 404 and miss_app.status_code == 404
        assert cross_app.json() == miss_app.json()

        cross_rej = client.post(
            f"/api/governance/approvals/{tool_req_id}/reject",
            headers=headers_b,
            json={"reason": "hijack"},
        )
        miss_rej = client.post(
            f"/api/governance/approvals/{missing_req_id}/reject",
            headers=headers_b,
            json={"reason": "hijack"},
        )
        assert cross_rej.status_code == 404 and miss_rej.status_code == 404
        assert cross_rej.json() == miss_rej.json()

        cross_audit = client.get(f"/api/governance/approvals/{tool_req_id}/audit", headers=headers_b)
        miss_audit = client.get(f"/api/governance/approvals/{missing_req_id}/audit", headers=headers_b)
        assert cross_audit.status_code == 404 and miss_audit.status_code == 404
        assert cross_audit.json() == miss_audit.json()
        assert sent_requests == []

        # CRITICAL approval requires comment per safety policy
        missing_comment = client.post(
            f"/api/governance/approvals/{tool_req_id}/approve",
            headers=headers_a,
            json={},
        )
        assert missing_comment.status_code == 409
        assert sent_requests == []

        # Tampered encrypted_arguments still fails closed even through Governance API
        with get_session_factory()() as db:
            ext_row = db.get(ExternalToolExecution, tool_exec_id)
            orig_cipher = ext_row.encrypted_arguments
            ext_row.encrypted_arguments = orig_cipher[:-4] + ("AAAA" if not orig_cipher.endswith("AAAA") else "BBBB")
            db.commit()

        tampered_approve = client.post(
            f"/api/governance/approvals/{tool_req_id}/approve",
            headers=headers_a,
            json={"comment": "Looks fine"},
        )
        assert tampered_approve.status_code == 409
        assert sent_requests == []

        # Restore ciphertext -> Approve cleanly via Governance API -> executes with live secret & clears ciphertext
        with get_session_factory()() as db:
            ext_row = db.get(ExternalToolExecution, tool_exec_id)
            ext_row.encrypted_arguments = orig_cipher
            db.commit()

        approved = client.post(
            f"/api/governance/approvals/{tool_req_id}/approve",
            headers=headers_a,
            json={"comment": "Verified billing endpoint and owner token"},
        )
        assert approved.status_code == 200
        body = approved.json()
        assert body["request"]["status"] == "APPROVED"
        assert body["request"]["consumed_at"] is not None
        assert body["outcome_status"] == "SUCCEEDED"
        assert sent_requests == [("https://api.example.com/gov-hook", f"Bearer {tool_secret}")]
        with get_session_factory()() as db:
            assert db.get(ExternalToolExecution, tool_exec_id).encrypted_arguments is None

        # Duplicate decision blocked with 409
        assert (
            client.post(
                f"/api/governance/approvals/{tool_req_id}/approve",
                headers=headers_a,
                json={"comment": "Replay"},
            ).status_code
            == 409
        )
        assert (
            client.post(
                f"/api/governance/approvals/{tool_req_id}/reject",
                headers=headers_a,
                json={"reason": "Too late"},
            ).status_code
            == 409
        )
        assert len(sent_requests) == 1

        # Reject planning session via Governance API (reason required) -> transitions PlanStatus to REJECTED
        plan_reqs = client.get(
            "/api/governance/approvals?entity_type=PLANNING_SESSION",
            headers=headers_a,
        ).json()["items"]
        plan_req_id = uuid.UUID(plan_reqs[0]["id"])
        assert (
            client.post(
                f"/api/governance/approvals/{plan_req_id}/reject",
                headers=headers_a,
                json={},
            ).status_code
            == 409
        )
        rejected_plan = client.post(
            f"/api/governance/approvals/{plan_req_id}/reject",
            headers=headers_a,
            json={"reason": "Scope needs refinement before execution."},
        )
        assert rejected_plan.status_code == 200
        assert rejected_plan.json()["request"]["status"] == "REJECTED"
        assert rejected_plan.json()["outcome_status"] == PlanStatus.REJECTED.value

        # Execution session rejection via Governance API
        proj = client.post(
            "/api/projects",
            headers=headers_a,
            json={"name": "Gov Exec Proj", "description": "Test"},
        )
        assert proj.status_code == 201
        task = client.post(
            f"/api/projects/{proj.json()['id']}/tasks",
            headers=headers_a,
            json={"title": "Restricted task", "description": "Write file", "priority": "HIGH"},
        )
        assert task.status_code == 201
        exec_start = client.post(
            "/api/executions/start",
            headers=headers_a,
            json={
                "task_id": task.json()["id"],
                "granted_permissions": ["READ", "WRITE"],
                "task_overrides": [
                    {
                        "task_id": task.json()["id"],
                        "tool_name": "workspace_write_file",
                        "tool_arguments": {"relative_path": "out.txt", "content": "hi", "overwrite": True},
                    }
                ],
            },
        )
        assert exec_start.status_code == 201
        assert exec_start.json()["status"] == "AWAITING_APPROVAL"
        exec_reqs = client.get(
            "/api/governance/approvals?entity_type=EXECUTION_SESSION&status=PENDING",
            headers=headers_a,
        ).json()["items"]
        exec_req_id = uuid.UUID(exec_reqs[0]["id"])
        exec_rej = client.post(
            f"/api/governance/approvals/{exec_req_id}/reject",
            headers=headers_a,
            json={"reason": "Abort restricted write"},
        )
        assert exec_rej.status_code == 200
        assert exec_rej.json()["request"]["status"] == "REJECTED"
        assert exec_rej.json()["outcome_status"] == ExecutionStatus.CANCELLED.value

        # Expired & Cancelled requests fail cleanly with 409
        staged_exp = client.post(
            "/api/tools/execute",
            headers=headers_a,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {"url": "https://api.example.com/exp", "json_body": {"k": 1}},
            },
        )
        assert staged_exp.status_code == 201
        exp_exec_id = uuid.UUID(staged_exp.json()["id"])
        with get_session_factory()() as db:
            exp_req = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_a,
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                entity_id=exp_exec_id,
            )
            exp_req.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
            db.commit()
            exp_req_id = exp_req.id

        assert (
            client.post(
                f"/api/governance/approvals/{exp_req_id}/approve",
                headers=headers_a,
                json={"comment": "Expired test"},
            ).status_code
            == 409
        )
        assert client.get(f"/api/governance/approvals/{exp_req_id}", headers=headers_a).json()["status"] == "EXPIRED"

        staged_can = client.post(
            "/api/tools/execute",
            headers=headers_a,
            json={
                "tool_id": "http_api_post",
                "granted_permissions": ["READ", "WRITE"],
                "arguments": {"url": "https://api.example.com/cancel", "json_body": {"k": 2}},
            },
        )
        assert staged_can.status_code == 201
        can_exec_id = uuid.UUID(staged_can.json()["id"])
        assert client.post(f"/api/tools/executions/{can_exec_id}/cancel", headers=headers_a).status_code == 200
        with get_session_factory()() as db:
            can_req_id = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_a,
                entity_type=ApprovalEntityType.EXTERNAL_TOOL,
                entity_id=can_exec_id,
            ).id
        assert (
            client.post(
                f"/api/governance/approvals/{can_req_id}/approve",
                headers=headers_a,
                json={"comment": "Cancelled test"},
            ).status_code
            == 409
        )

        # Invalid request bodies (extra fields like owner_id/risk_level/status) and invalid query params return 422
        assert (
            client.post(
                f"/api/governance/approvals/{plan_req_id}/approve",
                headers=headers_a,
                json={"owner_id": str(owner_a), "risk_level": "LOW"},
            ).status_code
            == 422
        )
        assert client.get("/api/governance/approvals?status=BOGUS", headers=headers_a).status_code == 422
        assert (
            client.get(
                "/api/governance/approvals?created_after=2026-12-09T00:00:00Z&created_before=2026-12-01T00:00:00Z",
                headers=headers_a,
            ).status_code
            == 422
        )


def test_governance_policies_authorization_floors_audit_notifications_and_redaction(
    governance_api_db: Path,
) -> None:
    """Verify policy authorization & safety floors, read-only audit, notifications, secret scrubbing, and legacy route compat."""
    with TestClient(app) as client:
        headers_a, owner_a = _register_and_login(
            client, email="gov-pol-a@example.com", full_name="Policy Owner A"
        )
        headers_b, _ = _register_and_login(
            client, email="gov-pol-b@example.com", full_name="Policy Owner B"
        )

        # 1. List policies shows read-only system default policy; system policy cannot be updated by any user (403)
        policies_resp = client.get("/api/governance/policies", headers=headers_a)
        assert policies_resp.status_code == 200
        sys_policies = [p for p in policies_resp.json()["items"] if p["is_system"]]
        assert len(sys_policies) == 1
        sys_id = uuid.UUID(sys_policies[0]["id"])

        assert client.get(f"/api/governance/policies/{sys_id}", headers=headers_a).status_code == 200
        assert (
            client.put(
                f"/api/governance/policies/{sys_id}",
                headers=headers_a,
                json={"default_ttl_seconds": 600},
            ).status_code
            == 403
        )

        # 2. Policy safety floors reject HIGH/CRITICAL auto-approve, restricted tool elevation, invalid TTL, or extra fields
        assert (
            client.post(
                "/api/governance/policies",
                headers=headers_a,
                json={
                    "scope_type": "GLOBAL",
                    "scope_key": "DEFAULT",
                    "auto_approve_max_risk": "HIGH",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/governance/policies",
                headers=headers_a,
                json={
                    "scope_type": "TOOL",
                    "scope_key": "http_api_post",
                    "auto_approve_max_risk": "MEDIUM",
                },
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/governance/policies",
                headers=headers_a,
                json={
                    "scope_type": "GLOBAL",
                    "scope_key": "DEFAULT",
                    "owner_id": str(uuid.uuid4()),
                },
            ).status_code
            == 422
        )

        # Create & update valid user-scoped policy; B cannot read/update A's policy (403)
        created_pol = client.post(
            "/api/governance/policies",
            headers=headers_a,
            json={
                "scope_type": "GLOBAL",
                "scope_key": "DEFAULT",
                "auto_approve_max_risk": "MEDIUM",
                "default_ttl_seconds": 1800,
                "require_comment_on_reject": True,
                "require_comment_on_critical_approve": True,
            },
        )
        assert created_pol.status_code == 201
        pol_id = uuid.UUID(created_pol.json()["id"])
        assert created_pol.json()["policy_version"] == 1
        assert created_pol.json()["is_system"] is False

        # Duplicate scope conflict -> 409
        assert (
            client.post(
                "/api/governance/policies",
                headers=headers_a,
                json={"scope_type": "GLOBAL", "scope_key": "DEFAULT"},
            ).status_code
            == 409
        )

        missing_pol_id = uuid.uuid4()
        cross_pol_get = client.get(f"/api/governance/policies/{pol_id}", headers=headers_b)
        miss_pol_get = client.get(f"/api/governance/policies/{missing_pol_id}", headers=headers_b)
        assert cross_pol_get.status_code == 404 and miss_pol_get.status_code == 404
        assert cross_pol_get.json() == miss_pol_get.json()

        cross_pol_put = client.put(
            f"/api/governance/policies/{pol_id}",
            headers=headers_b,
            json={"default_ttl_seconds": 900},
        )
        miss_pol_put = client.put(
            f"/api/governance/policies/{missing_pol_id}",
            headers=headers_b,
            json={"default_ttl_seconds": 900},
        )
        assert cross_pol_put.status_code == 404 and miss_pol_put.status_code == 404
        assert cross_pol_put.json() == miss_pol_put.json()

        updated_pol = client.put(
            f"/api/governance/policies/{pol_id}",
            headers=headers_a,
            json={"default_ttl_seconds": 900, "auto_approve_max_risk": "LOW"},
        )
        assert updated_pol.status_code == 200
        assert updated_pol.json()["policy_version"] == 2
        assert updated_pol.json()["default_ttl_seconds"] == 900

        # Trying to weaken existing policy to CRITICAL returns 422
        assert (
            client.put(
                f"/api/governance/policies/{pol_id}",
                headers=headers_a,
                json={"auto_approve_max_risk": "CRITICAL"},
            ).status_code
            == 422
        )

        # 3. Generate governance activity via legacy planner endpoint (compatibility check) & verify audit + notifications
        plan_resp = client.post(
            "/api/planner/generate",
            headers=headers_a,
            json={"goal": SAMPLE_GOAL, "max_tasks": 3},
        )
        assert plan_resp.status_code == 201
        plan_id = uuid.UUID(plan_resp.json()["id"])
        legacy_approve = client.post(f"/api/planner/{plan_id}/approve", headers=headers_a, json={})
        assert legacy_approve.status_code == 200

        # Audit APIs are strictly read-only and scrubbed even if sensitive text/ciphertext existed in DB
        with get_session_factory()() as db:
            req = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_a,
                entity_type=ApprovalEntityType.PLANNING_SESSION,
                entity_id=plan_id,
            )
            assert req is not None
            req_id = req.id
            req.redacted_payload_json = {
                "encrypted_arguments": "AES256GCM:v1:ciphertext",
                "authorization": "Bearer leaked-token-000",
                "plan_title": req.redacted_payload_json.get("plan_title"),
            }
            audit_rows = db.scalars(
                select(ApprovalAuditLog).where(
                    ApprovalAuditLog.approval_request_id == req_id
                )
            ).all()
            assert len(audit_rows) >= 2
            audit_rows[0].details_json = {"encrypted_task_specs": "AES256GCM:v1:abc", "api_key": "secret-val-111"}
            db.commit()

        audit_list = client.get(f"/api/governance/approvals/{req_id}/audit", headers=headers_a)
        assert audit_list.status_code == 200
        assert audit_list.json()["total"] >= 2
        assert "AES256GCM:v1:" not in audit_list.text
        assert "secret-val-111" not in audit_list.text

        req_detail = client.get(f"/api/governance/approvals/{req_id}", headers=headers_a)
        assert req_detail.status_code == 200
        assert "AES256GCM:v1:" not in req_detail.text
        assert "leaked-token-000" not in req_detail.text

        audit_filtered = client.get(
            "/api/governance/audit?event_type=CONSUMED&limit=10&offset=0",
            headers=headers_a,
        )
        assert audit_filtered.status_code == 200
        assert audit_filtered.json()["total"] >= 1

        # Audit records cannot be mutated or deleted; cross-user filter does not disclose existence
        missing_audit_req_id = uuid.uuid4()
        assert client.delete("/api/governance/audit", headers=headers_a).status_code == 405
        assert client.post("/api/governance/audit", headers=headers_a, json={}).status_code == 405
        assert client.delete(f"/api/governance/approvals/{req_id}/audit", headers=headers_a).status_code == 405
        assert client.get("/api/governance/audit", headers=headers_b).json()["total"] == 0
        cross_filter_audit = client.get(
            f"/api/governance/audit?approval_request_id={req_id}", headers=headers_b
        )
        miss_filter_audit = client.get(
            f"/api/governance/audit?approval_request_id={missing_audit_req_id}", headers=headers_b
        )
        assert cross_filter_audit.status_code == 200 and miss_filter_audit.status_code == 200
        assert cross_filter_audit.json() == miss_filter_audit.json()

        # 4. Notifications list, detail, ownership (identical 404), mark-one read, and read-all
        notif_list = client.get("/api/governance/notifications?unread_only=true", headers=headers_a)
        assert notif_list.status_code == 200
        assert notif_list.json()["total"] >= 2
        assert notif_list.json()["unread_count"] == notif_list.json()["total"]
        first_notif_id = uuid.UUID(notif_list.json()["items"][0]["id"])
        missing_notif_id = uuid.uuid4()

        cross_notif_get = client.get(f"/api/governance/notifications/{first_notif_id}", headers=headers_b)
        miss_notif_get = client.get(f"/api/governance/notifications/{missing_notif_id}", headers=headers_b)
        assert cross_notif_get.status_code == 404 and miss_notif_get.status_code == 404
        assert cross_notif_get.json() == miss_notif_get.json()

        cross_notif_read = client.post(f"/api/governance/notifications/{first_notif_id}/read", headers=headers_b)
        miss_notif_read = client.post(f"/api/governance/notifications/{missing_notif_id}/read", headers=headers_b)
        assert cross_notif_read.status_code == 404 and miss_notif_read.status_code == 404
        assert cross_notif_read.json() == miss_notif_read.json()
        assert client.get("/api/governance/notifications", headers=headers_b).json()["total"] == 0

        one_notif = client.get(f"/api/governance/notifications/{first_notif_id}", headers=headers_a)
        assert one_notif.status_code == 200 and one_notif.json()["is_read"] is False

        marked_one = client.post(f"/api/governance/notifications/{first_notif_id}/read", headers=headers_a)
        assert marked_one.status_code == 200
        assert marked_one.json()["is_read"] is True
        assert marked_one.json()["read_at"] is not None

        marked_all = client.post("/api/governance/notifications/read-all", headers=headers_a)
        assert marked_all.status_code == 200
        assert marked_all.json()["marked_count"] >= 1
        assert client.get("/api/governance/notifications", headers=headers_a).json()["unread_count"] == 0


def test_governance_api_workflow_gates_and_filter_bounds(
    governance_api_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify WORKFLOW_TOOL and WORKFLOW_PLAN approvals/rejections through Governance API plus filter validation."""
    live_urls: list[str] = []

    def _mock_http(request: httpx.Request) -> httpx.Response:
        live_urls.append(str(request.url))
        return httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})

    orig_builder = tool_service.build_external_tool_registry_for_user

    def _patched_registry(owner_id, **kwargs):
        if kwargs.get("http_client") is None:
            kwargs["http_client"] = ControlledHttpClient(
                allowed_hosts=["api.example.com"],
                dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
                transport=httpx.MockTransport(_mock_http),
            )
        return orig_builder(owner_id, **kwargs)

    monkeypatch.setattr(tool_service, "build_external_tool_registry_for_user", _patched_registry)

    with TestClient(app) as client:
        headers, _ = _register_and_login(
            client, email="gov-wf-api@example.com", full_name="WF Governance API"
        )

        # Policy TTL out-of-range check
        assert (
            client.post(
                "/api/governance/policies",
                headers=headers,
                json={"scope_type": "GLOBAL", "scope_key": "DEFAULT", "default_ttl_seconds": 10},
            ).status_code
            == 422
        )

        # Start workflow requiring both WORKFLOW_TOOL and WORKFLOW_PLAN gates
        wf_start = client.post(
            "/api/orchestration/start",
            headers=headers,
            json={
                "goal": SAMPLE_GOAL,
                "max_tasks": 3,
                "granted_permissions": ["COMPUTE", "TRANSFORM", "READ", "WRITE"],
                "tool_requests": [
                    {
                        "tool_id": "http_api_post",
                        "arguments": {
                            "url": "https://api.example.com/wf-gov-gate",
                            "headers": {"Authorization": "Bearer wf-gate-secret-555"},
                            "json_body": {"phase": "tool"},
                        },
                    }
                ],
            },
        )
        assert wf_start.status_code == 201
        wf_id = uuid.UUID(wf_start.json()["id"])

        # Approve WORKFLOW_TOOL via central Governance API
        tool_reqs = client.get(
            f"/api/governance/approvals?entity_type=WORKFLOW_TOOL&workflow_run_id={wf_id}&status=PENDING",
            headers=headers,
        ).json()["items"]
        assert len(tool_reqs) == 1
        tool_req_id = uuid.UUID(tool_reqs[0]["id"])

        wf_tool_app = client.post(
            f"/api/governance/approvals/{tool_req_id}/approve",
            headers=headers,
            json={"comment": "Approved workflow tool gate cleanly"},
        )
        assert wf_tool_app.status_code == 200
        assert wf_tool_app.json()["request"]["status"] == "APPROVED"
        assert wf_tool_app.json()["request"]["consumed_at"] is not None
        assert live_urls == ["https://api.example.com/wf-gov-gate"]

        # Next pending request must be WORKFLOW_PLAN; reject it cleanly via Governance API
        plan_reqs = client.get(
            f"/api/governance/approvals?entity_type=WORKFLOW_PLAN&workflow_run_id={wf_id}&status=PENDING",
            headers=headers,
        ).json()["items"]
        assert len(plan_reqs) == 1
        wf_plan_req_id = uuid.UUID(plan_reqs[0]["id"])

        wf_plan_rej = client.post(
            f"/api/governance/approvals/{wf_plan_req_id}/reject",
            headers=headers,
            json={"reason": "Halting workflow after tool phase inspection."},
        )
        assert wf_plan_rej.status_code == 200
        assert wf_plan_rej.json()["request"]["status"] == "REJECTED"
        assert wf_plan_rej.json()["outcome_status"] == "REJECTED"

        # Notification filters and pagination
        notif_all_decided = client.get(
            "/api/governance/notifications?notification_type=APPROVAL_DECIDED",
            headers=headers,
        )
        assert notif_all_decided.status_code == 200
        assert notif_all_decided.json()["total"] >= 2
        notif_filtered = client.get(
            "/api/governance/notifications?notification_type=APPROVAL_DECIDED&severity=INFO&limit=2&offset=0",
            headers=headers,
        )
        assert notif_filtered.status_code == 200
        assert notif_filtered.json()["total"] == 1
        assert len(notif_filtered.json()["items"]) == 1
        assert client.get(
            "/api/governance/notifications?notification_type=INVALID_TYPE",
            headers=headers,
        ).status_code == 422


def test_governance_endpoints_return_sanitized_json_when_migration_0011_unapplied(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unapplied migration 0011 must return sanitized JSON HTTP 500 rather than leaking SQL or crashing ASGI."""
    db_file = tmp_path / "phase9_only.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase10-step4-api-jwt-secret-key-32ch")
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.setenv("AGENTFLOW_EMBEDDING_PROVIDER", "none")
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "0010_phase9_sec_hardening")

    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            headers, _ = _register_and_login(
                client,
                email="unmigrated-gov@example.com",
                full_name="Unmigrated Governance User",
            )
            missing_id = uuid.uuid4()
            for ep in (
                "/api/governance/approvals?status=PENDING&limit=1",
                f"/api/governance/approvals/{missing_id}",
                f"/api/governance/approvals/{missing_id}/audit",
                "/api/governance/policies?include_system=true&limit=20&offset=0",
                f"/api/governance/policies/{missing_id}",
                "/api/governance/audit?limit=5",
                "/api/governance/notifications?unread_only=true&limit=1",
                f"/api/governance/notifications/{missing_id}",
            ):
                resp = client.get(ep, headers=headers)
                assert resp.status_code == 500
                body = resp.json()
                detail = body["detail"]
                assert "0011_phase10_hitl_governance" in detail
                assert "SELECT " not in detail
                assert "no such table" not in detail.lower()
                assert "sqlite" not in detail.lower()
                assert str(missing_id) not in detail
    finally:
        reset_db_state()

