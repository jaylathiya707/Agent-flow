"""Regression tests for Phase 9 Final Approval Binding, Checkpoint Secret Encryption, Exception Redaction & Fragment Stripping."""

import base64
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
from sqlalchemy.exc import SQLAlchemyError

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.orchestration import MultiAgentOrchestrator  # noqa: E402
from ai_engine.orchestration.checkpoint import SQLAlchemyCheckpointSaver  # noqa: E402
from ai_engine.orchestration.nodes import OrchestrationNodes  # noqa: E402
from ai_engine.orchestration.secret_crypto import (  # noqa: E402
    WorkflowEncryptionKeyError,
    WorkflowSecretIntegrityError,
    decrypt_json_payload,
    encrypt_json_payload,
)
from ai_engine.tools.schemas import redact_sensitive_text, redact_url_secrets  # noqa: E402
from app.core.config import Settings, get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.execution import ExecutionSession  # noqa: E402
from app.models.workflow import WorkflowCheckpoint, WorkflowRun  # noqa: E402
from app.schemas.tools import ExternalToolExecuteRequest  # noqa: E402
from app.services import tool_service  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
WORKFLOW_GOAL = (
    "Build an order-processing service with telemetry, reporting, and clean audit logs."
)


@pytest.fixture
def isolated_final_sec_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated SQLite database migrated to Alembic head (including 0010)."""
    db_file = tmp_path / "phase9_final_sec.db"
    exec_ws = tmp_path / "exec_ws"
    rag_ws = tmp_path / "rag_ws"
    exec_ws.mkdir(parents=True, exist_ok=True)
    rag_ws.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    test_enc_key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii")

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase9-final-sec-jwt-key-at-least-32chars")
    monkeypatch.setenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", test_enc_key)
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.setenv("AGENTFLOW_EMBEDDING_PROVIDER", "none")
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_PROVIDER", "none")
    monkeypatch.setenv("AGENTFLOW_HTTP_TOOL_ALLOWED_HOSTS", "api.example.com,*.trusted.org")
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(exec_ws))
    monkeypatch.setenv("AGENTFLOW_RAG_STORAGE_DIR", str(rag_ws))
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    return exec_ws


def _register_and_login(
    client: TestClient,
    *,
    email: str,
    full_name: str,
    password: str = "StrongPassword123!",
) -> dict[str, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": password},
    )
    assert reg.status_code == 201
    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": password},
    )
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


# ---------------------------------------------------------------------------
# Priority A: Execution Retry Approval Binding
# ---------------------------------------------------------------------------


def test_execution_retry_approval_binding_and_isolation(
    isolated_final_sec_db: Path,
) -> None:
    """Verify retry re-evaluates specs, binds approval hashes, blocks implicit WRITE retries, and enforces ownership."""
    client = TestClient(app)
    headers_a = _register_and_login(
        client, email="retry_alice@agentflow.dev", full_name="Retry Alice"
    )
    headers_b = _register_and_login(
        client, email="retry_bob@agentflow.dev", full_name="Retry Bob"
    )

    proj = client.post(
        "/api/projects", headers=headers_a, json={"name": "Retry Binding Project"}
    ).json()

    # 1. READ / COMPUTE failing -> retrying with READ / COMPUTE preserves normal retry functionality
    t_calc = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Safe calculation retry", "requires_human_approval": False},
    ).json()
    fail_calc = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": t_calc["id"],
            "granted_permissions": ["COMPUTE", "READ", "WRITE"],
            "human_approved": True,
            "task_overrides": [
                {
                    "task_id": t_calc["id"],
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "10 / 0"},
                }
            ],
        },
    ).json()
    assert fail_calc["status"] == "FAILED"
    retry_ok = client.post(
        f"/api/executions/{fail_calc['id']}/retry",
        headers=headers_a,
        json={
            "task_overrides": [
                {
                    "task_id": t_calc["id"],
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "10 / 2"},
                }
            ]
        },
    )
    assert retry_ok.status_code == 200
    assert retry_ok.json()["status"] == "SUCCEEDED"

    # 2. READ/COMPUTE failing -> retrying with WRITE (even with human_approved=True on /retry!) forces AWAITING_APPROVAL
    t_escalate = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Escalate READ to WRITE on retry", "requires_human_approval": False},
    ).json()
    fail_read = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": t_escalate["id"],
            "granted_permissions": ["COMPUTE", "READ", "WRITE"],
            "human_approved": True,
            "task_overrides": [
                {
                    "task_id": t_escalate["id"],
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "1 / 0"},
                }
            ],
        },
    ).json()
    assert fail_read["status"] == "FAILED"
    assert fail_read["human_approved"] is True

    escalated = client.post(
        f"/api/executions/{fail_read['id']}/retry",
        headers=headers_a,
        json={
            "human_approved": True,  # Owner must not implicitly approve a changed WRITE override via /retry
            "task_overrides": [
                {
                    "task_id": t_escalate["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "escalated.txt",
                        "content": "Should not write until explicitly approved",
                        "overwrite": True,
                    },
                }
            ],
        },
    )
    assert escalated.status_code == 200
    assert escalated.json()["status"] == "AWAITING_APPROVAL"
    assert escalated.json()["human_approved"] is False
    assert not list(isolated_final_sec_db.rglob("escalated.txt"))

    # Cross-user /retry and /approve are rejected with 403
    assert (
        client.post(
            f"/api/executions/{fail_read['id']}/approve", headers=headers_b
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/executions/{fail_read['id']}/retry", headers=headers_b
        ).status_code
        == 403
    )

    # Explicit owner approval succeeds & binds approved_spec_hash
    approved_write = client.post(
        f"/api/executions/{fail_read['id']}/approve", headers=headers_a
    )
    assert approved_write.status_code == 200
    assert approved_write.json()["status"] == "SUCCEEDED"
    assert list(isolated_final_sec_db.rglob("escalated.txt"))

    # 3. WRITE failing -> retry with modified WRITE args invalidates prior approval
    t_write = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "WRITE fail then modified WRITE retry"},
    ).json()
    # Pre-create existing.txt so overwrite=False fails deterministically
    existing_target = list(isolated_final_sec_db.iterdir())[0] / "existing.txt"
    existing_target.write_text("already here", encoding="utf-8")

    w_start = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": t_write["id"],
            "granted_permissions": ["READ", "WRITE"],
            "task_overrides": [
                {
                    "task_id": t_write["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "existing.txt",
                        "content": "First attempt",
                        "overwrite": False,
                    },
                }
            ],
        },
    ).json()
    assert w_start["status"] == "AWAITING_APPROVAL"

    w_fail = client.post(
        f"/api/executions/{w_start['id']}/approve", headers=headers_a
    ).json()
    assert w_fail["status"] == "FAILED"
    assert w_fail["human_approved"] is True

    # Retry modifying WRITE arguments (overwrite=True) must invalidate earlier approval!
    w_mod = client.post(
        f"/api/executions/{w_start['id']}/retry",
        headers=headers_a,
        json={
            "task_overrides": [
                {
                    "task_id": t_write["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "existing.txt",
                        "content": "Modified overwrite payload",
                        "overwrite": True,
                    },
                }
            ]
        },
    )
    assert w_mod.status_code == 200
    assert w_mod.json()["status"] == "AWAITING_APPROVAL"
    assert w_mod.json()["human_approved"] is False
    assert existing_target.read_text(encoding="utf-8") == "already here"

    # Retry changing tool identity to http_api_post (different restricted tool) also forces AWAITING_APPROVAL
    w_swap = client.post(
        f"/api/executions/{w_start['id']}/retry",
        headers=headers_a,
        json={
            "human_approved": True,
            "task_overrides": [
                {
                    "task_id": t_write["id"],
                    "tool_name": "http_api_post",
                    "tool_arguments": {
                        "url": "https://api.example.com/hook",
                        "json_body": {"ok": True},
                    },
                }
            ],
        },
    )
    assert w_swap.status_code == 200
    assert w_swap.json()["status"] == "AWAITING_APPROVAL"
    assert w_swap.json()["human_approved"] is False

    # Cannot smuggle task_overrides inside /approve itself
    bad_approve = client.post(
        f"/api/executions/{w_start['id']}/approve",
        headers=headers_a,
        json={
            "task_overrides": [
                {
                    "task_id": t_write["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "smuggled.txt",
                        "content": "smuggled",
                        "overwrite": True,
                    },
                }
            ]
        },
    )
    assert bad_approve.status_code == 422

    # Clean DB hash check: ExecutionSession.approved_spec_hash is cleared when invalidated
    with get_session_factory()() as db:
        exec_row = db.get(ExecutionSession, uuid.UUID(w_start["id"]))
        assert exec_row is not None
        assert exec_row.approved_spec_hash is None


# ---------------------------------------------------------------------------
# Priority B: LangGraph Workflow Approval Binding
# ---------------------------------------------------------------------------


def test_workflow_approval_binding_and_override_invalidation(
    isolated_final_sec_db: Path,
) -> None:
    """Bind workflow approval cryptographically and invalidate whenever tool, permission, or args change."""
    _ = isolated_final_sec_db
    client = TestClient(app)
    headers_a = _register_and_login(
        client, email="wf_bind_a@agentflow.dev", full_name="Workflow Alice"
    )
    headers_b = _register_and_login(
        client, email="wf_bind_b@agentflow.dev", full_name="Workflow Bob"
    )

    # 1. Original approval followed by unchanged resume -> COMPLETED, repeated resume -> 409
    wf1 = client.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": f"{WORKFLOW_GOAL} (Run 1)",
            "max_tasks": 3,
            "granted_permissions": ["COMPUTE", "TRANSFORM", "READ", "WRITE"],
            "task_overrides": [
                {"tool_name": "python_calculate", "tool_arguments": {"expression": "2 + 3"}}
            ],
        },
    ).json()
    wf1_id = wf1["id"]
    assert wf1["workflow_status"] == "AWAITING_APPROVAL"

    # Cross-user approve & resume rejected
    assert client.post(f"/api/orchestration/{wf1_id}/approve", headers=headers_b).status_code == 403
    assert client.post(f"/api/orchestration/{wf1_id}/resume", headers=headers_b).status_code == 403

    app1 = client.post(f"/api/orchestration/{wf1_id}/approve", headers=headers_a)
    assert app1.status_code == 200
    assert app1.json()["workflow_status"] == "APPROVED"

    res1 = client.post(f"/api/orchestration/{wf1_id}/resume", headers=headers_a)
    assert res1.status_code == 200
    assert res1.json()["workflow_status"] == "COMPLETED"

    # Repeated resume after COMPLETED returns 409 Conflict
    assert client.post(f"/api/orchestration/{wf1_id}/resume", headers=headers_a).status_code == 409

    # 2. Original approval followed by changed tool, changed args, and READ-to-WRITE change
    wf2 = client.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": f"{WORKFLOW_GOAL} (Run 2)",
            "max_tasks": 3,
            "granted_permissions": ["COMPUTE", "TRANSFORM", "READ", "WRITE"],
            "task_overrides": [
                {"tool_name": "python_calculate", "tool_arguments": {"expression": "10 + 5"}}
            ],
        },
    ).json()
    wf2_id = wf2["id"]
    assert client.post(f"/api/orchestration/{wf2_id}/approve", headers=headers_a).status_code == 200

    # 2a. Changed tool on resume -> invalidates approval, returns AWAITING_APPROVAL without executing
    chg_tool = client.post(
        f"/api/orchestration/{wf2_id}/resume",
        headers=headers_a,
        json={
            "task_overrides": [
                {
                    "tool_name": "json_process",
                    "tool_arguments": {"operation": "count", "data": [1, 2, 3]},
                }
            ]
        },
    )
    assert chg_tool.status_code == 200
    assert chg_tool.json()["workflow_status"] == "AWAITING_APPROVAL"
    assert chg_tool.json()["human_approval_required"] is True
    assert chg_tool.json()["execution_session_id"] is None

    # Cannot resume while AWAITING_APPROVAL
    assert client.post(f"/api/orchestration/{wf2_id}/resume", headers=headers_a).status_code == 409

    # Re-approve -> becomes APPROVED again
    assert client.post(f"/api/orchestration/{wf2_id}/approve", headers=headers_a).status_code == 200

    # 2b. Changed arguments on resume -> also invalidates approval
    chg_args = client.post(
        f"/api/orchestration/{wf2_id}/resume",
        headers=headers_a,
        json={
            "task_overrides": [
                {
                    "tool_name": "json_process",
                    "tool_arguments": {"operation": "count", "data": [1, 2, 3, 4]},
                }
            ]
        },
    )
    assert chg_args.status_code == 200
    assert chg_args.json()["workflow_status"] == "AWAITING_APPROVAL"
    assert chg_args.json()["execution_session_id"] is None

    # Re-approve -> change READ to WRITE -> invalidates approval & blocks WRITE execution!
    assert client.post(f"/api/orchestration/{wf2_id}/approve", headers=headers_a).status_code == 200
    read_to_write = client.post(
        f"/api/orchestration/{wf2_id}/resume",
        headers=headers_a,
        json={
            "task_overrides": [
                {
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "wf_write_gated.txt",
                        "content": "Written only after explicit re-approval",
                        "overwrite": True,
                    },
                }
            ]
        },
    )
    assert read_to_write.status_code == 200
    assert read_to_write.json()["workflow_status"] == "AWAITING_APPROVAL"
    assert not list(isolated_final_sec_db.rglob("wf_write_gated.txt"))

    # Now owner explicitly re-approves WRITE override and resumes -> succeeds & writes file!
    assert client.post(f"/api/orchestration/{wf2_id}/approve", headers=headers_a).status_code == 200
    final_res = client.post(f"/api/orchestration/{wf2_id}/resume", headers=headers_a)
    assert final_res.status_code == 200
    assert final_res.json()["workflow_status"] == "COMPLETED"
    assert list(isolated_final_sec_db.rglob("wf_write_gated.txt"))


# ---------------------------------------------------------------------------
# Priority C: Checkpoint & Workflow Secret Encryption, Tampering & Key Fail-Closed
# ---------------------------------------------------------------------------


def test_workflow_checkpoint_encryption_integrity_and_key_fail_closed(
    isolated_final_sec_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Encrypt secrets at rest, scan DB rows for cleartext, fail closed on missing key or tampering."""
    _ = isolated_final_sec_db
    client = TestClient(app)
    headers = _register_and_login(
        client, email="cp_crypto@agentflow.dev", full_name="Crypto Auditor"
    )

    fake_tool_secret = "FakeApiSecret_TOOL_999111"
    fake_override_secret = "FakeOverrideBearer_888222"
    fake_header_secret = "FakeHeaderAuth_777333"
    fake_frag_secret = "FragSecret444"

    wf = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={
            "goal": f"{WORKFLOW_GOAL} (Encrypted Checkpoints)",
            "max_tasks": 3,
            "granted_permissions": ["COMPUTE", "READ", "WRITE"],
            "tool_requests": [
                {
                    "tool_id": "http_api_post",
                    "arguments": {
                        "url": f"https://api.example.com/events?api_key={fake_tool_secret}#{fake_frag_secret}",
                        "headers": {"Authorization": f"Bearer {fake_header_secret}"},
                        "json_body": {"payload": "safe"},
                    },
                }
            ],
            "task_overrides": [
                {
                    "tool_name": "http_api_post",
                    "tool_arguments": {
                        "url": f"https://api.example.com/override?token={fake_override_secret}",
                        "headers": {"X-Api-Key": fake_header_secret},
                    },
                }
            ],
        },
    )
    assert wf.status_code == 201
    wf_id = wf.json()["id"]
    assert wf.json()["current_stage"] == "TOOL_APPROVAL"

    # Scan ALL DB tables/columns & API response for any plaintext secret!
    api_text = wf.text
    for secret_val in (fake_tool_secret, fake_override_secret, fake_header_secret, fake_frag_secret):
        assert secret_val not in api_text

    with get_session_factory()() as db:
        wf_row = db.get(WorkflowRun, uuid.UUID(wf_id))
        assert wf_row is not None
        assert wf_row.encrypted_task_overrides is not None
        assert wf_row.encrypted_task_overrides.startswith("AES256GCM:v1:")
        for secret_val in (fake_tool_secret, fake_override_secret, fake_header_secret, fake_frag_secret):
            assert secret_val not in str(wf_row.task_overrides_json)
            assert secret_val not in wf_row.encrypted_task_overrides
            assert secret_val not in str(wf_row.messages_json)
            assert secret_val not in str(wf_row.stage_history_json)
            assert secret_val not in str(wf_row.errors_json)

        checkpoints = db.scalars(
            select(WorkflowCheckpoint).where(WorkflowCheckpoint.workflow_id == uuid.UUID(wf_id))
        ).all()
        assert len(checkpoints) >= 1
        for cp in checkpoints:
            assert cp.checkpoint_type == "enc_v1"
            assert cp.metadata_type == "enc_v1"
            assert cp.checkpoint_b64.startswith("AES256GCM:v1:")
            assert cp.metadata_b64.startswith("AES256GCM:v1:")
            for item in cp.writes_json or []:
                assert item["value_type"] == "enc_v1"
                assert item["value_b64"].startswith("AES256GCM:v1:")
            joined_cp = f"{cp.checkpoint_b64}|{cp.metadata_b64}|{cp.writes_json}"
            for secret_val in (fake_tool_secret, fake_override_secret, fake_header_secret, fake_frag_secret):
                assert secret_val not in joined_cp

        # Trusted server-side decrypt succeeds & matches original overrides
        enc_key = get_settings().require_workflow_encryption_key()
        decrypted = decrypt_json_payload(
            wf_row.encrypted_task_overrides,
            encryption_key=enc_key,
            aad=f"wf:{wf_id}:task_overrides",
        )
        assert fake_override_secret in decrypted[0]["tool_arguments"]["url"]

        # Tampering with encrypted override, AAD, or key must fail closed!
        with pytest.raises(WorkflowSecretIntegrityError):
            decrypt_json_payload(
                wf_row.encrypted_task_overrides,
                encryption_key=enc_key,
                aad=f"wf:{uuid.uuid4()}:task_overrides",
            )
        tampered_override = wf_row.encrypted_task_overrides[:-4] + (
            "AAAA" if not wf_row.encrypted_task_overrides.endswith("AAAA") else "BBBB"
        )
        with pytest.raises(WorkflowSecretIntegrityError):
            decrypt_json_payload(
                tampered_override,
                encryption_key=enc_key,
                aad=f"wf:{wf_id}:task_overrides",
            )

        # Tampering with latest checkpoint ciphertext in DB fails closed (HTTP 409)
        cp_latest = checkpoints[-1]
        orig_b64 = cp_latest.checkpoint_b64
        cp_latest.checkpoint_b64 = orig_b64[:-4] + ("AAAA" if not orig_b64.endswith("AAAA") else "BBBB")
        db.commit()

    tampered_resume = client.post(f"/api/orchestration/{wf_id}/approve", headers=headers)
    assert tampered_resume.status_code == 409

    # Missing, placeholder, or too-short encryption keys must fail closed!
    with pytest.raises(WorkflowEncryptionKeyError):
        encrypt_json_payload({"a": 1}, encryption_key="", aad="test")
    with pytest.raises(WorkflowEncryptionKeyError):
        encrypt_json_payload({"a": 1}, encryption_key="short-key", aad="test")
    with pytest.raises(WorkflowEncryptionKeyError):
        SQLAlchemyCheckpointSaver(get_session_factory(), WorkflowCheckpoint, encryption_key=None)

    monkeypatch.delenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("WORKFLOW_ENCRYPTION_KEY", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", Path(isolated_final_sec_db) / "missing.env")
    get_settings.cache_clear()

    missing_key_resp = client.post(
        "/api/orchestration/start",
        headers=headers,
        json={"goal": f"{WORKFLOW_GOAL} (No Key)", "max_tasks": 3},
    )
    assert missing_key_resp.status_code == 503


# ---------------------------------------------------------------------------
# Priority D & E: Workflow Exception Logging + URL Fragment Redaction
# ---------------------------------------------------------------------------


def test_workflow_exception_logging_and_error_redaction(
    isolated_final_sec_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Ensure deliberate exceptions containing fake secrets do not leak into persisted workflow errors, APIs, or logs."""
    _ = isolated_final_sec_db
    fake_api_key = "sk-fake-exception-key-1234567890"
    fake_bearer = "Bearer eyJhbGciOiJIUzI1NiJ9.FakePayload12.FakeSig34"
    fake_url = "https://alice:pwSecret@api.example.com/v1?api_key=QuerySecret_555#FragSecret666"

    class _LeakyAdapter:
        def prepare_external_tools(self, **_kwargs):
            raise RuntimeError(
                f"Prepared failed for {fake_url} with key={fake_api_key} and {fake_bearer}"
            )

        def run_research(self, **_kwargs):
            raise RuntimeError(f"Research leaked {fake_api_key} calling {fake_url}")

        def run_planner(self, **_kwargs):
            raise RuntimeError(f"Planner leaked {fake_bearer}")

        def validate_plan(self, **_kwargs):
            return {"is_valid": True}

        def get_plan_state(self, **_kwargs):
            return {}

        def run_execution(self, **_kwargs):
            raise RuntimeError(f"Exec leaked {fake_url} and {fake_api_key}")

        def retry_execution(self, **_kwargs):
            return {}

        def get_execution_details(self, **_kwargs):
            return {}

    nodes = OrchestrationNodes(_LeakyAdapter())  # type: ignore[arg-type]
    state_base = {
        "workflow_id": str(uuid.uuid4()),
        "user_id": str(uuid.uuid4()),
        "original_goal": WORKFLOW_GOAL,
        "granted_permissions": ["READ"],
        "tool_requests": [{"tool_id": "http_api_get", "arguments": {"url": "https://api.example.com"}}],
        "plan_status": "APPROVED",
        "approval_decision": "APPROVED",
        "planning_session_id": str(uuid.uuid4()),
    }

    for res in (
        nodes.tool_preparation(state_base),
        nodes.research_agent(state_base),
        nodes.planner_agent(state_base),
        nodes.execution_agent(state_base),
    ):
        serialized = str(res)
        assert "RuntimeError" in serialized
        for secret in (fake_api_key, "eyJhbGciOiJIUzI1NiJ9", "pwSecret", "QuerySecret_555", "FragSecret666"):
            assert secret not in serialized

    # Verify tool_service DB failure warning does not leak via logger.exception traceback
    with get_session_factory()() as db:
        def _boom(*_a, **_kw):
            raise SQLAlchemyError(f"DB failed with {fake_api_key} and {fake_bearer}")

        monkeypatch.setattr(db, "commit", _boom)
        with caplog.at_level("WARNING"):
            from app.core.exceptions import ServiceDatabaseError

            with pytest.raises(ServiceDatabaseError):
                tool_service.set_tool_enabled(
                    db,
                    owner_id=uuid.uuid4(),
                    tool_id="http_api_get",
                    enabled=True,
                )
        for secret in (fake_api_key, "eyJhbGciOiJIUzI1NiJ9"):
            assert secret not in caplog.text


def test_url_fragment_and_secret_redaction() -> None:
    """Strip all URL fragments unconditionally while redacting query/userinfo/encoded secrets."""
    cases = [
        ("https://api.example.com/v1?page=2#secret123", "secret123", "page=2"),
        ("https://api.example.com/v1#access_token=Tok999", "Tok999", "api.example.com/v1"),
        (
            "https://alice:Pass777@api.example.com/items?api%5Fkey=EncKey888&limit=10#opaque",
            "Pass777",
            "limit=10",
        ),
        (
            "https://api.example.com/cb?token=Tok123&author=bob#frag",
            "Tok123",
            "author=bob",
        ),
    ]
    for raw_url, secret, preserved in cases:
        cleaned = redact_url_secrets(raw_url)
        assert secret not in cleaned
        assert "#" not in cleaned
        assert preserved in cleaned

    assert "EncKey888" not in redact_url_secrets(
        "https://api.example.com/items?api%5Fkey=EncKey888&limit=10#opaque"
    )
    assert "FakeBearerXYZ" not in redact_sensitive_text(
        "Error calling https://api.example.com/path#frag with Bearer FakeBearerXYZ123"
    )
    assert "frag" not in redact_sensitive_text(
        "Called https://api.example.com/path?ok=1#frag"
    )


def test_standalone_execution_encrypted_specs_retry_recovery_and_tamper(
    isolated_final_sec_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Encrypt standalone ExecutionSession specs at rest so retry/approval keeps live credentials without plaintext DB storage."""
    _ = isolated_final_sec_db
    import httpx
    from ai_engine.tools import ControlledHttpClient, ReliableToolExecutor
    from app.core.exceptions import WorkflowIntegrityError
    from app.services import execution_service

    client = TestClient(app)
    headers_a = _register_and_login(
        client, email="exec_crypto_a@agentflow.dev", full_name="Exec Crypto Alice"
    )
    headers_b = _register_and_login(
        client, email="exec_crypto_b@agentflow.dev", full_name="Exec Crypto Bob"
    )

    proj = client.post(
        "/api/projects", headers=headers_a, json={"name": "Encrypted Exec Specs Project"}
    ).json()
    task_post = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Authenticated webhook delivery"},
    ).json()
    task_retry = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Transient webhook retry recovery"},
    ).json()

    live_api_key = "LiveStandaloneQueryKey_84729"
    live_bearer = "LiveStandaloneBearer_61934"
    live_body_secret = "LiveStandaloneBodySecret_50281"
    live_calls: list[dict[str, object]] = []
    fail_budget = {"remaining": 3}

    def _mock_http(request: httpx.Request) -> httpx.Response:
        live_calls.append(
            {
                "method": request.method,
                "url": str(request.url),
                "auth": request.headers.get("authorization", ""),
                "body": request.content.decode("utf-8", errors="ignore"),
            }
        )
        if request.url.path == "/retry-target" and fail_budget["remaining"] > 0:
            fail_budget["remaining"] -= 1
            return httpx.Response(502, text="upstream glitch")
        return httpx.Response(
            200,
            json={"delivered": True},
            headers={"content-type": "application/json"},
        )

    mock_http_cli = ControlledHttpClient(
        allowed_hosts=["api.example.com"],
        dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
        transport=httpx.MockTransport(_mock_http),
    )

    orig_build = execution_service.build_execution_agent_for_user

    def _patched_build(owner_id: uuid.UUID):
        ext_reg = tool_service.build_external_tool_registry_for_user(
            owner_id, http_client=mock_http_cli
        )
        from ai_engine.execution import ExecutionAgent

        return ExecutionAgent(
            workspace_root=execution_service._resolve_user_workspace(owner_id),
            max_file_bytes=get_settings().execution_max_file_bytes,
            external_tool_executor=ReliableToolExecutor(
                ext_reg, sleep_fn=lambda _s: None
            ),
        )

    monkeypatch.setattr(execution_service, "build_execution_agent_for_user", _patched_build)

    # 1. Initial start (WRITE -> AWAITING_APPROVAL): plaintext never stored, encrypted payload preserved
    start_resp = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task_post["id"],
            "granted_permissions": ["READ", "WRITE"],
            "task_overrides": [
                {
                    "task_id": task_post["id"],
                    "tool_name": "http_api_post",
                    "tool_arguments": {
                        "url": f"https://api.example.com/hook?api_key={live_api_key}&mode=live",
                        "headers": {"Authorization": f"Bearer {live_bearer}"},
                        "json_body": {"secret": live_body_secret},
                    },
                }
            ],
        },
    )
    assert start_resp.status_code == 201
    exec_data = start_resp.json()
    exec_id = exec_data["id"]
    assert exec_data["status"] == "AWAITING_APPROVAL"
    for secret in (live_api_key, live_bearer, live_body_secret):
        assert secret not in start_resp.text

    with get_session_factory()() as db:
        row = db.get(ExecutionSession, uuid.UUID(exec_id))
        assert row is not None
        assert row.encrypted_task_specs is not None
        assert row.encrypted_task_specs.startswith("AES256GCM:v1:")
        for secret in (live_api_key, live_bearer, live_body_secret):
            assert secret not in str(row.task_specs_json)
            assert secret not in row.encrypted_task_specs

    # Cross-user approve/retry blocked with 403
    assert client.post(f"/api/executions/{exec_id}/approve", headers=headers_b).status_code == 403
    assert client.post(f"/api/executions/{exec_id}/retry", headers=headers_b).status_code == 403

    # 2. Explicit owner approval decrypts specs in trusted path & transmits live credentials!
    approve_resp = client.post(f"/api/executions/{exec_id}/approve", headers=headers_a)
    assert approve_resp.status_code == 200
    assert approve_resp.json()["status"] == "SUCCEEDED"
    assert len(live_calls) == 1
    assert live_api_key in str(live_calls[0]["url"])
    assert live_bearer in str(live_calls[0]["auth"])
    assert live_body_secret in str(live_calls[0]["body"])
    for secret in (live_api_key, live_bearer, live_body_secret):
        assert secret not in approve_resp.text

    # 3. Retry recovery on FAILED standalone READ execution recovers using encrypted credentials
    fail_resp = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task_retry["id"],
            "granted_permissions": ["READ"],
            "task_overrides": [
                {
                    "task_id": task_retry["id"],
                    "tool_name": "http_api_get",
                    "tool_arguments": {
                        "url": f"https://api.example.com/retry-target?api_key={live_api_key}",
                        "headers": {"Authorization": f"Bearer {live_bearer}"},
                    },
                }
            ],
        },
    )
    assert fail_resp.status_code == 201
    retry_id = fail_resp.json()["id"]
    assert fail_resp.json()["status"] == "FAILED"
    for secret in (live_api_key, live_bearer):
        assert secret not in fail_resp.text

    live_calls.clear()
    recover_resp = client.post(f"/api/executions/{retry_id}/retry", headers=headers_a)
    assert recover_resp.status_code == 200
    assert recover_resp.json()["status"] == "SUCCEEDED"
    assert len(live_calls) == 1
    assert live_api_key in str(live_calls[0]["url"])
    assert live_bearer in str(live_calls[0]["auth"])
    for secret in (live_api_key, live_bearer):
        assert secret not in recover_resp.text

    # 4. Tampering, AAD cross-session swap, null encrypted column & missing key fail closed
    t_tamper = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Tamper target"},
    ).json()
    tamper_start = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": t_tamper["id"],
            "granted_permissions": ["READ"],
            "queue_only": True,
            "task_overrides": [
                {
                    "task_id": t_tamper["id"],
                    "tool_name": "http_api_get",
                    "tool_arguments": {"url": f"https://api.example.com/q?api_key={live_api_key}"},
                }
            ],
        },
    ).json()
    tamper_id = tamper_start["id"]

    with get_session_factory()() as db:
        t_row = db.get(ExecutionSession, uuid.UUID(tamper_id))
        e_row = db.get(ExecutionSession, uuid.UUID(exec_id))
        assert t_row is not None and e_row is not None
        saved_cipher = t_row.encrypted_task_specs
        assert saved_cipher is not None

        # AAD swap from another ExecutionSession must fail closed (409)
        t_row.encrypted_task_specs = e_row.encrypted_task_specs
        db.commit()
    assert client.post(f"/api/executions/{tamper_id}/retry", headers=headers_a).status_code == 409

    # Null encrypted_task_specs must fail closed (409)
    with get_session_factory()() as db:
        t_row = db.get(ExecutionSession, uuid.UUID(tamper_id))
        assert t_row is not None
        t_row.encrypted_task_specs = None
        db.commit()
    assert client.post(f"/api/executions/{tamper_id}/retry", headers=headers_a).status_code == 409

    # Bit-flipped ciphertext must fail closed (409)
    with get_session_factory()() as db:
        t_row = db.get(ExecutionSession, uuid.UUID(tamper_id))
        assert t_row is not None
        t_row.encrypted_task_specs = saved_cipher[:-4] + (
            "AAAA" if not saved_cipher.endswith("AAAA") else "BBBB"
        )
        db.commit()
    assert client.post(f"/api/executions/{tamper_id}/retry", headers=headers_a).status_code == 409

    # Restore valid ciphertext, then remove encryption key -> must fail closed (503)
    with get_session_factory()() as db:
        t_row = db.get(ExecutionSession, uuid.UUID(tamper_id))
        assert t_row is not None
        t_row.encrypted_task_specs = saved_cipher
        db.commit()

    monkeypatch.delenv("AGENTFLOW_WORKFLOW_ENCRYPTION_KEY", raising=False)
    monkeypatch.delenv("WORKFLOW_ENCRYPTION_KEY", raising=False)
    monkeypatch.setitem(
        Settings.model_config, "env_file", Path(isolated_final_sec_db) / "missing.env"
    )
    get_settings.cache_clear()
    monkeypatch.setattr(execution_service, "build_execution_agent_for_user", orig_build)

    assert client.post(f"/api/executions/{tamper_id}/retry", headers=headers_a).status_code == 503
    no_key_start = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task_post["id"],
            "granted_permissions": ["COMPUTE", "READ"],
            "task_overrides": [
                {
                    "task_id": task_post["id"],
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "1 + 1"},
                }
            ],
        },
    )
    assert no_key_start.status_code == 503


def test_secret_only_change_invalidates_execution_approval_and_redacts_events(
    isolated_final_sec_db: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Changing only a credential invalidates prior approval hash; ExecutionEvent persistence redacts secrets without mutating originals."""
    _ = isolated_final_sec_db
    from ai_engine.execution import ExecutionAgent, ExecutionTaskSpec
    from ai_engine.execution.schemas import (
        ExecutionEngineResult,
        ExecutionEventRecord,
    )
    from ai_engine.tools import ControlledHttpClient, ReliableToolExecutor
    from app.models.execution import ExecutionEvent, ExecutionTaskAttempt, ToolExecutionRecord
    from app.services import execution_service

    client = TestClient(app)
    headers = _register_and_login(
        client, email="secret_delta@agentflow.dev", full_name="Secret Delta Tester"
    )
    proj = client.post(
        "/api/projects", headers=headers, json={"name": "Secret Delta Project"}
    ).json()
    task_id = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers,
        json={"title": "Credentialed webhook task"},
    ).json()["id"]

    secret_v1 = "FakeCredAlpha_11111"
    secret_v2 = "FakeCredBeta_22222"
    bearer_secret = "FakeHeaderBearer_33333"
    event_secret = "FakeEventLeak_44444"
    live_urls: list[str] = []
    mode = {"status": 502}

    def _mock_http(request: httpx.Request) -> httpx.Response:
        live_urls.append(str(request.url))
        if mode["status"] == 502:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"ok": True}, headers={"content-type": "application/json"})

    mock_http_cli = ControlledHttpClient(
        allowed_hosts=["api.example.com"],
        dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
        transport=httpx.MockTransport(_mock_http),
    )

    def _patched_build(owner_id: uuid.UUID):
        ext_reg = tool_service.build_external_tool_registry_for_user(
            owner_id, http_client=mock_http_cli
        )
        return ExecutionAgent(
            workspace_root=execution_service._resolve_user_workspace(owner_id),
            max_file_bytes=get_settings().execution_max_file_bytes,
            external_tool_executor=ReliableToolExecutor(ext_reg, sleep_fn=lambda _s: None),
        )

    monkeypatch.setattr(execution_service, "build_execution_agent_for_user", _patched_build)

    # 1. Start restricted HTTP POST with secret_v1 -> pauses AWAITING_APPROVAL
    start_resp = client.post(
        "/api/executions/start",
        headers=headers,
        json={
            "task_id": task_id,
            "granted_permissions": ["READ", "WRITE"],
            "max_retries": 2,
            "task_overrides": [
                {
                    "task_id": task_id,
                    "tool_name": "http_api_post",
                    "tool_arguments": {
                        "url": f"https://api.example.com/sync?api_key={secret_v1}&env=prod",
                        "headers": {"Authorization": f"Bearer {bearer_secret}"},
                        "json_body": {"action": "sync"},
                    },
                }
            ],
        },
    )
    assert start_resp.status_code == 201
    exec_id = start_resp.json()["id"]
    assert start_resp.json()["status"] == "AWAITING_APPROVAL"

    # 2. Owner approves -> upstream returns 502 -> FAILED while binding approved_spec_hash (hash_v1)
    with caplog.at_level("WARNING"):
        fail_approve = client.post(f"/api/executions/{exec_id}/approve", headers=headers)
    assert fail_approve.status_code == 200
    assert fail_approve.json()["status"] == "FAILED"
    assert secret_v1 in live_urls[0]

    with get_session_factory()() as db:
        row = db.get(ExecutionSession, uuid.UUID(exec_id))
        assert row is not None
        hash_v1 = row.approved_spec_hash
        assert hash_v1 is not None

        # Verify event persistence redaction does not mutate caller's in-memory event object
        orig_details = {
            "url": f"https://api.example.com/e?api_key={event_secret}&page=1",
            "headers": {"Authorization": f"Bearer {event_secret}"},
        }
        mem_event = ExecutionEventRecord(
            sequence_no=1,
            level="INFO",
            event_type="diagnostic",
            message=f"Calling https://api.example.com/e?api_key={event_secret}",
            details=orig_details,
        )

        class _StubAgent:
            def execute(self, *_a, **_kw):
                return ExecutionEngineResult(
                    status="SUCCEEDED",
                    total_tasks=0,
                    completed_tasks=0,
                    events=[mem_event],
                )

        execution_service._persist_engine_outcome(
            db,
            execution=row,
            agent=_StubAgent(),  # type: ignore[arg-type]
            specs=[],
            attempt_number=2,
            starting_event_seq=900,
        )
        # In-memory event object remains unmutated
        assert event_secret in mem_event.message
        assert event_secret in orig_details["url"]
        db.flush()
        persisted_ev = db.scalar(
            select(ExecutionEvent).where(
                ExecutionEvent.execution_id == row.id,
                ExecutionEvent.sequence_no == 901,
            )
        )
        assert persisted_ev is not None
        assert event_secret not in persisted_ev.message
        assert event_secret not in str(persisted_ev.details_json)
        assert "page=1" in persisted_ev.details_json["url"]
        db.rollback()

    # 3. Retry changing ONLY api_key (secret_v1 -> secret_v2), keeping tool and other args identical
    new_spec = ExecutionTaskSpec(
        task_id=task_id,
        title="Credentialed webhook task",
        execution_order=1,
        tool_name="http_api_post",
        tool_arguments={
            "url": f"https://api.example.com/sync?api_key={secret_v2}&env=prod",
            "headers": {"Authorization": f"Bearer {bearer_secret}"},
            "json_body": {"action": "sync"},
        },
        requires_human_approval=False,
    )
    hash_v2 = execution_service._compute_execution_spec_hash([new_spec], ["READ", "WRITE"])
    assert hash_v2 != hash_v1

    live_urls.clear()
    retry_mod = client.post(
        f"/api/executions/{exec_id}/retry",
        headers=headers,
        json={
            "task_overrides": [
                {
                    "task_id": task_id,
                    "tool_name": "http_api_post",
                    "tool_arguments": {
                        "url": f"https://api.example.com/sync?api_key={secret_v2}&env=prod",
                        "headers": {"Authorization": f"Bearer {bearer_secret}"},
                        "json_body": {"action": "sync"},
                    },
                }
            ]
        },
    )
    assert retry_mod.status_code == 200
    assert retry_mod.json()["status"] == "AWAITING_APPROVAL"
    assert retry_mod.json()["human_approved"] is False
    assert live_urls == []  # Did not reuse hash_v1 approval to execute secret_v2

    # 4. Re-approve with mock returning 200 -> sends secret_v2, never leaks secrets anywhere
    mode["status"] = 200
    final_ok = client.post(f"/api/executions/{exec_id}/approve", headers=headers)
    assert final_ok.status_code == 200
    assert final_ok.json()["status"] == "SUCCEEDED"
    assert live_urls == [f"https://api.example.com/sync?api_key={secret_v2}&env=prod"]

    with get_session_factory()() as db:
        exec_row = db.get(ExecutionSession, uuid.UUID(exec_id))
        assert exec_row is not None
        assert exec_row.approved_spec_hash != hash_v1
        attempts = db.scalars(
            select(ExecutionTaskAttempt).where(ExecutionTaskAttempt.execution_id == exec_row.id)
        ).all()
        records = db.scalars(
            select(ToolExecutionRecord).where(ToolExecutionRecord.execution_id == exec_row.id)
        ).all()
        events = db.scalars(
            select(ExecutionEvent).where(ExecutionEvent.execution_id == exec_row.id)
        ).all()
        blob = (
            f"{exec_row.task_specs_json}|{exec_row.structured_output_json}|{exec_row.error_message}|"
            f"{[(a.tool_input_json, a.tool_output_json, a.error_message) for a in attempts]}|"
            f"{[(r.arguments_json, r.output_json, r.error_message) for r in records]}|"
            f"{[(e.message, e.details_json) for e in events]}|{final_ok.text}|{caplog.text}"
        )
        for secret in (secret_v1, secret_v2, bearer_secret):
            assert secret not in blob


def test_legacy_null_encrypted_specs_lifecycle_handling(
    isolated_final_sec_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Legacy pre-0010 ExecutionSessions with encrypted_task_specs=NULL remain readable/cancellable/deletable and fail 409 on retry/approve."""
    _ = isolated_final_sec_db
    from ai_engine.tools import ControlledHttpClient, ReliableToolExecutor
    from app.models.enums import ExecutionStatus
    from app.models.execution import ExecutionEvent
    from app.models.user import User
    from app.services import execution_service

    client = TestClient(app)
    headers = _register_and_login(
        client, email="legacy_exec@agentflow.dev", full_name="Legacy Operator"
    )
    proj = client.post(
        "/api/projects", headers=headers, json={"name": "Legacy Executions Project"}
    ).json()
    task_a = client.post(
        f"/api/projects/{proj['id']}/tasks", headers=headers, json={"title": "Legacy awaiting"}
    ).json()["id"]
    task_b = client.post(
        f"/api/projects/{proj['id']}/tasks", headers=headers, json={"title": "Legacy failed"}
    ).json()["id"]

    live_calls: list[str] = []

    def _never_called(request: httpx.Request) -> httpx.Response:
        live_calls.append(str(request.url))
        return httpx.Response(200, json={"unexpected": True})

    mock_http_cli = ControlledHttpClient(
        allowed_hosts=["api.example.com"],
        dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
        transport=httpx.MockTransport(_never_called),
    )

    def _patched_build(owner_id: uuid.UUID):
        ext_reg = tool_service.build_external_tool_registry_for_user(
            owner_id, http_client=mock_http_cli
        )
        from ai_engine.execution import ExecutionAgent

        return ExecutionAgent(
            workspace_root=execution_service._resolve_user_workspace(owner_id),
            max_file_bytes=get_settings().execution_max_file_bytes,
            external_tool_executor=ReliableToolExecutor(ext_reg, sleep_fn=lambda _s: None),
        )

    monkeypatch.setattr(execution_service, "build_execution_agent_for_user", _patched_build)

    legacy_await_id = uuid.uuid4()
    legacy_fail_id = uuid.uuid4()
    with get_session_factory()() as db:
        owner = db.scalar(select(User).where(User.email == "legacy_exec@agentflow.dev"))
        assert owner is not None
        legacy_specs_redacted = [
            {
                "task_id": task_a,
                "title": "Legacy awaiting",
                "execution_order": 1,
                "tool_name": "http_api_post",
                "tool_arguments": {"url": "https://api.example.com/hook?api_key=%5BREDACTED%5D"},
                "requires_human_approval": True,
            }
        ]
        legacy_fail_specs_redacted = [
            {
                "task_id": task_b,
                "title": "Legacy failed",
                "execution_order": 1,
                "tool_name": "http_api_get",
                "tool_arguments": {"url": "https://api.example.com/get?api_key=%5BREDACTED%5D"},
                "requires_human_approval": False,
            }
        ]
        db.add(
            ExecutionSession(
                id=legacy_await_id,
                owner_id=owner.id,
                project_id=uuid.UUID(proj["id"]),
                task_id=uuid.UUID(task_a),
                status=ExecutionStatus.AWAITING_APPROVAL,
                granted_permissions_json=["READ", "WRITE"],
                human_approved=False,
                task_specs_json=legacy_specs_redacted,
                encrypted_task_specs=None,
                structured_output_json={},
            )
        )
        db.add(
            ExecutionSession(
                id=legacy_fail_id,
                owner_id=owner.id,
                project_id=uuid.UUID(proj["id"]),
                task_id=uuid.UUID(task_b),
                status=ExecutionStatus.FAILED,
                granted_permissions_json=["READ"],
                human_approved=False,
                task_specs_json=legacy_fail_specs_redacted,
                encrypted_task_specs=None,
                structured_output_json={},
                error_message="Pre-migration transient failure",
            )
        )
        db.add(
            ExecutionEvent(
                execution_id=legacy_await_id,
                sequence_no=1,
                level="INFO",
                event_type="awaiting_human_approval",
                message="Legacy execution paused.",
                details_json={},
            )
        )
        db.commit()

    # Listing, reading, and reading events succeed
    list_resp = client.get("/api/executions", headers=headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["total"] == 2
    assert client.get(f"/api/executions/{legacy_await_id}", headers=headers).status_code == 200
    assert client.get(f"/api/executions/{legacy_fail_id}", headers=headers).status_code == 200
    ev_resp = client.get(f"/api/executions/{legacy_await_id}/events", headers=headers)
    assert ev_resp.status_code == 200
    assert ev_resp.json()["total"] == 1

    # Approve & retry fail safely with 409 without executing tools with [REDACTED]
    assert client.post(f"/api/executions/{legacy_await_id}/approve", headers=headers).status_code == 409
    assert client.post(f"/api/executions/{legacy_await_id}/retry", headers=headers).status_code == 409
    assert client.post(f"/api/executions/{legacy_fail_id}/retry", headers=headers).status_code == 409
    assert live_calls == []

    # Cancel active legacy NULL row cleanly -> CANCELLED, then delete both terminal NULL rows -> 204
    cancel_resp = client.post(f"/api/executions/{legacy_await_id}/cancel", headers=headers)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "CANCELLED"
    assert client.delete(f"/api/executions/{legacy_await_id}", headers=headers).status_code == 204
    assert client.delete(f"/api/executions/{legacy_fail_id}", headers=headers).status_code == 204
    assert client.get("/api/executions", headers=headers).json()["total"] == 0
