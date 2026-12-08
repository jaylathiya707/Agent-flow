"""Core Pydantic schemas, permission types, error hierarchy, and secret redaction for Phase 9 tools."""

import re
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field

ToolPermissionLevel = Literal["READ", "WRITE", "DESTRUCTIVE"]
ToolCategoryLiteral = Literal[
    "web_search",
    "http_api",
    "data_processing",
    "workspace_file",
]
ToolExecutionStatusLiteral = Literal[
    "PENDING",
    "AWAITING_APPROVAL",
    "RUNNING",
    "SUCCEEDED",
    "FAILED",
    "CANCELLED",
    "REJECTED",
]


class ExternalToolError(RuntimeError):
    """Base error raised during external tool validation, security, or execution."""

    error_code: str = "TOOL_ERROR"
    retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        error_code: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        if error_code is not None:
            self.error_code = error_code
        if retryable is not None:
            self.retryable = retryable


class ExternalToolNotFoundError(ExternalToolError):
    error_code = "TOOL_NOT_FOUND"


class ExternalToolDisabledError(ExternalToolError):
    error_code = "TOOL_DISABLED"


class ExternalToolConfigurationError(ExternalToolError):
    error_code = "TOOL_NOT_CONFIGURED"


class ExternalToolValidationError(ExternalToolError):
    error_code = "VALIDATION_ERROR"


class ExternalToolPermissionError(ExternalToolError):
    error_code = "PERMISSION_DENIED"


class ExternalToolApprovalRequiredError(ExternalToolError):
    error_code = "APPROVAL_REQUIRED"


class ExternalToolSecurityError(ExternalToolError):
    error_code = "SECURITY_BLOCKED"


class ExternalToolTimeoutError(ExternalToolError):
    error_code = "TIMEOUT"
    retryable = True


class ExternalToolRateLimitError(ExternalToolError):
    error_code = "RATE_LIMITED"
    retryable = True


class ExternalToolTransientError(ExternalToolError):
    error_code = "UPSTREAM_TRANSIENT"
    retryable = True


class ExternalToolCancelledError(ExternalToolError):
    error_code = "CANCELLED"


_SENSITIVE_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "api_key",
        "apikey",
        "x_api_key",
        "x-api-key",
        "key",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "secret_key",
        "password",
        "passwd",
        "auth",
        "authorization",
        "signature",
        "sig",
        "client_secret",
    }
)

_SENSITIVE_KEY_TOKENS: frozenset[str] = (
    frozenset(
        {
            "authorization",
            "proxy-authorization",
            "x-api-key",
            "api-key",
            "apikey",
            "api_key",
            "x-auth-token",
            "auth_token",
            "access_token",
            "refresh_token",
            "secret",
            "secret_key",
            "password",
            "passwd",
            "cookie",
            "set-cookie",
            "token",
            "bearer",
            "private_key",
            "client_secret",
            "signature",
            "sig",
            "auth",
        }
    )
    | _SENSITIVE_QUERY_KEYS
)

_SECRET_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{12,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{12,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{8,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
)

_URL_IN_TEXT_RE = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)


def _is_sensitive_param_name(name: str) -> bool:
    normalized = name.strip().lower().replace("-", "_")
    segments = {seg for seg in normalized.split("_") if seg}
    compact = normalized.replace("_", "")
    return (
        normalized in _SENSITIVE_QUERY_KEYS
        or name.strip().lower() in _SENSITIVE_QUERY_KEYS
        or "apikey" in compact
        or "secret" in normalized
        or "password" in normalized
        or "passwd" in normalized
        or "token" in normalized
        or bool(segments & {"auth", "authorization", "key", "sig", "signature"})
    )


def redact_url_secrets(raw_url: str) -> str:
    """Redact credentials and sensitive query/fragment parameters inside an HTTP(S) URL."""
    if not raw_url:
        return raw_url
    try:
        split = urlsplit(raw_url)
    except ValueError:
        return "[REDACTED_URL]"

    if split.scheme.lower() not in {"http", "https"} or not split.netloc:
        return raw_url

    netloc = split.netloc
    if "@" in netloc:
        _, host_part = netloc.rsplit("@", 1)
        netloc = f"[REDACTED]@{host_part}"

    redacted_query = split.query
    if split.query:
        pairs = parse_qsl(split.query, keep_blank_values=True)
        new_pairs: list[tuple[str, str]] = []
        changed = False
        for k, v in pairs:
            if _is_sensitive_param_name(k):
                new_pairs.append((k, "[REDACTED]"))
                changed = True
            else:
                new_pairs.append((k, redact_sensitive_text(v) if "://" not in v else v))
        if changed:
            redacted_query = urlencode(new_pairs, doseq=True)

    # Always strip URL fragments before persistence so opaque values like #secret123 cannot leak
    return urlunsplit((split.scheme, netloc, split.path, redacted_query, ""))


def redact_sensitive_text(value: str) -> str:
    """Mask URL query secrets, bearer tokens, API keys, and PEM blocks inside free text."""
    if not value:
        return value
    masked = _URL_IN_TEXT_RE.sub(lambda m: redact_url_secrets(m.group(0)), value)
    for pattern in _SECRET_VALUE_PATTERNS:
        masked = pattern.sub("[REDACTED]", masked)
    return masked


def redact_sensitive_data(obj: Any, *, _depth: int = 0) -> Any:
    """Recursively redact secret header keys, URL query secrets, and tokens from logs/DB payloads."""
    if _depth > 10:
        return "[TRUNCATED]"
    if isinstance(obj, str):
        return redact_sensitive_text(obj)
    if isinstance(obj, list):
        return [redact_sensitive_data(item, _depth=_depth + 1) for item in obj]
    if isinstance(obj, tuple):
        return [redact_sensitive_data(item, _depth=_depth + 1) for item in obj]
    if isinstance(obj, dict):
        sanitized: dict[str, Any] = {}
        for k, v in obj.items():
            key_str = str(k)
            normalized_key = key_str.strip().lower()
            if normalized_key in _SENSITIVE_KEY_TOKENS or _is_sensitive_param_name(key_str):
                sanitized[key_str] = "[REDACTED]"
            else:
                sanitized[key_str] = redact_sensitive_data(v, _depth=_depth + 1)
        return sanitized
    return obj


class RetryPolicy(BaseModel):
    """Bounded retry & exponential backoff policy per registered tool."""

    model_config = ConfigDict(extra="forbid")

    retryable: bool = False
    max_attempts: int = Field(default=1, ge=1, le=5)
    base_delay_seconds: float = Field(default=0.25, ge=0.0, le=5.0)
    max_delay_seconds: float = Field(default=2.0, ge=0.0, le=10.0)
    backoff_multiplier: float = Field(default=2.0, ge=1.0, le=4.0)


class ExternalToolDefinition(BaseModel):
    """Public metadata & JSON schemas describing a registered external or built-in tool."""

    tool_id: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=150)
    description: str = Field(..., min_length=1)
    category: ToolCategoryLiteral
    permission_level: ToolPermissionLevel
    requires_approval: bool
    is_idempotent: bool = True
    timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)
    retry_policy: RetryPolicy = Field(default_factory=RetryPolicy)
    enabled: bool = True
    configured: bool = True
    configuration_note: str | None = None
    source: Literal["builtin", "execution_registry"] = "builtin"
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)


class ToolExecutionResultPayload(BaseModel):
    """Normalized structured output produced after executing a tool safely."""

    tool_id: str
    status: ToolExecutionStatusLiteral
    success: bool
    output: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    error_code: str | None = None
    attempts_made: int = Field(default=0, ge=0)
    duration_ms: float = Field(default=0.0, ge=0.0)
    is_live_data: bool = False
    redacted_arguments: dict[str, Any] = Field(default_factory=dict)


__all__ = [
    "ExternalToolApprovalRequiredError",
    "ExternalToolCancelledError",
    "ExternalToolConfigurationError",
    "ExternalToolDefinition",
    "ExternalToolDisabledError",
    "ExternalToolError",
    "ExternalToolNotFoundError",
    "ExternalToolPermissionError",
    "ExternalToolRateLimitError",
    "ExternalToolSecurityError",
    "ExternalToolTimeoutError",
    "ExternalToolTransientError",
    "ExternalToolValidationError",
    "RetryPolicy",
    "ToolCategoryLiteral",
    "ToolExecutionResultPayload",
    "ToolExecutionStatusLiteral",
    "ToolPermissionLevel",
    "redact_sensitive_data",
    "redact_sensitive_text",
]
