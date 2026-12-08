"""Comprehensive tests for Phase 9 External Tool Integration Framework."""

from pathlib import Path
import sys
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpx
import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.execution import ExecutionAgent, ExecutionTaskSpec  # noqa: E402
from ai_engine.tools import (  # noqa: E402
    ControlledHttpClient,
    ExternalToolApprovalRequiredError,
    ExternalToolConfigurationError,
    ExternalToolRegistry,
    ExternalToolSecurityError,
    ExternalToolValidationError,
    HttpApiWebSearchProvider,
    NullWebSearchProvider,
    ReliableToolExecutor,
    redact_sensitive_data,
    validate_external_http_url,
)
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.schemas.tools import ExternalToolExecuteRequest  # noqa: E402
from app.services import tool_service  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


@pytest.fixture
def isolated_tools_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Apply Alembic migrations through 0009 on isolated SQLite DB & temp workspace."""
    db_file = tmp_path / "phase9_tools.db"
    exec_ws = tmp_path / "exec_ws"
    rag_dir = tmp_path / "rag_ws"
    exec_ws.mkdir(parents=True, exist_ok=True)
    rag_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase9-test-secret-key-at-least-32-chars")
    monkeypatch.setenv(
        "AGENTFLOW_WORKFLOW_ENCRYPTION_KEY",
        "phase9-test-workflow-encryption-key-32ch",
    )
    monkeypatch.setenv("AGENTFLOW_LLM_PROVIDER", "fallback")
    monkeypatch.setenv("AGENTFLOW_EMBEDDING_PROVIDER", "none")
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_PROVIDER", "none")
    monkeypatch.delenv("AGENTFLOW_WEB_SEARCH_API_KEY", raising=False)
    monkeypatch.setenv("AGENTFLOW_HTTP_TOOL_ALLOWED_HOSTS", "api.example.com,*.trusted.org")
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(exec_ws))
    monkeypatch.setenv("AGENTFLOW_RAG_STORAGE_DIR", str(rag_dir))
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


def _public_dns(_host: str, _port: int | None):
    return [(2, 1, 6, "", ("93.184.216.34", 443))]


def _private_dns(_host: str, _port: int | None):
    return [(2, 1, 6, "", ("127.0.0.1", 80))]


def test_ssrf_url_validation_redirects_and_secret_redaction_unit(tmp_path: Path) -> None:
    """Verify strict URL checks, SSRF blocking, DNS rebinding protection, redirect block, and redaction."""
    allowed = ["api.example.com", "*.github.com"]

    assert (
        validate_external_http_url(
            "https://api.example.com/v1/status",
            allowed_hosts=allowed,
            dns_resolver=_public_dns,
        )
        == "https://api.example.com/v1/status"
    )

    for bad_url in [
        "file:///etc/passwd",
        "http://localhost:8000/api",
        "http://127.0.0.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://metadata.google.internal/computeMetadata/v1/",
        "https://10.0.0.5/internal",
        "https://192.168.1.10/router",
        "https://user:pass@api.example.com/secret",
        "https://evil.com/steal",
    ]:
        with pytest.raises(ExternalToolSecurityError):
            validate_external_http_url(bad_url, allowed_hosts=allowed, dns_resolver=_public_dns)

    # DNS rebinding resolving allowed hostname to 127.0.0.1 must be blocked
    with pytest.raises(ExternalToolSecurityError, match="restricted IP"):
        validate_external_http_url(
            "https://api.example.com/v1/rebind",
            allowed_hosts=allowed,
            dns_resolver=_private_dns,
        )

    # Redirect blocking (302) & size truncation
    def _mock_transport_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/redirect":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/secret"})
        if request.url.path == "/huge":
            return httpx.Response(200, text="A" * 5000, headers={"content-type": "text/plain"})
        return httpx.Response(
            200,
            json={"ok": True, "access_token": "secret-tok-123456"},
            headers={"content-type": "application/json", "set-cookie": "session=xyz"},
        )

    client = ControlledHttpClient(
        allowed_hosts=["api.example.com"],
        max_response_bytes=1024,
        dns_resolver=_public_dns,
        transport=httpx.MockTransport(_mock_transport_handler),
    )

    with pytest.raises(ExternalToolSecurityError, match="redirect"):
        client.execute_request(method="GET", url="https://api.example.com/redirect")

    huge_out = client.execute_request(method="GET", url="https://api.example.com/huge")
    assert huge_out.truncated is True
    assert huge_out.bytes_received == 1024

    ok_out = client.execute_request(method="GET", url="https://api.example.com/json")
    assert ok_out.body_json["access_token"] == "[REDACTED]"
    assert ok_out.headers_redacted["set-cookie"] == "[REDACTED]"

    # Secret redaction helper unit checks
    redacted = redact_sensitive_data(
        {
            "headers": {"Authorization": "Bearer super_secret_token_999", "X-Custom": "safe"},
            "note": "key sk-proj1234567890abcdef and ghp_abcdef1234567890",
        }
    )
    assert redacted["headers"]["Authorization"] == "[REDACTED]"
    assert redacted["headers"]["X-Custom"] == "safe"
    assert "sk-proj" not in redacted["note"]
    assert "ghp_" not in redacted["note"]
    assert tmp_path.exists()


def test_web_search_retries_timeout_and_non_idempotent_policy(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify web_search preserves source URLs, handles errors/429 backoff retries, and skips retry on POST."""
    null_ws = NullWebSearchProvider()
    assert null_ws.is_configured is False
    with pytest.raises(ExternalToolConfigurationError):
        null_ws.search(query="agentflow")

    calls = {"search": 0, "http": 0}

    def _mock_search_transport(request: httpx.Request) -> httpx.Response:
        calls["search"] += 1
        if calls["search"] == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        if calls["search"] == 2:
            raise httpx.ReadTimeout("timed out", request=request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "FastAPI Docs",
                        "url": "https://fastapi.tiangolo.com/",
                        "content": "Modern Python web framework.",
                    }
                ]
            },
        )

    orig_client = httpx.Client

    def _patched_client(*args, **kwargs):
        kwargs.setdefault("transport", httpx.MockTransport(_mock_search_transport))
        return orig_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _patched_client)

    ws_provider = HttpApiWebSearchProvider(provider_name="tavily", api_key="tvly-test-key-1234")
    http_cli = ControlledHttpClient(
        allowed_hosts=["api.example.com"],
        dns_resolver=_public_dns,
        transport=httpx.MockTransport(
            lambda _req: calls.__setitem__("http", calls["http"] + 1)
            or httpx.Response(503, text="unavailable")
        ),
    )
    reg = ExternalToolRegistry(
        workspace_root=tmp_path / "ws",
        web_search_provider=ws_provider,
        http_client=http_cli,
    )
    sleep_delays: list[float] = []
    executor = ReliableToolExecutor(reg, sleep_fn=sleep_delays.append)

    res = executor.execute(
        "web_search",
        {"query": "FastAPI docs", "max_results": 3},
        granted_permissions={"READ"},
    )
    assert res.success is True
    assert res.status == "SUCCEEDED"
    assert res.attempts_made == 3
    assert len(sleep_delays) == 2
    assert res.is_live_data is True
    assert res.output["data_freshness"] == "LIVE_SEARCH"
    assert res.output["results"][0]["url"] == "https://fastapi.tiangolo.com/"

    # Non-idempotent POST must require approval AND must NEVER retry blindly on 503
    with pytest.raises(ExternalToolApprovalRequiredError):
        executor.execute(
            "http_api_post",
            {"url": "https://api.example.com/hook", "json_body": {"a": 1}},
            granted_permissions={"READ", "WRITE"},
            human_approved=False,
        )

    post_res = executor.execute(
        "http_api_post",
        {"url": "https://api.example.com/hook", "json_body": {"a": 1}},
        granted_permissions={"READ", "WRITE"},
        human_approved=True,
    )
    assert post_res.success is False
    assert post_res.attempts_made == 1
    assert calls["http"] == 1


def test_phase9_api_registry_execution_approvals_isolation_and_agents(
    isolated_tools_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end API, permissions, HITL approve/reject/cancel, user isolation, and Agent integration."""
    _ = isolated_tools_env
    client = TestClient(app)

    headers_a = _register_and_login(
        client,
        email="phase9_a@example.com",
        full_name="Phase Nine User A",
    )
    headers_b = _register_and_login(
        client,
        email="phase9_b@example.com",
        full_name="Phase Nine User B",
    )

    # 1. Discovery & Schemas
    list_resp = client.get("/api/tools", headers=headers_a)
    assert list_resp.status_code == 200
    tools_payload = list_resp.json()
    tool_ids = {t["tool_id"] for t in tools_payload["items"]}
    assert {
        "web_search",
        "http_api_get",
        "http_api_post",
        "csv_analyze",
        "data_filter",
        "python_calculate",
        "json_process",
        "workspace_read_file",
        "workspace_write_file",
    }.issubset(tool_ids)

    detail_resp = client.get("/api/tools/csv_analyze", headers=headers_a)
    assert detail_resp.status_code == 200
    assert "properties" in detail_resp.json()["input_schema"]

    missing_tool = client.get("/api/tools/does_not_exist", headers=headers_a)
    assert missing_tool.status_code == 404

    # 2. Data processing tools (csv_analyze, data_filter, python_calculate) + validation error
    bad_csv = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={"tool_id": "csv_analyze", "arguments": {"unknown_field": 123}},
    )
    assert bad_csv.status_code == 422

    csv_exec = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "csv_analyze",
            "arguments": {"csv_text": "task,hours\nAuth,4\nAPI,6\n"},
            "granted_permissions": ["READ"],
            "idempotency_key": "csv-run-1",
        },
    )
    assert csv_exec.status_code == 201
    csv_data = csv_exec.json()
    assert csv_data["status"] == "SUCCEEDED"
    assert csv_data["output"]["row_count"] == 2
    assert csv_data["output"]["column_stats"][1]["sum_value"] == 10.0

    # Idempotency deduplication returns same execution ID cleanly
    csv_dup = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "csv_analyze",
            "arguments": {"csv_text": "task,hours\nAuth,4\nAPI,6\n"},
            "granted_permissions": ["READ"],
            "idempotency_key": "csv-run-1",
        },
    )
    assert csv_dup.status_code == 201
    assert csv_dup.json()["id"] == csv_data["id"]

    # 3. Enable/disable strictly isolated per user
    disable_a = client.patch(
        "/api/tools/data_filter/status",
        headers=headers_a,
        json={"enabled": False},
    )
    assert disable_a.status_code == 200
    assert disable_a.json()["enabled"] is False

    blocked_disabled = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={"tool_id": "data_filter", "arguments": {"rows": []}},
    )
    assert blocked_disabled.status_code == 409

    # User B still has data_filter enabled
    b_filter = client.post(
        "/api/tools/execute",
        headers=headers_b,
        json={
            "tool_id": "data_filter",
            "arguments": {
                "rows": [{"name": "a", "score": 90}, {"name": "b", "score": 40}],
                "predicates": [{"field": "score", "operator": "gt", "value": 50}],
            },
        },
    )
    assert b_filter.status_code == 201
    assert b_filter.json()["output"]["matched_count"] == 1

    # Re-enable for User A
    client.patch("/api/tools/data_filter/status", headers=headers_a, json={"enabled": True})

    # 4. Permissions, HITL Approval / Reject / Cancel + Secret Redaction + Agent cannot self-approve
    no_write_perm = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "workspace_write_file",
            "arguments": {"relative_path": "report.txt", "content": "ok"},
            "granted_permissions": ["READ"],
        },
    )
    assert no_write_perm.status_code == 403

    # Restricted WRITE queues AWAITING_APPROVAL and masks secret header keys
    queued_post = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "http_api_post",
            "arguments": {
                "url": "https://api.example.com/webhook",
                "headers": {"Authorization": "Bearer super_secret_token_abc", "X-Safe": "yes"},
                "json_body": {"status": "ready"},
            },
            "granted_permissions": ["READ", "WRITE"],
            "requested_by_agent": "execution",
        },
    )
    assert queued_post.status_code == 201
    pending_row = queued_post.json()
    assert pending_row["status"] == "AWAITING_APPROVAL"
    assert pending_row["arguments"]["headers"]["Authorization"] == "[REDACTED]"
    assert pending_row["arguments"]["headers"]["X-Safe"] == "yes"

    # User B cannot view, approve, or cancel User A's execution
    assert (
        client.get(f"/api/tools/executions/{pending_row['id']}", headers=headers_b).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/tools/executions/{pending_row['id']}/approve", headers=headers_b
        ).status_code
        == 403
    )

    # Reject pending tool execution cleanly
    rej_resp = client.post(
        f"/api/tools/executions/{pending_row['id']}/reject",
        headers=headers_a,
        json={"reason": "Not needed"},
    )
    assert rej_resp.status_code == 200
    assert rej_resp.json()["status"] == "REJECTED"

    # Queue workspace_write_file, then approve & verify execution succeeded!
    queued_write = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "workspace_write_file",
            "arguments": {"relative_path": "phase9_out.txt", "content": "Approved write!", "overwrite": True},
            "granted_permissions": ["READ", "WRITE"],
        },
    )
    assert queued_write.status_code == 201
    write_id = queued_write.json()["id"]
    assert queued_write.json()["status"] == "AWAITING_APPROVAL"

    app_write = client.post(
        f"/api/tools/executions/{write_id}/approve",
        headers=headers_a,
        json={"reason": "Approved by owner"},
    )
    assert app_write.status_code == 200
    assert app_write.json()["status"] == "SUCCEEDED"
    assert app_write.json()["output"]["bytes_written"] == 15

    # Agent cannot self-approve at service layer
    with get_session_factory()() as db:
        user_a_obj = db.query(User).filter(User.email == "phase9_a@example.com").one()
        self_app_attempt = tool_service.request_tool_execution(
            db,
            owner_id=user_a_obj.id,
            payload=ExternalToolExecuteRequest(
                tool_id="workspace_write_file",
                arguments={"relative_path": "agent_bypass.txt", "content": "nope"},
                granted_permissions=["WRITE"],
                requested_by_agent="planner",
            ),
            allow_pre_approved=True,
            approved_by_user_id=None,
        )
        assert self_app_attempt.status.value == "AWAITING_APPROVAL"

    # Cancel eligible pending execution
    queued_cancel = client.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "workspace_write_file",
            "arguments": {"relative_path": "to_cancel.txt", "content": "cancel"},
            "granted_permissions": ["WRITE"],
        },
    ).json()
    cancel_resp = client.post(
        f"/api/tools/executions/{queued_cancel['id']}/cancel",
        headers=headers_a,
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "CANCELLED"

    # 5. Mocked Web Search + Research Agent + Planner Agent + LangGraph Orchestration HITL Tool Gate
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_PROVIDER", "tavily")
    monkeypatch.setenv("AGENTFLOW_WEB_SEARCH_API_KEY", "tvly-mock-test-secret-key")
    get_settings.cache_clear()

    orig_httpx_client = httpx.Client

    def _mock_search_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "title": "AgentFlow Live Telemetry Spec",
                            "url": "https://docs.example.org/telemetry",
                            "content": "Live search architectural benchmark note.",
                        }
                    ]
                },
            )
        )
        return orig_httpx_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _mock_search_client)

    res_agent_resp = client.post(
        "/api/research/generate",
        headers=headers_a,
        json={
            "goal": "Build telemetry ingestion service with FastAPI",
            "use_rag": False,
            "use_web_search": True,
        },
    )
    assert res_agent_resp.status_code == 201
    hints_joined = " ".join(res_agent_resp.json()["planner_hints"])
    assert "https://docs.example.org/telemetry" in hints_joined

    # LangGraph orchestration with READ tool passes cleanly into Research -> Planner -> HUMAN_APPROVAL
    wf_read = client.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": "Analyze metrics pipeline and prepare deployment plan",
            "max_tasks": 4,
            "tool_requests": [
                {
                    "tool_id": "csv_analyze",
                    "arguments": {"csv_text": "step,ms\nparse,12\nscore,8"},
                }
            ],
        },
    )
    assert wf_read.status_code == 201
    wf_read_data = wf_read.json()
    assert wf_read_data["workflow_status"] == "AWAITING_APPROVAL"
    assert wf_read_data["current_stage"] == "HUMAN_APPROVAL"

    # LangGraph orchestration with WRITE tool pauses FIRST at TOOL_APPROVAL before Research/Planner!
    wf_write = client.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": "Write compliance artifact and create release tasks",
            "max_tasks": 4,
            "granted_permissions": ["READ", "WRITE"],
            "tool_requests": [
                {
                    "tool_id": "workspace_write_file",
                    "arguments": {
                        "relative_path": "langgraph_artifact.txt",
                        "content": "Written via HITL",
                        "overwrite": True,
                    },
                }
            ],
        },
    )
    assert wf_write.status_code == 201
    wf_write_data = wf_write.json()
    assert wf_write_data["workflow_status"] == "AWAITING_APPROVAL"
    assert wf_write_data["current_stage"] == "TOOL_APPROVAL"
    assert wf_write_data["planning_session_id"] is None

    # Approve TOOL_APPROVAL -> executes tool -> runs Research & Planner -> pauses at plan HUMAN_APPROVAL
    wf_after_tool = client.post(
        f"/api/orchestration/{wf_write_data['id']}/approve",
        headers=headers_a,
    )
    assert wf_after_tool.status_code == 200
    assert wf_after_tool.json()["workflow_status"] == "AWAITING_APPROVAL"
    assert wf_after_tool.json()["current_stage"] == "HUMAN_APPROVAL"
    assert wf_after_tool.json()["planning_session_id"] is not None

    # ExecutionAgent executes Phase 9 csv_analyze directly alongside Phase 6B tools
    exec_agent = ExecutionAgent(
        workspace_root=isolated_tools_env / "agent_direct",
        external_tool_executor=ReliableToolExecutor(
            tool_service.build_external_tool_registry_for_user(uuid.uuid4())
        ),
    )
    exec_res = exec_agent.execute(
        [
            ExecutionTaskSpec(
                title="Analyze CSV metrics",
                execution_order=1,
                tool_name="csv_analyze",
                tool_arguments={"csv_text": "col\n1\n2\n3"},
            )
        ],
        granted_permissions={"COMPUTE", "TRANSFORM", "READ"},
    )
    assert exec_res.status == "SUCCEEDED"
    assert exec_res.task_attempts[0].tool_output["row_count"] == 3


def test_alembic_phase9_upgrade_and_downgrade(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify Alembic 0009_phase9_external_tools upgrades and downgrades cleanly."""
    db_file = tmp_path / "phase9_mig.db"
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"
    monkeypatch.setenv("DATABASE_URL", db_url)
    get_settings.cache_clear()
    reset_db_state()

    cfg = Config(str(ALEMBIC_INI))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(cfg, "head")
    reset_db_state()
    command.downgrade(cfg, "0008_phase8_rag_memory")
    reset_db_state()
    command.upgrade(cfg, "head")
    reset_db_state()
    with get_session_factory()() as db:
        assert hash_password("ok")
        assert db is not None


def test_tool_execution_history_deletion_security_and_rollback(
    isolated_tools_env: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify DELETE /api/tools/executions/{id} enforces auth/ownership, active guards, preservation, and rollback."""
    _ = isolated_tools_env
    from sqlalchemy import select
    from sqlalchemy.exc import OperationalError

    from app.models.enums import ExternalToolExecutionStatus
    from app.models.execution import ExecutionSession
    from app.models.project import Project
    from app.models.tools import ExternalToolConfig, ExternalToolExecution
    from app.models.workflow import WorkflowRun

    client_a = TestClient(app)
    client_b = TestClient(app)
    missing_id = str(uuid.uuid4())

    # 1. Unauthenticated requests must be rejected
    assert client_a.delete(f"/api/tools/executions/{missing_id}").status_code == 401

    headers_a = _register_and_login(
        client_a, email="tool_del_a@example.com", full_name="Tool Delete Alice"
    )
    headers_b = _register_and_login(
        client_b, email="tool_del_b@example.com", full_name="Tool Delete Bob"
    )

    # 2. Nonexistent execution returns 404
    assert (
        client_a.delete(f"/api/tools/executions/{missing_id}", headers=headers_a).status_code
        == 404
    )

    # Setup Alice's ExternalToolConfig override, Project, Workflow, standalone Execution, and Bob's record
    assert (
        client_a.patch(
            "/api/tools/data_filter/status", headers=headers_a, json={"enabled": True}
        ).status_code
        == 200
    )
    proj_a = client_a.post(
        "/api/projects", headers=headers_a, json={"name": "Preserved Tool Project"}
    ).json()
    task_a = client_a.post(
        f"/api/projects/{proj_a['id']}/tasks",
        headers=headers_a,
        json={"title": "Preserved task", "requires_human_approval": False},
    ).json()
    standalone_exec_resp = client_a.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task_a["id"],
            "granted_permissions": ["COMPUTE", "READ"],
            "task_overrides": [
                {
                    "task_id": task_a["id"],
                    "tool_name": "python_calculate",
                    "tool_arguments": {"expression": "1 + 1"},
                }
            ],
        },
    )
    assert standalone_exec_resp.status_code == 201
    standalone_exec = standalone_exec_resp.json()
    wf_a = client_a.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": "Preserve workflow during tool execution history deletion.",
            "max_tasks": 3,
            "project_id": proj_a["id"],
        },
    ).json()

    # Alice SUCCEEDED tool execution linked to project & workflow
    succ_exec = client_a.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "csv_analyze",
            "arguments": {"csv_text": "name,score\nalpha,10\nbeta,20"},
            "granted_permissions": ["READ"],
            "project_id": proj_a["id"],
            "workflow_run_id": wf_a["id"],
        },
    )
    assert succ_exec.status_code == 201
    succ_id = succ_exec.json()["id"]

    # Alice FAILED tool execution (missing workspace file -> FAILED)
    fail_exec = client_a.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "workspace_read_file",
            "arguments": {"relative_path": "does_not_exist.txt"},
            "granted_permissions": ["READ"],
        },
    )
    assert fail_exec.status_code == 201
    fail_id = fail_exec.json()["id"]
    assert fail_exec.json()["status"] == "FAILED"

    # Alice CANCELLED execution
    to_cancel = client_a.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "workspace_write_file",
            "arguments": {"relative_path": "cancel_del.txt", "content": "x", "overwrite": True},
            "granted_permissions": ["WRITE"],
        },
    ).json()
    assert (
        client_a.post(
            f"/api/tools/executions/{to_cancel['id']}/cancel", headers=headers_a
        ).status_code
        == 200
    )
    cancel_id = to_cancel["id"]

    # Alice REJECTED execution
    to_reject = client_a.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "workspace_write_file",
            "arguments": {"relative_path": "reject_del.txt", "content": "y", "overwrite": True},
            "granted_permissions": ["WRITE"],
        },
    ).json()
    assert (
        client_a.post(
            f"/api/tools/executions/{to_reject['id']}/reject", headers=headers_a
        ).status_code
        == 200
    )
    reject_id = to_reject["id"]

    # Alice AWAITING_APPROVAL and RUNNING executions (must be protected with 409)
    awaiting_id = client_a.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "workspace_write_file",
            "arguments": {"relative_path": "await_keep.txt", "content": "z", "overwrite": True},
            "granted_permissions": ["WRITE"],
        },
    ).json()["id"]

    running_exec = client_a.post(
        "/api/tools/execute",
        headers=headers_a,
        json={
            "tool_id": "csv_analyze",
            "arguments": {"csv_text": "col\n1"},
            "granted_permissions": ["READ"],
        },
    ).json()
    running_id = running_exec["id"]
    with get_session_factory()() as db:
        row = db.get(ExternalToolExecution, uuid.UUID(running_id))
        assert row is not None
        row.status = ExternalToolExecutionStatus.RUNNING
        db.commit()

    # Bob's SUCCEEDED tool execution (must stay isolated & untouched)
    bob_id = client_b.post(
        "/api/tools/execute",
        headers=headers_b,
        json={
            "tool_id": "csv_analyze",
            "arguments": {"csv_text": "col\n99"},
            "granted_permissions": ["READ"],
        },
    ).json()["id"]

    # 3. Cross-user deletion prevented (403) and record stays intact
    assert (
        client_b.delete(f"/api/tools/executions/{succ_id}", headers=headers_b).status_code == 403
    )
    assert client_a.get(f"/api/tools/executions/{succ_id}", headers=headers_a).status_code == 200

    # 4. Active (RUNNING & AWAITING_APPROVAL) executions cannot be deleted (409)
    assert (
        client_a.delete(f"/api/tools/executions/{running_id}", headers=headers_a).status_code
        == 409
    )
    assert (
        client_a.delete(f"/api/tools/executions/{awaiting_id}", headers=headers_a).status_code
        == 409
    )

    # 5. Terminal executions (SUCCEEDED, FAILED, CANCELLED, REJECTED) delete cleanly (204)
    for term_id in (succ_id, fail_id, cancel_id, reject_id):
        del_resp = client_a.delete(f"/api/tools/executions/{term_id}", headers=headers_a)
        assert del_resp.status_code == 204
        assert (
            client_a.get(f"/api/tools/executions/{term_id}", headers=headers_a).status_code == 404
        )

    # Active rows & Bob's row remain untouched
    alice_hist = client_a.get("/api/tools/executions/history", headers=headers_a).json()
    alice_ids = {item["id"] for item in alice_hist["items"]}
    assert alice_ids == {awaiting_id, running_id}
    assert client_b.get(f"/api/tools/executions/{bob_id}", headers=headers_b).status_code == 200

    # Tool configs, Project, WorkflowRun, and standalone ExecutionSession remain untouched
    with get_session_factory()() as db:
        assert (
            db.scalar(
                select(ExternalToolConfig).where(ExternalToolConfig.tool_id == "data_filter")
            )
            is not None
        )
        assert db.get(Project, uuid.UUID(proj_a["id"])) is not None
        assert db.get(WorkflowRun, uuid.UUID(wf_a["id"])) is not None
        assert db.get(ExecutionSession, uuid.UUID(standalone_exec["id"])) is not None

    # 6. Database failure rolls back transaction and preserves target execution record
    with get_session_factory()() as db:
        r_row = db.get(ExternalToolExecution, uuid.UUID(running_id))
        assert r_row is not None
        r_row.status = ExternalToolExecutionStatus.CANCELLED
        db.commit()

        from app.core.exceptions import ServiceDatabaseError

        def _fail_commit():
            raise OperationalError("DELETE FROM external_tool_executions", {}, Exception("disk I/O"))

        monkeypatch.setattr(db, "commit", _fail_commit)
        with pytest.raises(ServiceDatabaseError):
            tool_service.delete_tool_execution(
                db,
                execution_id=uuid.UUID(running_id),
                owner_id=r_row.owner_id,
            )

    assert client_a.get(f"/api/tools/executions/{running_id}", headers=headers_a).status_code == 200
    assert (
        client_a.delete(f"/api/tools/executions/{running_id}", headers=headers_a).status_code
        == 204
    )
