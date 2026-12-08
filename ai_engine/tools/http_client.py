"""Controlled HTTP GET/POST client with DNS-pinned SSRF protection, strict IP/URL checks & streaming deadline."""

import ipaddress
import re
import socket
import time
from typing import Any, Callable, Literal
from urllib.parse import urlparse

import httpcore
import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from ai_engine.tools.schemas import (
    ExternalToolConfigurationError,
    ExternalToolError,
    ExternalToolRateLimitError,
    ExternalToolSecurityError,
    ExternalToolTimeoutError,
    ExternalToolTransientError,
    ExternalToolValidationError,
    redact_sensitive_data,
    redact_sensitive_text,
    redact_url_secrets,
)

DEFAULT_ALLOWED_HTTP_PORTS: tuple[int, ...] = (80, 443)

_BLOCKED_HOSTNAMES: frozenset[str] = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata.google.internal",
        "metadata",
        "169.254.169.254",
        "100.100.100.200",
    }
)

_NON_GLOBAL_V4_NETS: tuple[ipaddress.IPv4Network, ...] = (
    ipaddress.IPv4Network("0.0.0.0/8"),
    ipaddress.IPv4Network("10.0.0.0/8"),
    ipaddress.IPv4Network("100.64.0.0/10"),  # CGNAT (RFC 6598)
    ipaddress.IPv4Network("127.0.0.0/8"),
    ipaddress.IPv4Network("169.254.0.0/16"),  # Link-local & AWS/Azure IMDS
    ipaddress.IPv4Network("172.16.0.0/12"),
    ipaddress.IPv4Network("192.0.0.0/24"),
    ipaddress.IPv4Network("192.0.2.0/24"),
    ipaddress.IPv4Network("192.168.0.0/16"),
    ipaddress.IPv4Network("198.18.0.0/15"),
    ipaddress.IPv4Network("198.51.100.0/24"),
    ipaddress.IPv4Network("203.0.113.0/24"),
    ipaddress.IPv4Network("224.0.0.0/4"),
    ipaddress.IPv4Network("240.0.0.0/4"),
)

_OCTAL_OR_HEX_LABEL_RE = re.compile(r"^(?:0x[0-9a-f]+|0[0-7]+)$", re.IGNORECASE)
_ALL_NUMERIC_DOTTED_RE = re.compile(r"^[0-9a-fx.]+$", re.IGNORECASE)


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True for any non-global, private, loopback, CGNAT, metadata, 6to4/Teredo/mapped IP."""
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None and _is_forbidden_ip(ip_obj.ipv4_mapped):
            return True
        if ip_obj.sixtofour is not None and _is_forbidden_ip(ip_obj.sixtofour):
            return True
        if ip_obj.teredo is not None:
            for inner in ip_obj.teredo:
                if _is_forbidden_ip(inner):
                    return True

    if isinstance(ip_obj, ipaddress.IPv4Address):
        if any(ip_obj in net for net in _NON_GLOBAL_V4_NETS):
            return True

    return (
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _is_unusual_ip_hostname(hostname: str) -> bool:
    """Reject decimal integer, hex, octal, or shortened dotted-IP hostnames (e.g. 2130706433, 0177.0.0.1)."""
    clean = hostname.strip().lower().rstrip(".")
    if not clean:
        return True
    if clean.isdigit():  # e.g. 2130706433 or 0
        return True
    if clean.startswith("0x") and all(c in "0123456789abcdef" for c in clean[2:]):
        return True
    if _ALL_NUMERIC_DOTTED_RE.match(clean):
        parts = clean.split(".")
        # Standard dotted quad is parsed cleanly by ipaddress.ip_address(); shortened or octal/hex is suspect
        if len(parts) < 4:
            return True
        if any(_OCTAL_OR_HEX_LABEL_RE.match(p) for p in parts):
            return True
    return False


def _host_matches_allowlist(
    hostname: str,
    allowed_hosts: list[str] | set[str] | tuple[str, ...],
) -> bool:
    """Verify target hostname matches exact host or `*.domain` entry in allowlist."""
    target = hostname.strip().lower().rstrip(".")
    for raw_entry in allowed_hosts:
        pattern = raw_entry.strip().lower().rstrip(".")
        if not pattern:
            continue
        if pattern.startswith("*."):
            suffix = pattern[2:]
            if target == suffix or target.endswith(f".{suffix}"):
                return True
        elif target == pattern:
            return True
    return False


def validate_and_resolve_external_http_url(
    url: str,
    *,
    allowed_hosts: list[str] | tuple[str, ...] | set[str],
    allowed_ports: tuple[int, ...] = DEFAULT_ALLOWED_HTTP_PORTS,
    dns_resolver: Callable[[str, int | None], list[Any]] = socket.getaddrinfo,
) -> tuple[str, str, list[str]]:
    """Validate URL, ports, allowlist & SSRF targets once, returning `(url, hostname, validated_ips)`."""
    cleaned = (url or "").strip()
    if not cleaned or len(cleaned) > 2048:
        raise ExternalToolValidationError("HTTP URL must be between 1 and 2048 characters.")
    if any(ch.isspace() or ch in {"\x00", "\\"} for ch in cleaned):
        raise ExternalToolSecurityError(
            "HTTP URL contains disallowed whitespace, null bytes, or backslashes."
        )

    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"}:
        raise ExternalToolSecurityError(
            f"Unsupported URL scheme '{parsed.scheme or '(none)'}'. Only http/https are permitted."
        )
    if parsed.username or parsed.password:
        raise ExternalToolSecurityError("Embedded credentials in URLs are forbidden.")

    try:
        explicit_port = parsed.port
    except ValueError as exc:
        raise ExternalToolSecurityError(f"Invalid port in HTTP URL: {exc}") from exc

    effective_port = explicit_port or (443 if parsed.scheme == "https" else 80)
    if effective_port not in allowed_ports:
        raise ExternalToolSecurityError(
            f"Destination port {effective_port} is not in allowed ports {list(allowed_ports)}."
        )

    hostname = (parsed.hostname or "").strip("[]").strip().lower().rstrip(".")
    if not hostname:
        raise ExternalToolSecurityError("HTTP URL must include a valid destination hostname.")

    if (
        hostname in _BLOCKED_HOSTNAMES
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
        or hostname.endswith(".localhost")
    ):
        raise ExternalToolSecurityError(
            f"Access to internal or metadata hostname '{hostname}' is blocked by SSRF policy."
        )

    # Reject literal non-global IP addresses & alternate decimal/octal/hex IP obfuscations
    try:
        literal_ip = ipaddress.ip_address(hostname)
    except ValueError:
        literal_ip = None

    if literal_ip is None and _is_unusual_ip_hostname(hostname):
        raise ExternalToolSecurityError(
            f"Unusual or obfuscated numeric IP hostname '{hostname}' is forbidden."
        )

    if literal_ip is not None and _is_forbidden_ip(literal_ip):
        raise ExternalToolSecurityError(
            f"Access to non-public IP address '{hostname}' is blocked by SSRF policy."
        )

    cleaned_allowlist = [h.strip() for h in allowed_hosts if h and h.strip()]
    if not cleaned_allowlist:
        raise ExternalToolConfigurationError(
            "No approved external HTTP hosts are configured. Set AGENTFLOW_HTTP_TOOL_ALLOWED_HOSTS."
        )

    if not _host_matches_allowlist(hostname, cleaned_allowlist):
        raise ExternalToolSecurityError(
            f"Destination host '{hostname}' is not in the approved HTTP allowlist."
        )

    if literal_ip is not None:
        return cleaned, hostname, [str(literal_ip)]

    # Single authoritative DNS resolution step — connection will pin strictly to these validated IPs
    try:
        addr_infos = dns_resolver(hostname, effective_port)
    except OSError as exc:
        raise ExternalToolTransientError(
            f"DNS resolution failed for '{hostname}': {redact_sensitive_text(str(exc))}"
        ) from exc

    resolved_ips: list[str] = []
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
        except ValueError:
            continue
        if _is_forbidden_ip(ip_obj):
            raise ExternalToolSecurityError(
                f"Destination '{hostname}' resolved to restricted IP '{ip_obj}'."
            )
        canonical = str(ip_obj)
        if canonical not in resolved_ips:
            resolved_ips.append(canonical)

    if not resolved_ips:
        raise ExternalToolTransientError(
            f"DNS returned no usable public IP addresses for '{hostname}'."
        )

    return cleaned, hostname, resolved_ips


def validate_external_http_url(
    url: str,
    *,
    allowed_hosts: list[str] | tuple[str, ...] | set[str],
    allowed_ports: tuple[int, ...] = DEFAULT_ALLOWED_HTTP_PORTS,
    dns_resolver: Callable[[str, int | None], list[Any]] = socket.getaddrinfo,
) -> str:
    """Strictly validate URL scheme, ports, SSRF targets, DNS-resolved IPs, and host allowlist."""
    validated_url, _, _ = validate_and_resolve_external_http_url(
        url,
        allowed_hosts=allowed_hosts,
        allowed_ports=allowed_ports,
        dns_resolver=dns_resolver,
    )
    return validated_url


class _PinnedNetworkBackend(httpcore.SyncBackend):
    """Socket-level NetworkBackend connecting strictly to pre-validated IPs without re-resolving DNS."""

    def __init__(self, pinned_ips_by_host: dict[str, list[str]]) -> None:
        self._pinned_ips_by_host = {
            host.strip().lower().rstrip("."): list(ips)
            for host, ips in pinned_ips_by_host.items()
        }
        self.connected_ips: list[str] = []

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        normalized = host.strip("[]").strip().lower().rstrip(".")
        pinned_ips = self._pinned_ips_by_host.get(normalized)
        if not pinned_ips:
            raise ExternalToolSecurityError(
                f"Refusing unpinned TCP connection to '{host}' to prevent DNS rebinding."
            )

        last_exc: Exception | None = None
        for ip_literal in pinned_ips:
            try:
                ip_obj = ipaddress.ip_address(ip_literal)
            except ValueError as exc:
                raise ExternalToolSecurityError(f"Invalid pinned IP '{ip_literal}'.") from exc
            if _is_forbidden_ip(ip_obj):
                raise ExternalToolSecurityError(
                    f"Blocked non-global pinned IP address '{ip_literal}'."
                )
            try:
                stream = super().connect_tcp(
                    str(ip_obj),
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
                self.connected_ips.append(str(ip_obj))
                return stream
            except httpcore.ConnectError as exc:
                last_exc = exc
                continue

        if last_exc is not None:
            raise last_exc
        raise ExternalToolSecurityError(f"Unable to establish pinned connection to '{host}'.")


class HttpApiGetArgs(BaseModel):
    """Input schema for controlled external HTTP GET tool."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(..., min_length=8, max_length=2048)
    headers: dict[str, str] = Field(default_factory=dict)
    query_params: dict[str, str | int | float | bool] = Field(default_factory=dict)

    @field_validator("headers")
    @classmethod
    def validate_headers(cls, headers: dict[str, str]) -> dict[str, str]:
        if len(headers) > 20:
            raise ValueError("At most 20 HTTP headers are permitted.")
        for k, v in headers.items():
            if any(c in k or c in v for c in ("\r", "\n", "\x00")):
                raise ValueError("Header names and values must not contain newline or null characters.")
        return headers


class HttpApiPostArgs(HttpApiGetArgs):
    """Input schema for controlled external HTTP POST tool (WRITE / requires human approval)."""

    model_config = ConfigDict(extra="forbid")

    json_body: dict[str, Any] | list[Any] | None = None


class HttpApiOutput(BaseModel):
    """Validated structured response returned by controlled HTTP API calls."""

    method: Literal["GET", "POST"]
    url: str
    status_code: int
    content_type: str | None = None
    body_text: str | None = None
    body_json: Any = None
    truncated: bool = False
    bytes_received: int = 0
    headers_redacted: dict[str, str] = Field(default_factory=dict)


class ControlledHttpClient:
    """Executes DNS-pinned, SSRF-guarded HTTP GET/POST requests with size bounds & deadline."""

    def __init__(
        self,
        *,
        allowed_hosts: list[str] | tuple[str, ...] = (),
        allowed_ports: tuple[int, ...] = DEFAULT_ALLOWED_HTTP_PORTS,
        max_response_bytes: int = 262144,
        default_timeout_seconds: float = 10.0,
        dns_resolver: Callable[[str, int | None], list[Any]] = socket.getaddrinfo,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._allowed_hosts = [h.strip() for h in allowed_hosts if h and h.strip()]
        self._allowed_ports = allowed_ports
        self._max_response_bytes = max(1024, min(int(max_response_bytes), 2 * 1024 * 1024))
        self._default_timeout_seconds = max(0.5, min(float(default_timeout_seconds), 60.0))
        self._dns_resolver = dns_resolver
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return len(self._allowed_hosts) > 0

    def _build_pinned_transport(
        self,
        hostname: str,
        resolved_ips: list[str],
    ) -> tuple[httpx.HTTPTransport, _PinnedNetworkBackend]:
        """Build a fresh HTTPS-verifying transport pinned strictly to `resolved_ips`."""
        backend = _PinnedNetworkBackend({hostname: resolved_ips})
        transport = httpx.HTTPTransport(verify=True)
        ssl_ctx = getattr(transport._pool, "_ssl_context", None)
        transport._pool = httpcore.ConnectionPool(
            ssl_context=ssl_ctx,
            max_connections=1,
            max_keepalive_connections=0,
            network_backend=backend,
        )
        return transport, backend

    def execute_request(
        self,
        *,
        method: Literal["GET", "POST"],
        url: str,
        headers: dict[str, str] | None = None,
        query_params: dict[str, Any] | None = None,
        json_body: Any = None,
        timeout_seconds: float | None = None,
    ) -> HttpApiOutput:
        effective_timeout = (
            max(0.05, float(timeout_seconds))
            if timeout_seconds is not None
            else self._default_timeout_seconds
        )
        validated_url, hostname, resolved_ips = validate_and_resolve_external_http_url(
            url,
            allowed_hosts=self._allowed_hosts,
            allowed_ports=self._allowed_ports,
            dns_resolver=self._dns_resolver,
        )
        if not resolved_ips:
            raise ExternalToolSecurityError("Safe IP pinning could not be guaranteed for target host.")

        req_headers = {"Accept": "application/json, text/plain;q=0.9", **(headers or {})}

        owned_transport: httpx.HTTPTransport | None = None
        if self._transport is not None:
            active_transport = self._transport
        else:
            owned_transport, _ = self._build_pinned_transport(hostname, resolved_ips)
            active_transport = owned_transport

        chunks = bytearray()
        truncated = False
        deadline = time.monotonic() + effective_timeout

        try:
            with httpx.Client(
                timeout=effective_timeout,
                follow_redirects=False,
                transport=active_transport,
            ) as client:
                with client.stream(
                    method,
                    validated_url,
                    headers=req_headers,
                    params=query_params or None,
                    json=json_body if method == "POST" else None,
                ) as response:
                    if 300 <= response.status_code < 400:
                        raise ExternalToolSecurityError(
                            f"HTTP redirect (status {response.status_code}) blocked to prevent SSRF bypass."
                        )

                    for piece in response.iter_bytes():
                        if time.monotonic() > deadline:
                            raise ExternalToolTimeoutError(
                                f"HTTP {method} streaming response exceeded overall deadline of {effective_timeout:.2f}s."
                            )
                        remaining = self._max_response_bytes - len(chunks)
                        if remaining <= 0:
                            truncated = True
                            break
                        if len(piece) > remaining:
                            chunks.extend(piece[:remaining])
                            truncated = True
                            break
                        chunks.extend(piece)

                    status_code = response.status_code
                    content_type = response.headers.get("content-type")
                    resp_headers = redact_sensitive_data(dict(response.headers))
        except ExternalToolError:
            raise
        except httpx.TimeoutException as exc:
            raise ExternalToolTimeoutError(
                f"HTTP {method} request timed out after {effective_timeout:.2f}s."
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalToolTransientError(
                f"HTTP {method} transport error: {redact_sensitive_text(str(exc))}"
            ) from exc

        if status_code == 429:
            raise ExternalToolRateLimitError(
                "Remote HTTP endpoint returned HTTP 429 (rate limited)."
            )
        if status_code >= 500:
            raise ExternalToolTransientError(
                f"Remote HTTP endpoint returned server error (HTTP {status_code})."
            )

        decoded = chunks.decode("utf-8", errors="replace")
        parsed_json: Any = None
        if not truncated and content_type and "json" in content_type.lower():
            try:
                import json

                parsed_json = redact_sensitive_data(json.loads(decoded))
            except Exception:
                parsed_json = None

        return HttpApiOutput(
            method=method,
            url=redact_url_secrets(validated_url),
            status_code=status_code,
            content_type=content_type,
            body_text=None if parsed_json is not None else redact_sensitive_text(decoded[:8000]),
            body_json=parsed_json,
            truncated=truncated,
            bytes_received=len(chunks),
            headers_redacted=resp_headers if isinstance(resp_headers, dict) else {},
        )


__all__ = [
    "ControlledHttpClient",
    "DEFAULT_ALLOWED_HTTP_PORTS",
    "HttpApiGetArgs",
    "HttpApiOutput",
    "HttpApiPostArgs",
    "_PinnedNetworkBackend",
    "validate_and_resolve_external_http_url",
    "validate_external_http_url",
]
