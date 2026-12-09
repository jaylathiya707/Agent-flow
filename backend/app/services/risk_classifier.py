"""Deterministic server-side risk classification for Phase 10 HITL governance.

Scoring scale (0-100, deterministic):
- CRITICAL (85-100): DESTRUCTIVE permissions, credentialed external mutations,
  dangerous workspace writes (traversal, dotfiles, code/config overwrites), or
  post-approval parameter substitution.
- HIGH (60-84): WRITE permissions, restricted execution sessions, workflow tool
  approval gates, or unknown/unclassified restricted actions (fail closed).
- MEDIUM (30-59): External network READ (http_api_get, web_search), multi-task
  planning, workflow plan approval gates, or execution retries.
- LOW (0-29): Safe internal computation and read-only workspace access.

Security invariant: Client-supplied or agent-supplied `risk_level` / `risk_score`
hints are never trusted and can never downgrade server-computed risk.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.models.enums import ApprovalEntityType, RiskLevel

RISK_THRESHOLDS: dict[RiskLevel, tuple[int, int]] = {
    RiskLevel.LOW: (0, 29),
    RiskLevel.MEDIUM: (30, 59),
    RiskLevel.HIGH: (60, 84),
    RiskLevel.CRITICAL: (85, 100),
}

TRUSTED_TOOL_CATALOG: dict[str, dict[str, Any]] = {
    "python_calculate": {
        "permission_level": "COMPUTE",
        "category": "data_processing",
        "requires_approval": False,
        "is_external_http": False,
    },
    "json_process": {
        "permission_level": "TRANSFORM",
        "category": "data_processing",
        "requires_approval": False,
        "is_external_http": False,
    },
    "csv_analyze": {
        "permission_level": "READ",
        "category": "data_processing",
        "requires_approval": False,
        "is_external_http": False,
    },
    "data_filter": {
        "permission_level": "READ",
        "category": "data_processing",
        "requires_approval": False,
        "is_external_http": False,
    },
    "workspace_read_file": {
        "permission_level": "READ",
        "category": "workspace_file",
        "requires_approval": False,
        "is_external_http": False,
    },
    "workspace_write_file": {
        "permission_level": "WRITE",
        "category": "workspace_file",
        "requires_approval": True,
        "is_external_http": False,
    },
    "web_search": {
        "permission_level": "READ",
        "category": "web_search",
        "requires_approval": False,
        "is_external_http": True,
    },
    "http_api_get": {
        "permission_level": "READ",
        "category": "http_api",
        "requires_approval": False,
        "is_external_http": True,
    },
    "http_api_post": {
        "permission_level": "WRITE",
        "category": "http_api",
        "requires_approval": True,
        "is_external_http": True,
    },
}

_SAFE_PERMISSIONS: frozenset[str] = frozenset({"READ", "COMPUTE", "TRANSFORM"})
_KNOWN_PERMISSIONS: frozenset[str] = frozenset({"READ", "COMPUTE", "TRANSFORM", "WRITE", "DESTRUCTIVE"})
_SENSITIVE_HEADER_OR_PARAM_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "x-api-key",
        "x_api_key",
        "api_key",
        "apikey",
        "token",
        "access_token",
        "refresh_token",
        "secret",
        "client_secret",
        "password",
        "passwd",
        "credential",
        "credentials",
        "cookie",
        "set-cookie",
        "private_key",
    }
)
_DANGEROUS_PATH_MARKERS: tuple[str, ...] = (
    "..",
    ".env",
    ".git",
    ".ssh",
    "id_rsa",
    "secret",
    "credential",
    "/etc/",
    "c:\\",
)
_DANGEROUS_WRITE_EXTENSIONS: tuple[str, ...] = (
    ".py",
    ".sh",
    ".ps1",
    ".bat",
    ".cmd",
    ".sql",
    ".ts",
    ".tsx",
    ".js",
    ".jsx",
    ".toml",
    ".ini",
)
_PROTECTED_PATH_PREFIXES: tuple[str, ...] = (
    "backend/",
    "ai_engine/",
    "frontend/",
    "alembic/",
    ".github/",
)


@dataclass(frozen=True)
class RiskAssessment:
    """Deterministic server-side risk classification output."""

    risk_level: RiskLevel
    risk_score: int
    risk_factors: list[str]

    def to_dict(self) -> dict[str, Any]:
        """Serialize assessment into a JSON-compatible dictionary."""
        return {
            "risk_level": self.risk_level.value,
            "risk_score": self.risk_score,
            "risk_factors": list(self.risk_factors),
        }


def _score_to_level(score: int) -> RiskLevel:
    if score >= 85:
        return RiskLevel.CRITICAL
    if score >= 60:
        return RiskLevel.HIGH
    if score >= 30:
        return RiskLevel.MEDIUM
    return RiskLevel.LOW


def _contains_sensitive_credentials(obj: Any, *, depth: int = 0) -> bool:
    """Detect whether headers, params, or arguments contain credential material."""
    if depth > 6 or obj is None:
        return False
    if isinstance(obj, Mapping):
        for raw_key, raw_val in obj.items():
            key = str(raw_key).strip().lower().replace("-", "_")
            alt_key = str(raw_key).strip().lower()
            if key in _SENSITIVE_HEADER_OR_PARAM_KEYS or alt_key in _SENSITIVE_HEADER_OR_PARAM_KEYS:
                if raw_val not in (None, "", []):
                    return True
            if _contains_sensitive_credentials(raw_val, depth=depth + 1):
                return True
        return False
    if isinstance(obj, Sequence) and not isinstance(obj, (str, bytes, bytearray)):
        return any(_contains_sensitive_credentials(item, depth=depth + 1) for item in obj)
    if isinstance(obj, str):
        lower = obj.lower()
        if "://" in lower and "@" in lower.split("://", 1)[1].split("/", 1)[0]:
            return True
        if "bearer " in lower or "api_key=" in lower or "access_token=" in lower:
            return True
    return False


def _is_dangerous_workspace_path(path_value: Any) -> bool:
    """Detect traversal, dotfile, secret, or source-code overwrite targets."""
    if not isinstance(path_value, str) or not path_value.strip():
        return False
    normalized = path_value.strip().replace("\\", "/")
    lower = normalized.lower()
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        return True
    if any(marker in lower for marker in _DANGEROUS_PATH_MARKERS):
        return True
    if any(lower.startswith(prefix) for prefix in _PROTECTED_PATH_PREFIXES):
        return True
    return any(lower.endswith(ext) for ext in _DANGEROUS_WRITE_EXTENSIONS)


def _extract_workspace_path(arguments: Mapping[str, Any] | None) -> str | None:
    if not isinstance(arguments, Mapping):
        return None
    for key in ("path", "relative_path", "file_path", "target_path"):
        val = arguments.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _add_factor(factors: list[str], message: str) -> None:
    if message not in factors:
        factors.append(message)


def _ignore_untrusted_hints(
    factors: list[str],
    *candidates: Mapping[str, Any] | None,
) -> None:
    for mapping in candidates:
        if not isinstance(mapping, Mapping):
            continue
        for key in ("risk_level", "client_risk_level", "agent_risk_level", "risk_score", "bypass_approval"):
            if key in mapping and mapping[key] is not None:
                _add_factor(
                    factors,
                    f"Ignored untrusted client/agent hint '{key}'; server classification is authoritative.",
                )


def _normalize_permission(raw_permission: str | None) -> tuple[str | None, bool]:
    if raw_permission is None:
        return None, True
    upper = str(raw_permission).strip().upper()
    if upper in _KNOWN_PERMISSIONS:
        return upper, True
    return upper or "UNKNOWN", False


def _evaluate_single_tool_contribution(
    *,
    tool_id: str | None,
    permission_level: str | None = None,
    requires_approval: bool | None = None,
    category: str | None = None,
    arguments: Mapping[str, Any] | None = None,
    has_credentials: bool = False,
    factors: list[str],
) -> int:
    """Compute bounded risk score for a single tool invocation using trusted metadata."""
    normalized_id = (tool_id or "").strip().lower()
    trusted_meta = TRUSTED_TOOL_CATALOG.get(normalized_id) if normalized_id else None

    if normalized_id and trusted_meta is None:
        # Unknown/unclassified tool fails closed cleanly.
        perm_norm, perm_valid = _normalize_permission(permission_level)
        creds = has_credentials or _contains_sensitive_credentials(arguments)
        if creds or perm_norm == "DESTRUCTIVE" or not perm_valid:
            _add_factor(
                factors,
                f"Unclassified restricted tool '{normalized_id}' with sensitive/unknown indicators failed closed to CRITICAL.",
            )
            return 90
        _add_factor(
            factors,
            f"Unknown/unclassified tool '{normalized_id}' failed closed to HIGH.",
        )
        return 75

    # Prefer server catalog permission over caller parameter whenever known,
    # while preserving escalation if caller supplied a stricter permission (e.g. DESTRUCTIVE).
    catalog_perm = str(trusted_meta["permission_level"]) if trusted_meta else "READ"
    effective_perm = catalog_perm
    if permission_level is not None:
        supplied_perm, perm_valid = _normalize_permission(permission_level)
        if not perm_valid:
            _add_factor(factors, f"Unrecognized permission level '{supplied_perm}' failed closed to HIGH.")
            return 78
        rank_order = {"COMPUTE": 1, "TRANSFORM": 2, "READ": 3, "WRITE": 4, "DESTRUCTIVE": 5}
        if supplied_perm and rank_order.get(supplied_perm, 5) > rank_order.get(catalog_perm, 3):
            effective_perm = supplied_perm

    effective_category = str(trusted_meta["category"]) if trusted_meta else (category or "").strip().lower()
    effective_requires_approval = bool(trusted_meta["requires_approval"]) if trusted_meta else bool(requires_approval)
    is_external_http = bool(trusted_meta["is_external_http"]) if trusted_meta else (
        effective_category in {"http_api", "web_search"}
    )
    creds_present = has_credentials or _contains_sensitive_credentials(arguments)

    if effective_perm == "DESTRUCTIVE":
        _add_factor(factors, f"Tool '{normalized_id or 'action'}' has DESTRUCTIVE permission level.")
        return 95

    if effective_perm == "WRITE":
        if is_external_http or normalized_id == "http_api_post":
            if creds_present:
                _add_factor(
                    factors,
                    f"Credentialed external HTTP mutation ('{normalized_id or 'http_write'}') classified as CRITICAL.",
                )
                return 90
            _add_factor(
                factors,
                f"External HTTP WRITE tool ('{normalized_id or 'http_write'}') classified as HIGH.",
            )
            return 72

        target_path = _extract_workspace_path(arguments)
        if _is_dangerous_workspace_path(target_path):
            _add_factor(
                factors,
                f"Dangerous workspace write target ('{target_path}') classified as CRITICAL.",
            )
            return 88

        _add_factor(
            factors,
            f"Workspace WRITE tool ('{normalized_id or 'write'}') classified as HIGH.",
        )
        return 68

    # READ / COMPUTE / TRANSFORM paths
    if is_external_http:
        base = 42
        _add_factor(
            factors,
            f"External network READ tool ('{normalized_id or effective_category}') classified as MEDIUM.",
        )
        if effective_requires_approval or requires_approval:
            base = max(base, 65)
            _add_factor(factors, "Restricted external HTTP call requires approval (HIGH).")
        elif creds_present:
            base = max(base, 52)
            _add_factor(factors, "External network READ includes credential headers/parameters (MEDIUM).")
        return base

    if normalized_id == "workspace_read_file":
        target_path = _extract_workspace_path(arguments)
        if _is_dangerous_workspace_path(target_path):
            _add_factor(
                factors,
                f"Sensitive or traversal read target ('{target_path}') escalated to HIGH.",
            )
            return 70
        _add_factor(factors, "Read-only workspace access ('workspace_read_file') classified as LOW.")
        return 15

    if effective_perm in _SAFE_PERMISSIONS:
        _add_factor(
            factors,
            f"Safe internal {effective_perm} tool ('{normalized_id or 'compute'}') classified as LOW.",
        )
        return 12

    _add_factor(factors, f"Unclassified permission '{effective_perm}' failed closed to HIGH.")
    return 75


def classify_action_risk(
    *,
    entity_type: ApprovalEntityType,
    tool_id: str | None = None,
    permission_level: str | None = None,
    requires_approval: bool | None = None,
    category: str | None = None,
    arguments: Mapping[str, Any] | None = None,
    task_specs: Sequence[Mapping[str, Any]] | None = None,
    granted_permissions: Iterable[str] | None = None,
    has_credentials: bool = False,
    retry_count: int = 0,
    task_count: int = 0,
    parameter_substituted: bool = False,
    untrusted_metadata: Mapping[str, Any] | None = None,
) -> RiskAssessment:
    """Classify an action or governance entity deterministically on the server.

    This function is pure and never reads client/agent risk overrides to lower severity.
    """
    factors: list[str] = []
    _ignore_untrusted_hints(factors, untrusted_metadata, arguments)

    score = 10

    if parameter_substituted:
        score = max(score, 96)
        _add_factor(
            factors,
            "Post-approval parameter or credential substitution detected (CRITICAL).",
        )

    # Evaluate explicit granted permissions from trusted server records.
    normalized_perms: list[str] = []
    for raw_perm in granted_permissions or ():
        perm_str, valid = _normalize_permission(raw_perm)
        if not valid:
            score = max(score, 75)
            _add_factor(factors, f"Unrecognized permission '{raw_perm}' failed closed to HIGH.")
        elif perm_str:
            normalized_perms.append(perm_str)

    if "DESTRUCTIVE" in normalized_perms:
        score = max(score, 95)
        _add_factor(factors, "DESTRUCTIVE permission present on action/session (CRITICAL).")
    elif "WRITE" in normalized_perms and entity_type != ApprovalEntityType.EXTERNAL_TOOL:
        score = max(score, 66)
        _add_factor(factors, "WRITE permission granted to execution/workflow scope (HIGH).")

    # Single tool assessment (e.g. EXTERNAL_TOOL or single tool probe).
    if tool_id is not None or permission_level is not None:
        tool_score = _evaluate_single_tool_contribution(
            tool_id=tool_id,
            permission_level=permission_level,
            requires_approval=requires_approval,
            category=category,
            arguments=arguments,
            has_credentials=has_credentials,
            factors=factors,
        )
        score = max(score, tool_score)

    # Evaluate resolved task specifications (e.g. EXECUTION_SESSION, WORKFLOW_TOOL, WORKFLOW_PLAN).
    specs = list(task_specs or ())
    any_restricted_spec = False
    for spec in specs:
        if not isinstance(spec, Mapping):
            continue
        _ignore_untrusted_hints(factors, spec)
        spec_tool = spec.get("tool_name") or spec.get("tool_id")
        spec_args = spec.get("tool_arguments") or spec.get("arguments")
        spec_perm = spec.get("permission_level") or spec.get("permission")
        spec_req_approval = bool(spec.get("requires_approval") or spec.get("requires_human_approval"))
        if spec_req_approval:
            any_restricted_spec = True

        if spec_tool is not None or spec_perm is not None:
            spec_score = _evaluate_single_tool_contribution(
                tool_id=str(spec_tool) if spec_tool is not None else None,
                permission_level=str(spec_perm) if spec_perm is not None else None,
                requires_approval=spec_req_approval,
                arguments=spec_args if isinstance(spec_args, Mapping) else None,
                has_credentials=has_credentials or _contains_sensitive_credentials(spec_args),
                factors=factors,
            )
            if spec_score >= 60:
                any_restricted_spec = True
            score = max(score, spec_score)
        elif spec_req_approval:
            score = max(score, 64)
            _add_factor(factors, "Task specification explicitly flagged requires_approval (HIGH).")

    # Entity-specific baseline floors.
    if entity_type == ApprovalEntityType.WORKFLOW_TOOL:
        score = max(score, 68)
        _add_factor(factors, "Workflow tool approval checkpoint requires HIGH minimum governance.")
    elif entity_type == ApprovalEntityType.EXECUTION_SESSION:
        if any_restricted_spec or bool(requires_approval):
            score = max(score, 68)
            _add_factor(factors, "Restricted execution session classified at HIGH minimum.")
        elif has_credentials:
            score = max(score, 65)
            _add_factor(factors, "Credential-bearing execution session classified as HIGH.")
    elif entity_type == ApprovalEntityType.WORKFLOW_PLAN:
        score = max(score, 45)
        _add_factor(factors, "Multi-agent workflow plan approval gate classified at MEDIUM baseline.")
        if task_count > 1:
            score = max(score, min(55, 42 + min(task_count, 10)))
    elif entity_type == ApprovalEntityType.PLANNING_SESSION:
        effective_tasks = max(task_count, len(specs))
        if effective_tasks > 1 or any_restricted_spec:
            score = max(score, min(55, 35 + min(effective_tasks, 15)))
            _add_factor(
                factors,
                f"Multi-task planning approval ({effective_tasks} tasks) classified as MEDIUM.",
            )
        else:
            score = max(score, 18)
            _add_factor(factors, "Single-task read-only planning baseline classified as LOW.")

    # Execution retry modifier.
    if retry_count > 0:
        retry_floor = min(55, 35 + min(retry_count, 4) * 5)
        score = max(score, retry_floor)
        if score >= 60:
            score = min(100, score + min(retry_count, 3) * 3)
        _add_factor(factors, f"Retry attempt #{retry_count} adds reliability risk escalation.")

    bounded_score = max(0, min(100, int(score)))
    level = _score_to_level(bounded_score)
    if not factors:
        _add_factor(factors, f"Baseline {level.value} classification applied.")

    return RiskAssessment(
        risk_level=level,
        risk_score=bounded_score,
        risk_factors=factors,
    )


__all__ = [
    "RISK_THRESHOLDS",
    "RiskAssessment",
    "TRUSTED_TOOL_CATALOG",
    "classify_action_risk",
]
