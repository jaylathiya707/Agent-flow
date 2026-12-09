"""Phase 10 approval policy resolution and mandatory safety-floor evaluation.

Security & governance invariants:
- Only LOW-risk actions may be eligible for automatic approval by default.
- HIGH and CRITICAL actions always require explicit human approval.
- WRITE and DESTRUCTIVE tools always require human approval regardless of policy.
- Restricted external HTTP calls never bypass required human approval.
- Missing, disabled, or invalid policies fail closed (require human approval).
- Every evaluation produces an immutable JSON snapshot carrying `policy_version`.
"""

from collections.abc import Iterable
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, NoReturn
import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.enums import ApprovalEntityType, RiskLevel
from app.models.governance import ApprovalPolicy
from app.services.exceptions import (
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)
from app.services.risk_classifier import RiskAssessment, TRUSTED_TOOL_CATALOG

logger = logging.getLogger(__name__)

DEFAULT_TTL_SECONDS = 3600
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 604800  # 7 days

RISK_RANK: dict[RiskLevel, int] = {
    RiskLevel.LOW: 1,
    RiskLevel.MEDIUM: 2,
    RiskLevel.HIGH: 3,
    RiskLevel.CRITICAL: 4,
}

MANDATORY_HUMAN_PERMISSIONS: frozenset[str] = frozenset({"WRITE", "DESTRUCTIVE"})
RESTRICTED_EXTERNAL_HTTP_TOOLS: frozenset[str] = frozenset({"http_api_post"})
MAX_CONFIGURABLE_AUTO_APPROVE_RISK: RiskLevel = RiskLevel.MEDIUM


class PolicySafetyViolationError(ValueError):
    """Raised when a policy configuration attempts to weaken mandatory safety floors."""


@dataclass(frozen=True)
class PolicyEvaluationResult:
    """Immutable result of evaluating an action against resolved governance policy."""

    policy_id: uuid.UUID | None
    policy_version: int
    requires_human_approval: bool
    auto_approve_eligible: bool
    fail_closed: bool
    fail_closed_reason: str | None
    effective_ttl_seconds: int
    expires_at: datetime
    safety_floors_triggered: tuple[str, ...]
    policy_snapshot: dict[str, Any]

    def copy_snapshot(self) -> dict[str, Any]:
        """Return a deep copy of the immutable policy snapshot for DB persistence."""
        return deepcopy(self.policy_snapshot)


def _normalize_scope(scope_type: str, scope_key: str) -> tuple[str, str]:
    norm_type = (scope_type or "GLOBAL").strip().upper()
    norm_key = (scope_key or "DEFAULT").strip()
    if not norm_type or len(norm_type) > 32:
        raise PolicySafetyViolationError("scope_type must be between 1 and 32 characters.")
    if not norm_key or len(norm_key) > 120:
        raise PolicySafetyViolationError("scope_key must be between 1 and 120 characters.")
    return norm_type, norm_key


def _coerce_risk_level(value: RiskLevel | str) -> RiskLevel:
    if isinstance(value, RiskLevel):
        return value
    try:
        return RiskLevel(str(value).strip().upper())
    except ValueError as exc:
        raise PolicySafetyViolationError(f"Unsupported RiskLevel value '{value}'.") from exc


def _is_missing_schema_error(exc: SQLAlchemyError) -> bool:
    """Detect missing database tables or columns without exposing DB internals."""
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    if sqlstate in {"42P01", "42703"}:
        return True
    type_name = type(orig).__name__ if orig is not None else type(exc).__name__
    if type_name in {"UndefinedTable", "UndefinedColumn"}:
        return True
    msg = str(orig or exc).lower()
    return "no such table" in msg or "no such column" in msg


def raise_governance_database_error(operation: str, exc: SQLAlchemyError) -> NoReturn:
    """Translate SQLAlchemy failures into safe, secret-free ServiceDatabaseError."""
    if _is_missing_schema_error(exc):
        logger.error("Governance schema unavailable during %s (%s)", operation, type(exc).__name__)
        raise ServiceDatabaseError(
            "Governance database schema is not initialized. Apply pending Alembic migration 0011_phase10_hitl_governance and retry."
        ) from exc
    logger.warning("Database error during %s: %s", operation, type(exc).__name__)
    raise ServiceDatabaseError(f"Unable to {operation}.") from exc


def validate_policy_configuration(
    *,
    scope_type: str,
    scope_key: str,
    auto_approve_max_risk: RiskLevel | str,
    default_ttl_seconds: int,
) -> tuple[str, str, RiskLevel, int]:
    """Validate policy inputs against mandatory Phase 10 safety floors."""
    norm_type, norm_key = _normalize_scope(scope_type, scope_key)
    max_risk = _coerce_risk_level(auto_approve_max_risk)

    if RISK_RANK[max_risk] > RISK_RANK[MAX_CONFIGURABLE_AUTO_APPROVE_RISK]:
        raise PolicySafetyViolationError(
            "Mandatory safety floor violation: HIGH and CRITICAL actions must always "
            "require human approval and cannot set auto_approve_max_risk above MEDIUM."
        )

    if norm_type == "TOOL":
        tool_key = norm_key.lower()
        catalog_entry = TRUSTED_TOOL_CATALOG.get(tool_key)
        is_restricted_tool = (
            tool_key in RESTRICTED_EXTERNAL_HTTP_TOOLS
            or (
                catalog_entry is not None
                and (
                    str(catalog_entry["permission_level"]).upper() in MANDATORY_HUMAN_PERMISSIONS
                    or bool(catalog_entry["requires_approval"])
                )
            )
        )
        if is_restricted_tool and max_risk != RiskLevel.LOW:
            raise PolicySafetyViolationError(
                f"Mandatory safety floor violation: restricted tool '{tool_key}' cannot "
                "have an elevated auto_approve_max_risk."
            )

    if not isinstance(default_ttl_seconds, int) or isinstance(default_ttl_seconds, bool):
        raise PolicySafetyViolationError("default_ttl_seconds must be an integer.")
    if default_ttl_seconds < MIN_TTL_SECONDS or default_ttl_seconds > MAX_TTL_SECONDS:
        raise PolicySafetyViolationError(
            f"default_ttl_seconds must be between {MIN_TTL_SECONDS} and {MAX_TTL_SECONDS}."
        )

    return norm_type, norm_key, max_risk, default_ttl_seconds


def upsert_approval_policy(
    db: Session,
    *,
    owner_id: uuid.UUID | None,
    scope_type: str = "GLOBAL",
    scope_key: str = "DEFAULT",
    auto_approve_max_risk: RiskLevel | str = RiskLevel.LOW,
    require_comment_on_reject: bool = True,
    require_comment_on_critical_approve: bool = True,
    default_ttl_seconds: int = DEFAULT_TTL_SECONDS,
    enabled: bool = True,
) -> ApprovalPolicy:
    """Create or update a validated approval policy, bumping policy_version on edits."""
    norm_type, norm_key, max_risk, ttl_seconds = validate_policy_configuration(
        scope_type=scope_type,
        scope_key=scope_key,
        auto_approve_max_risk=auto_approve_max_risk,
        default_ttl_seconds=default_ttl_seconds,
    )

    owner_filter = (
        ApprovalPolicy.owner_id.is_(None)
        if owner_id is None
        else ApprovalPolicy.owner_id == owner_id
    )
    existing = db.scalar(
        select(ApprovalPolicy).where(
            owner_filter,
            ApprovalPolicy.scope_type == norm_type,
            ApprovalPolicy.scope_key == norm_key,
        )
    )
    if existing is not None:
        existing.auto_approve_max_risk = max_risk
        existing.require_comment_on_reject = bool(require_comment_on_reject)
        existing.require_comment_on_critical_approve = bool(require_comment_on_critical_approve)
        existing.default_ttl_seconds = ttl_seconds
        existing.enabled = bool(enabled)
        existing.policy_version = int(existing.policy_version) + 1
        db.flush()
        return existing

    policy = ApprovalPolicy(
        owner_id=owner_id,
        scope_type=norm_type,
        scope_key=norm_key,
        auto_approve_max_risk=max_risk,
        require_comment_on_reject=bool(require_comment_on_reject),
        require_comment_on_critical_approve=bool(require_comment_on_critical_approve),
        default_ttl_seconds=ttl_seconds,
        enabled=bool(enabled),
        policy_version=1,
    )
    db.add(policy)
    db.flush()
    return policy


def ensure_system_default_policy(db: Session) -> ApprovalPolicy:
    """Ensure a strict fail-safe system default GLOBAL/DEFAULT policy exists."""
    existing = db.scalar(
        select(ApprovalPolicy).where(
            ApprovalPolicy.owner_id.is_(None),
            ApprovalPolicy.scope_type == "GLOBAL",
            ApprovalPolicy.scope_key == "DEFAULT",
        )
    )
    if existing is not None:
        return existing
    return upsert_approval_policy(
        db,
        owner_id=None,
        scope_type="GLOBAL",
        scope_key="DEFAULT",
        auto_approve_max_risk=RiskLevel.LOW,
        require_comment_on_reject=True,
        require_comment_on_critical_approve=True,
        default_ttl_seconds=DEFAULT_TTL_SECONDS,
        enabled=True,
    )


def resolve_applicable_policy(
    db: Session | None,
    *,
    owner_id: uuid.UUID | None,
    scope_type: str = "GLOBAL",
    scope_key: str = "DEFAULT",
) -> ApprovalPolicy | None:
    """Resolve most specific policy in strict precedence order.

    Precedence:
    1. User + exact (scope_type, scope_key)
    2. User + GLOBAL/DEFAULT
    3. System default (owner_id IS NULL) + exact (scope_type, scope_key)
    4. System default (owner_id IS NULL) + GLOBAL/DEFAULT
    """
    if db is None:
        return None

    norm_type, norm_key = _normalize_scope(scope_type, scope_key)
    candidates: list[tuple[bool, str, str]] = []
    if owner_id is not None:
        if not (norm_type == "GLOBAL" and norm_key == "DEFAULT"):
            candidates.append((False, norm_type, norm_key))
        candidates.append((False, "GLOBAL", "DEFAULT"))
    if not (norm_type == "GLOBAL" and norm_key == "DEFAULT"):
        candidates.append((True, norm_type, norm_key))
    candidates.append((True, "GLOBAL", "DEFAULT"))

    for is_system, c_type, c_key in candidates:
        owner_clause = (
            ApprovalPolicy.owner_id.is_(None)
            if is_system
            else ApprovalPolicy.owner_id == owner_id
        )
        policy = db.scalar(
            select(ApprovalPolicy).where(
                owner_clause,
                ApprovalPolicy.scope_type == c_type,
                ApprovalPolicy.scope_key == c_key,
            )
        )
        if policy is not None:
            return policy
    return None


def _detect_safety_floors(
    *,
    risk_assessment: RiskAssessment,
    tool_id: str | None,
    permission_level: str | None,
    granted_permissions: Iterable[str] | None,
    is_restricted_external_http: bool,
    requires_approval_hint: bool,
) -> list[str]:
    floors: list[str] = []
    if risk_assessment.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}:
        floors.append("MANDATORY_HUMAN_APPROVAL_HIGH_CRITICAL")

    norm_tool = (tool_id or "").strip().lower()
    catalog_entry = TRUSTED_TOOL_CATALOG.get(norm_tool) if norm_tool else None

    effective_perms: set[str] = set()
    if permission_level:
        effective_perms.add(str(permission_level).strip().upper())
    if catalog_entry is not None:
        effective_perms.add(str(catalog_entry["permission_level"]).strip().upper())
    for perm in granted_permissions or ():
        if perm:
            effective_perms.add(str(perm).strip().upper())

    if effective_perms & MANDATORY_HUMAN_PERMISSIONS:
        floors.append("MANDATORY_HUMAN_APPROVAL_WRITE_DESTRUCTIVE")

    external_http_restricted = (
        is_restricted_external_http
        or norm_tool in RESTRICTED_EXTERNAL_HTTP_TOOLS
        or (
            catalog_entry is not None
            and bool(catalog_entry["is_external_http"])
            and (
                bool(catalog_entry["requires_approval"])
                or requires_approval_hint
                or risk_assessment.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}
            )
        )
    )
    if external_http_restricted:
        floors.append("MANDATORY_HUMAN_APPROVAL_RESTRICTED_HTTP")

    return floors


def evaluate_approval_policy(
    db: Session | None,
    *,
    owner_id: uuid.UUID | None,
    risk_assessment: RiskAssessment,
    entity_type: ApprovalEntityType,
    tool_id: str | None = None,
    permission_level: str | None = None,
    granted_permissions: Iterable[str] | None = None,
    is_restricted_external_http: bool = False,
    requires_approval_hint: bool = False,
    scope_type: str = "GLOBAL",
    scope_key: str = "DEFAULT",
    now: datetime | None = None,
) -> PolicyEvaluationResult:
    """Evaluate applicable policy with mandatory safety floors & immutable snapshot."""
    evaluated_at = now or datetime.now(timezone.utc)
    policy = resolve_applicable_policy(
        db,
        owner_id=owner_id,
        scope_type=scope_type,
        scope_key=scope_key,
    )

    fail_closed = False
    fail_closed_reason: str | None = None
    policy_id: uuid.UUID | None = None
    policy_version = 0
    resolved_scope_type = (scope_type or "GLOBAL").strip().upper()
    resolved_scope_key = (scope_key or "DEFAULT").strip()
    effective_max_risk = RiskLevel.LOW
    require_comment_on_reject = True
    require_comment_on_critical_approve = True
    ttl_seconds = DEFAULT_TTL_SECONDS

    if policy is None:
        fail_closed = True
        fail_closed_reason = "No active approval policy found; failing closed."
    else:
        policy_id = policy.id
        policy_version = int(policy.policy_version)
        resolved_scope_type = policy.scope_type
        resolved_scope_key = policy.scope_key
        require_comment_on_reject = bool(policy.require_comment_on_reject)
        require_comment_on_critical_approve = bool(policy.require_comment_on_critical_approve)

        if not policy.enabled:
            fail_closed = True
            fail_closed_reason = "Resolved approval policy is disabled; failing closed."
        else:
            try:
                coerced_max = _coerce_risk_level(policy.auto_approve_max_risk)
            except PolicySafetyViolationError:
                fail_closed = True
                fail_closed_reason = "Resolved policy has invalid auto_approve_max_risk; failing closed."
                coerced_max = RiskLevel.LOW

            if RISK_RANK[coerced_max] > RISK_RANK[MAX_CONFIGURABLE_AUTO_APPROVE_RISK]:
                fail_closed = True
                fail_closed_reason = (
                    "Resolved policy auto_approve_max_risk violates HIGH/CRITICAL safety floor; failing closed."
                )
                effective_max_risk = RiskLevel.LOW
            elif (
                not isinstance(policy.default_ttl_seconds, int)
                or policy.default_ttl_seconds < MIN_TTL_SECONDS
                or policy.default_ttl_seconds > MAX_TTL_SECONDS
            ):
                fail_closed = True
                fail_closed_reason = "Resolved policy default_ttl_seconds is out of bounds; failing closed."
            else:
                effective_max_risk = coerced_max
                ttl_seconds = int(policy.default_ttl_seconds)

    floors = _detect_safety_floors(
        risk_assessment=risk_assessment,
        tool_id=tool_id,
        permission_level=permission_level,
        granted_permissions=granted_permissions,
        is_restricted_external_http=is_restricted_external_http,
        requires_approval_hint=requires_approval_hint,
    )

    if fail_closed or floors:
        requires_human_approval = True
    else:
        requires_human_approval = (
            RISK_RANK[risk_assessment.risk_level] > RISK_RANK[effective_max_risk]
        )

    auto_approve_eligible = not requires_human_approval
    expires_at = evaluated_at + timedelta(seconds=ttl_seconds)

    snapshot: dict[str, Any] = {
        "policy_id": str(policy_id) if policy_id is not None else None,
        "policy_version": policy_version,
        "scope_type": resolved_scope_type,
        "scope_key": resolved_scope_key,
        "entity_type": entity_type.value,
        "auto_approve_max_risk": effective_max_risk.value,
        "require_comment_on_reject": require_comment_on_reject,
        "require_comment_on_critical_approve": require_comment_on_critical_approve,
        "default_ttl_seconds": ttl_seconds,
        "requires_human_approval": requires_human_approval,
        "auto_approve_eligible": auto_approve_eligible,
        "fail_closed": fail_closed,
        "fail_closed_reason": fail_closed_reason,
        "safety_floors_triggered": floors,
        "classified_risk_level": risk_assessment.risk_level.value,
        "classified_risk_score": risk_assessment.risk_score,
        "evaluated_at": evaluated_at.isoformat(),
    }

    return PolicyEvaluationResult(
        policy_id=policy_id,
        policy_version=policy_version,
        requires_human_approval=requires_human_approval,
        auto_approve_eligible=auto_approve_eligible,
        fail_closed=fail_closed,
        fail_closed_reason=fail_closed_reason,
        effective_ttl_seconds=ttl_seconds,
        expires_at=expires_at,
        safety_floors_triggered=tuple(floors),
        policy_snapshot=snapshot,
    )


def list_policies_for_user(
    db: Session,
    *,
    owner_id: uuid.UUID,
    include_system: bool = True,
    scope_type: str | None = None,
    enabled: bool | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ApprovalPolicy], int]:
    """List owner-scoped policies (and optionally read-only system default policies)."""
    bounded_limit = max(1, min(int(limit), 200))
    bounded_offset = max(0, int(offset))

    filters = []
    if include_system:
        filters.append(or_(ApprovalPolicy.owner_id == owner_id, ApprovalPolicy.owner_id.is_(None)))
    else:
        filters.append(ApprovalPolicy.owner_id == owner_id)
    if scope_type and scope_type.strip():
        filters.append(ApprovalPolicy.scope_type == scope_type.strip().upper())
    if enabled is not None:
        filters.append(ApprovalPolicy.enabled.is_(bool(enabled)))

    try:
        total = db.scalar(select(func.count()).select_from(ApprovalPolicy).where(*filters)) or 0
        rows = list(
            db.scalars(
                select(ApprovalPolicy)
                .where(*filters)
                .order_by(
                    ApprovalPolicy.owner_id.is_(None).asc(),
                    ApprovalPolicy.scope_type.asc(),
                    ApprovalPolicy.scope_key.asc(),
                    ApprovalPolicy.id.asc(),
                )
                .limit(bounded_limit)
                .offset(bounded_offset)
            ).all()
        )
        return rows, int(total)
    except SQLAlchemyError as exc:
        raise_governance_database_error("list approval policies", exc)


def get_policy_for_user(
    db: Session,
    *,
    policy_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> ApprovalPolicy:
    """Retrieve a user-owned policy or read-only system default policy."""
    try:
        policy = db.get(ApprovalPolicy, policy_id)
    except SQLAlchemyError as exc:
        raise_governance_database_error("retrieve approval policy", exc)
    if policy is None:
        raise ResourceNotFoundError(f"Approval policy '{policy_id}' was not found.")
    if policy.owner_id is not None and policy.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this approval policy.")
    return policy


def create_user_policy(
    db: Session,
    *,
    owner_id: uuid.UUID,
    scope_type: str = "GLOBAL",
    scope_key: str = "DEFAULT",
    auto_approve_max_risk: RiskLevel | str = RiskLevel.LOW,
    require_comment_on_reject: bool = True,
    require_comment_on_critical_approve: bool = True,
    default_ttl_seconds: int = DEFAULT_TTL_SECONDS,
    enabled: bool = True,
) -> ApprovalPolicy:
    """Create a new owner-scoped policy after mandatory safety floor validation."""
    norm_type, norm_key, max_risk, ttl_seconds = validate_policy_configuration(
        scope_type=scope_type,
        scope_key=scope_key,
        auto_approve_max_risk=auto_approve_max_risk,
        default_ttl_seconds=default_ttl_seconds,
    )
    try:
        existing = db.scalar(
            select(ApprovalPolicy).where(
                ApprovalPolicy.owner_id == owner_id,
                ApprovalPolicy.scope_type == norm_type,
                ApprovalPolicy.scope_key == norm_key,
            )
        )
    except SQLAlchemyError as exc:
        raise_governance_database_error("check existing approval policy", exc)
    if existing is not None:
        raise ConflictError(
            f"Approval policy for scope '{norm_type}/{norm_key}' already exists."
        )

    try:
        policy = upsert_approval_policy(
            db,
            owner_id=owner_id,
            scope_type=norm_type,
            scope_key=norm_key,
            auto_approve_max_risk=max_risk,
            require_comment_on_reject=require_comment_on_reject,
            require_comment_on_critical_approve=require_comment_on_critical_approve,
            default_ttl_seconds=ttl_seconds,
            enabled=enabled,
        )
        db.commit()
        db.refresh(policy)
        return policy
    except SQLAlchemyError as exc:
        db.rollback()
        raise_governance_database_error("create approval policy", exc)


def update_user_policy(
    db: Session,
    *,
    policy_id: uuid.UUID,
    owner_id: uuid.UUID,
    auto_approve_max_risk: RiskLevel | str | None = None,
    require_comment_on_reject: bool | None = None,
    require_comment_on_critical_approve: bool | None = None,
    default_ttl_seconds: int | None = None,
    enabled: bool | None = None,
) -> ApprovalPolicy:
    """Update one user-owned policy; strictly forbids modifying system policies or other users' policies."""
    try:
        policy = db.get(ApprovalPolicy, policy_id)
    except SQLAlchemyError as exc:
        raise_governance_database_error("load approval policy for update", exc)
    if policy is None:
        raise ResourceNotFoundError(f"Approval policy '{policy_id}' was not found.")
    if policy.owner_id is None:
        raise ForbiddenError(
            "System-level approval policies are read-only and cannot be modified."
        )
    if policy.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to modify this approval policy.")

    new_risk = auto_approve_max_risk if auto_approve_max_risk is not None else policy.auto_approve_max_risk
    new_ttl = default_ttl_seconds if default_ttl_seconds is not None else policy.default_ttl_seconds
    _, _, validated_risk, validated_ttl = validate_policy_configuration(
        scope_type=policy.scope_type,
        scope_key=policy.scope_key,
        auto_approve_max_risk=new_risk,
        default_ttl_seconds=new_ttl,
    )

    try:
        policy.auto_approve_max_risk = validated_risk
        if require_comment_on_reject is not None:
            policy.require_comment_on_reject = bool(require_comment_on_reject)
        if require_comment_on_critical_approve is not None:
            policy.require_comment_on_critical_approve = bool(require_comment_on_critical_approve)
        policy.default_ttl_seconds = validated_ttl
        if enabled is not None:
            policy.enabled = bool(enabled)
        policy.policy_version = int(policy.policy_version) + 1
        db.commit()
        db.refresh(policy)
        return policy
    except SQLAlchemyError as exc:
        db.rollback()
        raise_governance_database_error("update approval policy", exc)


__all__ = [
    "DEFAULT_TTL_SECONDS",
    "MAX_CONFIGURABLE_AUTO_APPROVE_RISK",
    "MAX_TTL_SECONDS",
    "MIN_TTL_SECONDS",
    "PolicyEvaluationResult",
    "PolicySafetyViolationError",
    "RISK_RANK",
    "create_user_policy",
    "ensure_system_default_policy",
    "evaluate_approval_policy",
    "get_policy_for_user",
    "list_policies_for_user",
    "raise_governance_database_error",
    "resolve_applicable_policy",
    "update_user_policy",
    "upsert_approval_policy",
    "validate_policy_configuration",
]
