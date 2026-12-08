"""Security regression tests verifying Phase 9 audit remediations (Fixes A through G)."""

import ipaddress
from pathlib import Path
import socket
import sys
import time
import uuid

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import httpcore
import httpx
import pytest
from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from ai_engine.tools import (  # noqa: E402
    ControlledHttpClient,
    ExternalToolSecurityError,
    ExternalToolTimeoutError,
    redact_sensitive_data,
    redact_sensitive_text,
    redact_url_secrets,
    validate_and_resolve_external_http_url,
    validate_external_http_url,
)
from ai_engine.tools.http_client import _PinnedNetworkBackend, _is_forbidden_ip  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory, reset_db_state  # noqa: E402
from app.main import app  # noqa: E402
from app.models.execution import ExecutionSession, ExecutionTaskAttempt, ToolExecutionRecord  # noqa: E402
from app.models.tools import ExternalToolExecution  # noqa: E402
from app.services import tool_service  # noqa: E402

ALEMBIC_INI = BACKEND_DIR / "alembic.ini"


@pytest.fixture
def isolated_sec_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolated SQLite database migrated to Alembic head for Phase 9 security tests."""
    db_file = tmp_path / "phase9_sec.db"
    exec_ws = tmp_path / "exec_ws"
    rag_ws = tmp_path / "rag_ws"
    exec_ws.mkdir(parents=True, exist_ok=True)
    rag_ws.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite+pysqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "phase9-security-test-key-at-least-32chars")
    monkeypatch.setenv(
        "AGENTFLOW_WORKFLOW_ENCRYPTION_KEY",
        "phase9-sec-workflow-encryption-key-32ch",
    )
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
# Fix A: DNS Rebinding & TOCTOU IP Pinning
# ---------------------------------------------------------------------------


def test_dns_rebinding_prevented_by_pinned_socket_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Resolve hostname once, pin validated IP on socket connect, and preserve Host/SNI."""
    dns_calls = {"count": 0}
    connected_targets: list[tuple[str, int]] = []
    seen_host_headers: list[str] = []

    def _rebinding_resolver(host: str, port: int | None):
        dns_calls["count"] += 1
        if dns_calls["count"] == 1:
            return [(2, 1, 6, "", ("93.184.216.34", port or 80))]
        # Any second OS/HTTP DNS lookup attempts to rebind to localhost!
        return [(2, 1, 6, "", ("127.0.0.1", port or 80))]

    # If httpcore or OS calls socket.getaddrinfo directly during connect, it gets 127.0.0.1
    monkeypatch.setattr(socket, "getaddrinfo", _rebinding_resolver)

    class _FakeStream(httpcore.NetworkStream):
        def __init__(self) -> None:
            self._buf = bytearray()

        def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
            _ = (max_bytes, timeout)
            if self._buf:
                out = bytes(self._buf)
                self._buf.clear()
                return out
            return b""

        def write(self, buffer: bytes, timeout: float | None = None) -> None:
            _ = timeout
            text = buffer.decode("latin-1", errors="ignore")
            for line in text.splitlines():
                if line.lower().startswith("host:"):
                    seen_host_headers.append(line.split(":", 1)[1].strip())
            body = b'{"pinned":true}'
            self._buf.extend(
                (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode("latin-1")
                + body
            )

        def close(self) -> None:
            return None

        def start_tls(self, ssl_context, server_hostname=None, timeout=None):
            _ = (ssl_context, server_hostname, timeout)
            return self

        def get_extra_info(self, info: str):
            return None

    def _mock_super_connect_tcp(self_backend, host, port, timeout=None, local_address=None, socket_options=None):
        _ = (self_backend, timeout, local_address, socket_options)
        connected_targets.append((host, port))
        # Fail if connect ever receives an unpinned hostname or rebound private IP
        assert host == "93.184.216.34"
        assert host != "127.0.0.1"
        return _FakeStream()

    monkeypatch.setattr(httpcore.SyncBackend, "connect_tcp", _mock_super_connect_tcp)

    client = ControlledHttpClient(
        allowed_hosts=["api.example.com"],
        dns_resolver=_rebinding_resolver,
    )
    out = client.execute_request(
        method="GET",
        url="http://api.example.com/status?public=1",
    )
    assert out.status_code == 200
    assert out.body_json == {"pinned": True}
    assert dns_calls["count"] == 1
    assert connected_targets == [("93.184.216.34", 80)]
    assert "api.example.com" in seen_host_headers

    # HTTPS pinned transport preserves verify=True SSLContext & SNI host in httpx Request
    validated_url, hostname, ips = validate_and_resolve_external_http_url(
        "https://api.example.com/secure",
        allowed_hosts=["api.example.com"],
        dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )
    assert validated_url == "https://api.example.com/secure"
    assert ips == ["93.184.216.34"]
    pinned_transport, backend = client._build_pinned_transport(hostname, ips)
    assert pinned_transport._pool._ssl_context is not None
    # Unpinned host must fail closed on _PinnedNetworkBackend
    with pytest.raises(ExternalToolSecurityError, match="unpinned"):
        backend.connect_tcp("evil.com", 443)


# ---------------------------------------------------------------------------
# Fix B: URL Query-String Secret Redaction
# ---------------------------------------------------------------------------


def test_url_query_secret_redaction_and_live_transmission(
    isolated_sec_db: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Redact all sensitive URL query params from DB/errors while preserving non-sensitive params & live request."""
    _ = isolated_sec_db
    client = TestClient(app)
    headers = _register_and_login(
        client,
        email="sec_redaction@example.com",
        full_name="Redaction Auditor",
    )

    secret_params = [
        ("api_key", "AIzaSecretApiKey999"),
        ("key", "KeySecret888"),
        ("token", "TokSecret777"),
        ("access_token", "AccTokSecret666"),
        ("refresh_token", "RefTokSecret555"),
        ("secret", "SecretVal444"),
        ("password", "PassVal333"),
        ("auth", "AuthVal222"),
        ("authorization", "BearerRaw111"),
        ("signature", "SigFull000"),
        ("sig", "ShortSig987"),
        ("client_secret", "ClientSec654"),
    ]
    for pname, pval in secret_params:
        url = f"https://api.example.com/data?{pname}={pval}&author=alice&page=2"
        redacted = redact_url_secrets(url)
        assert pval not in redacted
        assert "[REDACTED]" in redacted or "%5BREDACTED%5D" in redacted
        assert "author=alice" in redacted
        assert "page=2" in redacted

    # URL-encoded parameter name (`api%5Fkey` -> `api_key`) and encoded value must also redact
    encoded_url = "https://api.example.com/v1?api%5Fkey=my%2Bsecret%2Fvalue&format=json"
    redacted_encoded = redact_url_secrets(encoded_url)
    assert "my%2Bsecret" not in redacted_encoded
    assert "my+secret" not in redacted_encoded
    assert "format=json" in redacted_encoded

    # End-to-end tool call: live HTTP receives real secret, DB/API never persist cleartext secret
    seen_live_urls: list[str] = []
    live_secret = "SuperSecretQueryValue_98765"

    def _mock_http(request: httpx.Request) -> httpx.Response:
        seen_live_urls.append(str(request.url))
        if request.url.path == "/fail":
            raise httpx.ConnectError(f"Failed calling {request.url}", request=request)
        return httpx.Response(
            200,
            json={"echo_url": str(request.url), "client_secret": "ResponseSecret_321"},
            headers={"content-type": "application/json"},
        )

    with get_session_factory()() as db:
        from app.models.user import User

        user_obj = db.query(User).filter(User.email == "sec_redaction@example.com").one()
        http_cli = ControlledHttpClient(
            allowed_hosts=["api.example.com"],
            dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
            transport=httpx.MockTransport(_mock_http),
        )
        reg = tool_service.build_external_tool_registry_for_user(user_obj.id, http_client=http_cli)

        from app.schemas.tools import ExternalToolExecuteRequest

        ok_exec = tool_service.request_tool_execution(
            db,
            owner_id=user_obj.id,
            payload=ExternalToolExecuteRequest(
                tool_id="http_api_get",
                arguments={
                    "url": f"https://api.example.com/ok?api_key={live_secret}&page=1",
                    "headers": {"X-Api-Key": "HeaderSecret_456"},
                },
                granted_permissions=["READ"],
            ),
            registry=reg,
        )
        assert live_secret in seen_live_urls[0]
        assert live_secret not in str(ok_exec.arguments)
        assert live_secret not in str(ok_exec.output)
        assert "ResponseSecret_321" not in str(ok_exec.output)
        assert "HeaderSecret_456" not in str(ok_exec.arguments)
        assert "page=1" in ok_exec.output["url"]

        # Error message must redact query secret too
        from ai_engine.tools import ReliableToolExecutor

        fail_exec = tool_service.request_tool_execution(
            db,
            owner_id=user_obj.id,
            payload=ExternalToolExecuteRequest(
                tool_id="http_api_get",
                arguments={"url": f"https://api.example.com/fail?token={live_secret}&v=2"},
                granted_permissions=["READ"],
            ),
            registry=reg,
            executor=ReliableToolExecutor(reg, sleep_fn=lambda _s: None),
        )
        assert fail_exec.status.value == "FAILED"
        assert live_secret not in (fail_exec.error_message or "")

        row = db.get(ExternalToolExecution, ok_exec.id)
        assert row is not None
        assert live_secret not in str(row.arguments_json)
        assert live_secret not in str(row.output_json)


# ---------------------------------------------------------------------------
# Fix C: Strict IP, IPv6 Transition, Alternate Formats, Backslash & Ports
# ---------------------------------------------------------------------------


def test_ip_obfuscations_ipv6_ports_and_backslashes_blocked() -> None:
    """Block non-global/CGNAT/6to4/Teredo/mapped IPs, decimal/hex/octal IPs, backslashes, and bad ports."""
    for ip_str in (
        "100.64.0.1",  # CGNAT RFC 6598
        "100.127.255.254",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "2002:7f00:1::",  # 6to4 -> 127.0.0.1
        "2002:a9fe:a9fe::",  # 6to4 -> 169.254.169.254
        "2001:0:4136:e378:8000:63bf:3fff:fdd2",  # Teredo / non-global check
        "192.0.2.1",  # TEST-NET-1 non-global
        "198.18.0.1",  # Benchmarking non-global
        "fe80::1",
        "fc00::1",
        "::1",
    ):
        assert _is_forbidden_ip(ipaddress.ip_address(ip_str)) is True

    assert _is_forbidden_ip(ipaddress.ip_address("93.184.216.34")) is False

    allowed = ["api.example.com", "*.trusted.org"]
    pub_dns = lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))]

    for blocked_url in (
        "http://2130706433/",
        "http://0x7f000001/",
        "http://0177.0.0.1/",
        "http://127.1/",
        "https://api.example.com\\@evil.com/",
        "https://api.example.com/a\\b",
        "https://user:pass@api.example.com/",
        "https://sub.localhost/admin",
        "https://api.example.com:22/",
        "https://api.example.com:5432/",
        "https://api.example.com:6379/",
        "https://api.example.com:8080/",
    ):
        with pytest.raises(ExternalToolSecurityError):
            validate_external_http_url(blocked_url, allowed_hosts=allowed, dns_resolver=pub_dns)

    # Custom port allowlist permits explicitly configured port
    assert (
        validate_external_http_url(
            "https://api.example.com:8443/health",
            allowed_hosts=allowed,
            allowed_ports=(80, 443, 8443),
            dns_resolver=pub_dns,
        )
        == "https://api.example.com:8443/health"
    )


# ---------------------------------------------------------------------------
# Fix D, E, G: Execution Approval Enforcement, Input Redaction & Audit Metadata
# ---------------------------------------------------------------------------


def test_execution_approval_enforcement_input_redaction_and_workflow_audit(
    isolated_sec_db: Path,
) -> None:
    """Enforce separate approval on WRITE tools, redact ExecutionTaskAttempt inputs, and record audit metadata."""
    _ = isolated_sec_db
    client = TestClient(app)
    headers_a = _register_and_login(
        client, email="sec_exec_a@example.com", full_name="Exec Security Alice"
    )
    headers_b = _register_and_login(
        client, email="sec_exec_b@example.com", full_name="Exec Security Bob"
    )

    proj = client.post(
        "/api/projects",
        headers=headers_a,
        json={"name": "Secure Execution Project"},
    ).json()
    task = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Guarded execution task", "requires_human_approval": False},
    ).json()

    # 1. Safe READ Phase 9 external tool (csv_analyze) runs cleanly via /api/executions/start without approval!
    csv_exec = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task["id"],
            "granted_permissions": ["READ"],
            "task_overrides": [
                {
                    "task_id": task["id"],
                    "tool_name": "csv_analyze",
                    "tool_arguments": {"csv_text": "col\n10\n20"},
                }
            ],
        },
    )
    assert csv_exec.status_code == 201
    assert csv_exec.json()["status"] == "SUCCEEDED"

    # 2. WRITE tool CANNOT bypass approval using human_approved=true in initial /executions/start!
    task_write = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Restricted write task", "requires_human_approval": False},
    ).json()
    bypass_attempt = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task_write["id"],
            "granted_permissions": ["READ", "WRITE"],
            "human_approved": True,
            "task_overrides": [
                {
                    "task_id": task_write["id"],
                    "tool_name": "workspace_write_file",
                    "tool_arguments": {
                        "relative_path": "sec_out.txt",
                        "content": "secret token sk-proj1234567890abcdef and password=mySecretPassword123",
                        "overwrite": True,
                    },
                }
            ],
        },
    )
    assert bypass_attempt.status_code == 201
    bypass_data = bypass_attempt.json()
    assert bypass_data["status"] == "AWAITING_APPROVAL"
    assert bypass_data["human_approved"] is False

    # Verify DB ExecutionTaskAttempt.tool_input_json & task_specs_json NEVER stored raw secrets
    with get_session_factory()() as db:
        exec_row = db.get(ExecutionSession, uuid.UUID(bypass_data["id"]))
        assert exec_row is not None
        assert "sk-proj1234567890abcdef" not in str(exec_row.task_specs_json)
        att_rows = db.scalars(
            select(ExecutionTaskAttempt).where(ExecutionTaskAttempt.execution_id == exec_row.id)
        ).all()
        assert len(att_rows) == 1
        assert "sk-proj1234567890abcdef" not in str(att_rows[0].tool_input_json)

    # 3. Cross-user approval blocked (403); same-user /approve executes cleanly
    assert (
        client.post(f"/api/executions/{bypass_data['id']}/approve", headers=headers_b).status_code
        == 403
    )
    approved_exec = client.post(
        f"/api/executions/{bypass_data['id']}/approve",
        headers=headers_a,
    )
    assert approved_exec.status_code == 200
    assert approved_exec.json()["status"] == "SUCCEEDED"

    # 4. Also verify redact_sensitive_data on http_api_post ToolExecutionRecord / ExecutionTaskAttempt
    task_http_secret = client.post(
        f"/api/projects/{proj['id']}/tasks",
        headers=headers_a,
        json={"title": "Secret redaction HTTP check"},
    ).json()
    http_start = client.post(
        "/api/executions/start",
        headers=headers_a,
        json={
            "task_id": task_http_secret["id"],
            "granted_permissions": ["READ", "WRITE"],
            "human_approved": True,
            "task_overrides": [
                {
                    "task_id": task_http_secret["id"],
                    "tool_name": "http_api_post",
                    "tool_arguments": {
                        "url": "https://api.example.com/hook?api_key=InlineUrlSecret_999",
                        "headers": {"Authorization": "Bearer HeaderBearer_888"},
                        "json_body": {"password": "BodyPassword_777"},
                    },
                }
            ],
        },
    )
    assert http_start.status_code == 201
    assert http_start.json()["status"] == "AWAITING_APPROVAL"
    with get_session_factory()() as db:
        att = db.scalar(
            select(ExecutionTaskAttempt).where(
                ExecutionTaskAttempt.execution_id == uuid.UUID(http_start.json()["id"])
            )
        )
        assert att is not None
        serialized = str(att.tool_input_json)
        assert "InlineUrlSecret_999" not in serialized
        assert "HeaderBearer_888" not in serialized
        assert "BodyPassword_777" not in serialized

    # 5. LangGraph workflow HITL TOOL_APPROVAL records approved_by_user_id, approval_decision, approved_at
    wf_start = client.post(
        "/api/orchestration/start",
        headers=headers_a,
        json={
            "goal": "Write audit file via workflow tool approval gate",
            "max_tasks": 3,
            "granted_permissions": ["READ", "WRITE"],
            "tool_requests": [
                {
                    "tool_id": "workspace_write_file",
                    "arguments": {
                        "relative_path": "wf_audit.txt",
                        "content": "Workflow audit pass",
                        "overwrite": True,
                    },
                }
            ],
        },
    )
    assert wf_start.status_code == 201
    wf_id = wf_start.json()["id"]
    assert wf_start.json()["current_stage"] == "TOOL_APPROVAL"

    wf_app = client.post(f"/api/orchestration/{wf_id}/approve", headers=headers_a)
    assert wf_app.status_code == 200
    assert wf_app.json()["current_stage"] == "HUMAN_APPROVAL"

    with get_session_factory()() as db:
        tool_exec_row = db.scalar(
            select(ExternalToolExecution).where(
                ExternalToolExecution.workflow_run_id == uuid.UUID(wf_id)
            )
        )
        assert tool_exec_row is not None
        assert tool_exec_row.status.value == "SUCCEEDED"
        assert tool_exec_row.approved_by_user_id == tool_exec_row.owner_id
        assert tool_exec_row.approval_decision == "APPROVED"
        assert tool_exec_row.approved_at is not None


# ---------------------------------------------------------------------------
# Fix F: Overall Streaming Deadline & Timeout Setting Wiring
# ---------------------------------------------------------------------------


def test_http_overall_streaming_deadline_and_timeout_config_wiring(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Enforce total wall-clock streaming deadline against slow dripper and wire external_tool_timeout_seconds."""

    class _SlowDripStream(httpx.SyncByteStream):
        def __iter__(self):
            for _ in range(10):
                time.sleep(0.04)
                yield b"chunk-"

    def _slow_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=_SlowDripStream())

    client = ControlledHttpClient(
        allowed_hosts=["api.example.com"],
        dns_resolver=lambda _h, _p: [(2, 1, 6, "", ("93.184.216.34", 443))],
        transport=httpx.MockTransport(_slow_handler),
    )

    with pytest.raises(ExternalToolTimeoutError, match="overall deadline"):
        client.execute_request(
            method="GET",
            url="https://api.example.com/slow",
            timeout_seconds=0.12,
        )

    # Verify settings.external_tool_timeout_seconds propagates into built tool definitions
    monkeypatch.setenv("AGENTFLOW_EXTERNAL_TOOL_TIMEOUT_SECONDS", "4.5")
    monkeypatch.setenv("AGENTFLOW_EXECUTION_WORKSPACE_ROOT", str(tmp_path / "ws_cfg"))
    get_settings.cache_clear()
    reg = tool_service.build_external_tool_registry_for_user(uuid.uuid4())
    assert reg.get_entry("http_api_get").definition.timeout_seconds == 4.5
    assert reg.get_entry("http_api_post").definition.timeout_seconds == 4.5
    assert reg.get_entry("web_search").definition.timeout_seconds == 4.5
