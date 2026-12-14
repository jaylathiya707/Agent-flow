"""Request correlation context and structured, secret-safe logging for AgentFlow Phase 11."""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar, Token
from datetime import datetime, timezone
import json
import logging
import re
import traceback
from typing import Any
import uuid

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.models.reliability import sanitize_reliability_metadata, sanitize_reliability_text

CORRELATION_HEADER = "X-Request-ID"
_VALID_CORRELATION_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
_correlation_id_ctx: ContextVar[str | None] = ContextVar("agentflow_correlation_id", default=None)

_SECRET_FILTER_MARKER = "_agentflow_secret_filter_installed"
_STANDARD_LOG_RECORD_KEYS: frozenset[str] = frozenset(
    {
        "args",
        "asctime",
        "correlation_id",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "thread",
        "threadName",
        "taskName",
    }
)


def is_valid_correlation_id(value: str | None) -> bool:
    """Return True if an incoming correlation ID matches strict safe format & length limits."""
    if not isinstance(value, str):
        return False
    return bool(_VALID_CORRELATION_ID_RE.fullmatch(value.strip()))


def normalize_correlation_id(raw_value: str | None = None) -> str:
    """Validate incoming X-Request-ID or safely generate a fresh 32-char hex correlation ID."""
    if is_valid_correlation_id(raw_value):
        assert raw_value is not None
        return raw_value.strip()
    return uuid.uuid4().hex


def get_correlation_id() -> str | None:
    """Return the active ContextVar correlation ID for the current execution context."""
    return _correlation_id_ctx.get()


def set_correlation_id(correlation_id: str | None) -> Token[str | None]:
    """Bind a validated correlation ID (or None) into the current ContextVar scope."""
    normalized = normalize_correlation_id(correlation_id) if correlation_id is not None else None
    return _correlation_id_ctx.set(normalized)


def reset_correlation_id(token: Token[str | None]) -> None:
    """Restore the previous ContextVar correlation ID token cleanly."""
    _correlation_id_ctx.reset(token)


@contextmanager
def correlation_scope(correlation_id: str | None = None) -> Iterator[str]:
    """Context manager ensuring correlation ID is set and cleaned up even on errors."""
    cid = normalize_correlation_id(correlation_id)
    token = _correlation_id_ctx.set(cid)
    try:
        yield cid
    finally:
        _correlation_id_ctx.reset(token)


def _sanitize_arg_value(val: Any) -> Any:
    if isinstance(val, Mapping):
        return sanitize_reliability_metadata(val)
    if isinstance(val, str):
        return sanitize_reliability_text(val)
    if isinstance(val, (list, tuple)):
        return sanitize_reliability_metadata(val)
    return val


class SecretRedactingFilter(logging.Filter):
    """Logging filter that injects correlation_id and scrubs secrets from messages, extras & tracebacks."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.correlation_id = get_correlation_id() or "-"

        # Scrub any extra structured fields attached directly on the LogRecord first.
        for key in list(record.__dict__.keys()):
            if key in _STANDARD_LOG_RECORD_KEYS or key.startswith("_"):
                continue
            val = record.__dict__[key]
            key_lower = key.strip().lower()
            if any(
                tok in key_lower
                for tok in (
                    "secret",
                    "password",
                    "token",
                    "api_key",
                    "apikey",
                    "authorization",
                    "cookie",
                    "credential",
                    "encrypted",
                )
            ):
                record.__dict__[key] = "[REDACTED]"
            else:
                record.__dict__[key] = _sanitize_arg_value(val)

        if record.args:
            if isinstance(record.args, Mapping):
                record.args = sanitize_reliability_metadata(record.args)
            elif isinstance(record.args, tuple):
                record.args = tuple(_sanitize_arg_value(arg) for arg in record.args)
            elif isinstance(record.args, list):
                record.args = [_sanitize_arg_value(arg) for arg in record.args]
            else:
                record.args = _sanitize_arg_value(record.args)

            # Interpolate BEFORE redacting the message string so `%s`/`%(k)s` placeholders
            # (e.g. `password=%s`, `Bearer %s`) are never corrupted prior to formatting.
            try:
                formatted = record.getMessage()
                record.msg = sanitize_reliability_text(formatted)
                record.args = None
            except Exception:
                if isinstance(record.msg, Mapping):
                    record.msg = sanitize_reliability_metadata(record.msg)
                elif isinstance(record.msg, str):
                    record.msg = sanitize_reliability_text(record.msg)
        else:
            if isinstance(record.msg, Mapping):
                record.msg = sanitize_reliability_metadata(record.msg)
            elif isinstance(record.msg, str):
                record.msg = sanitize_reliability_text(record.msg)

        # Sanitize traceback text cleanly while preserving exception class & stack frames.
        if record.exc_info and record.exc_info[0] is not None:
            raw_tb = record.exc_text or "".join(traceback.format_exception(*record.exc_info)).rstrip("\n")
            record.exc_text = sanitize_reliability_text(raw_tb)
        elif record.exc_text:
            record.exc_text = sanitize_reliability_text(record.exc_text)

        return True


class StructuredJsonFormatter(logging.Formatter):
    """Compact single-line JSON log formatter preserving correlation_id and redaction."""

    def __init__(self) -> None:
        super().__init__()
        self._redactor = SecretRedactingFilter()

    def format(self, record: logging.LogRecord) -> str:
        self._redactor.filter(record)
        raw_message = record.getMessage()
        safe_message = sanitize_reliability_text(raw_message)

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "correlation_id": getattr(record, "correlation_id", None) or "-",
            "message": safe_message,
        }

        extra_fields: dict[str, Any] = {}
        for key, val in record.__dict__.items():
            if key not in _STANDARD_LOG_RECORD_KEYS and not key.startswith("_"):
                extra_fields[key] = _sanitize_arg_value(val)
        if extra_fields:
            payload["extra"] = extra_fields

        if record.exc_info and record.exc_info[0] is not None:
            exc_type = record.exc_info[0].__name__
            exc_msg = sanitize_reliability_text(str(record.exc_info[1] or ""))
            payload["exception"] = {"type": exc_type, "message": exc_msg}

        return json.dumps(payload, separators=(",", ":"), default=str)


_GLOBAL_SECRET_FILTER = SecretRedactingFilter()
_ORIGINAL_LOGGER_ADD_HANDLER = logging.Logger.addHandler
_ADD_HANDLER_PATCHED = False


def _attach_filter_to_handler(
    handler: logging.Handler,
    filter_obj: logging.Filter = _GLOBAL_SECRET_FILTER,
) -> None:
    if not getattr(handler, _SECRET_FILTER_MARKER, False):
        handler.addFilter(filter_obj)
        setattr(handler, _SECRET_FILTER_MARKER, True)


def _secret_safe_add_handler(self: logging.Logger, hdlr: logging.Handler) -> None:
    """Ensure dynamically attached handlers inherit SecretRedactingFilter without duplication."""
    _ORIGINAL_LOGGER_ADD_HANDLER(self, hdlr)
    _attach_filter_to_handler(hdlr, _GLOBAL_SECRET_FILTER)


def install_secret_redacting_filter(
    *target_loggers: logging.Logger,
) -> SecretRedactingFilter:
    """Attach SecretRedactingFilter idempotently to existing and dynamically added handlers."""
    global _ADD_HANDLER_PATCHED

    loggers: list[logging.Logger] = (
        list(target_loggers)
        if target_loggers
        else [
            logging.getLogger(),
            logging.getLogger("app"),
            *[
                lg
                for lg in logging.Logger.manager.loggerDict.values()
                if isinstance(lg, logging.Logger)
            ],
        ]
    )

    for lg in loggers:
        if not getattr(lg, _SECRET_FILTER_MARKER, False):
            lg.addFilter(_GLOBAL_SECRET_FILTER)
            setattr(lg, _SECRET_FILTER_MARKER, True)
        for handler in lg.handlers:
            _attach_filter_to_handler(handler, _GLOBAL_SECRET_FILTER)

    if not _ADD_HANDLER_PATCHED:
        logging.Logger.addHandler = _secret_safe_add_handler  # type: ignore[method-assign]
        _ADD_HANDLER_PATCHED = True

    return _GLOBAL_SECRET_FILTER


class CorrelationIdASGIMiddleware:
    """Outer ASGI wrapper attaching validated X-Request-ID even on unhandled 500 errors."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        incoming: str | None = None
        for name, val in scope.get("headers") or ():
            if name.lower() == b"x-request-id":
                incoming = val.decode("latin-1")
                break

        correlation_id = normalize_correlation_id(incoming)
        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["correlation_id"] = correlation_id

        token = set_correlation_id(correlation_id)

        async def send_with_correlation(message: Message) -> None:
            if message.get("type") == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers[CORRELATION_HEADER] = correlation_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_correlation)
        finally:
            reset_correlation_id(token)


__all__ = [
    "CORRELATION_HEADER",
    "CorrelationIdASGIMiddleware",
    "SecretRedactingFilter",
    "StructuredJsonFormatter",
    "correlation_scope",
    "get_correlation_id",
    "install_secret_redacting_filter",
    "is_valid_correlation_id",
    "normalize_correlation_id",
    "reset_correlation_id",
    "set_correlation_id",
]
