"""Centralized Phase 10 Human-in-the-Loop ApprovalService.

Manages the full governance lifecycle independent of FastAPI routes:
- Server-classified ApprovalRequest creation & policy snapshot binding
- Owner-authorized retrieval & paginated filtered listing
- Concurrency-safe PENDING -> APPROVED / REJECTED / EXPIRED / CANCELLED transitions
- Mandatory safety-floor & SHA-256 action_spec_hash integrity validation
- Append-only ApprovalAuditLog persistence (no update or delete operations)
- Owner-scoped, secret-scrubbed GovernanceNotification creation & read tracking
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import hmac
import logging
from pathlib import Path
import re
import sys
from typing import Any
import uuid

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.orchestration.secret_crypto import canonical_hmac_sha256, canonical_sha256  # noqa: E402
from ai_engine.tools.schemas import redact_sensitive_data, redact_sensitive_text  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalAuditEventType,
    ApprovalEntityType,
    ApprovalStatus,
    GovernanceNotificationType,
    RiskLevel,
)
from app.models.governance import (  # noqa: E402
    ApprovalAuditLog,
    ApprovalRequest,
    GovernanceNotification,
    sanitize_governance_text,
)
from app.services.approval_policy_service import (  # noqa: E402
    PolicySafetyViolationError,
    RISK_RANK,
    evaluate_approval_policy,
    raise_governance_database_error,
)
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
    WorkflowIntegrityError,
)
from app.services.risk_classifier import RiskAssessment, classify_action_risk  # noqa: E402

logger = logging.getLogger(__name__)

MAX_COMMENT_LENGTH = 2000
MAX_NOTIFICATION_TITLE_LENGTH = 200
MAX_NOTIFICATION_MESSAGE_LENGTH = 2000
_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_HASH_BOUND_ENTITY_TYPES: frozenset[ApprovalEntityType] = frozenset(
    {
        ApprovalEntityType.EXECUTION_SESSION,
        ApprovalEntityType.WORKFLOW_PLAN,
        ApprovalEntityType.WORKFLOW_TOOL,
    }
)
_BLOCKED_AUDIT_METADATA_KEYS: frozenset[str] = frozenset(
    {
        "encrypted_arguments",
        "encrypted_task_specs",
        "encrypted_task_overrides",
        "plaintext_specs",
        "raw_arguments",
        "raw_headers",
    }
)


@dataclass(frozen=True)
class ApprovalRequestListPage:
    """Paginated ApprovalRequest listing result."""

    items: list[ApprovalRequest]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class ApprovalAuditLogListPage:
    """Paginated ApprovalAuditLog listing result."""

    items: list[ApprovalAuditLog]
    total: int
    limit: int
    offset: int


@dataclass(frozen=True)
class GovernanceNotificationListPage:
    """Paginated GovernanceNotification listing result."""

    items: list[GovernanceNotification]
    total: int
    unread_count: int
    limit: int
    offset: int


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_valid_sha256_hex(value: str | None) -> bool:
    return bool(value and isinstance(value, str) and _SHA256_HEX_RE.fullmatch(value))


def _sanitize_comment(comment: str | None) -> str | None:
    if comment is None:
        return None
    cleaned = _CONTROL_CHARS_RE.sub("", str(comment)).strip()
    if not cleaned:
        return None
    scrubbed = sanitize_governance_text(redact_sensitive_text(cleaned))
    if len(scrubbed) > MAX_COMMENT_LENGTH:
        scrubbed = scrubbed[:MAX_COMMENT_LENGTH].rstrip()
    return scrubbed or None


def _sanitize_notification_text(title: str, message: str) -> tuple[str, str]:
    clean_title = _CONTROL_CHARS_RE.sub("", str(title or "")).strip()
    clean_message = _CONTROL_CHARS_RE.sub("", str(message or "")).strip()
    scrubbed_title = sanitize_governance_text(redact_sensitive_text(clean_title))
    scrubbed_message = sanitize_governance_text(redact_sensitive_text(clean_message))
    if not scrubbed_title:
        scrubbed_title = "Approval governance update"
    if not scrubbed_message:
        scrubbed_message = "An approval governance event requires your attention."
    return (
        scrubbed_title[:MAX_NOTIFICATION_TITLE_LENGTH],
        scrubbed_message[:MAX_NOTIFICATION_MESSAGE_LENGTH],
    )


def _sanitize_audit_details(details: Mapping[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    filtered: dict[str, Any] = {
        str(k): v
        for k, v in details.items()
        if str(k).strip().lower() not in _BLOCKED_AUDIT_METADATA_KEYS
    }
    redacted = redact_sensitive_data(filtered)
    if not isinstance(redacted, dict):
        return {}
    # Apply second-pass text scrubbing on flat string values for non-URL tokens/passwords.
    for key, val in list(redacted.items()):
        if isinstance(val, str):
            redacted[key] = sanitize_governance_text(val)
    return redacted


def _sanitize_payload_snapshot(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    return _sanitize_audit_details(payload)


def _uses_row_lock(db: Session) -> bool:
    try:
        bind = db.get_bind()
        return bind.dialect.name in {"postgresql", "mysql", "oracle"}
    except Exception:
        return False


def _load_request_for_decision(
    db: Session,
    *,
    request_id: uuid.UUID,
) -> ApprovalRequest | None:
    stmt = select(ApprovalRequest).where(ApprovalRequest.id == request_id)
    if _uses_row_lock(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def _validate_stored_integrity(
    req: ApprovalRequest,
    *,
    expected_action_spec_hash: str | None = None,
    require_hash_match: bool = False,
) -> tuple[bool, str | None]:
    """Verify stored risk classification, policy snapshot, safety floors, and hash binding."""
    try:
        stored_risk = RiskLevel(req.risk_level)
    except ValueError:
        return False, "Approval request has an invalid stored risk level."

    if not isinstance(req.risk_score, int) or req.risk_score < 0 or req.risk_score > 100:
        return False, "Approval request has an invalid stored risk score."
    if not isinstance(req.risk_factors_json, list):
        return False, "Approval request risk factors payload is corrupted."

    snapshot = req.policy_snapshot_json
    if not isinstance(snapshot, dict) or not snapshot:
        return False, "Approval request is missing an immutable policy snapshot."
    if "policy_version" not in snapshot or not isinstance(snapshot.get("policy_version"), int):
        return False, "Approval request policy snapshot is missing policy_version."
    if snapshot.get("classified_risk_level") != stored_risk.value:
        return False, "Approval request policy snapshot risk level mismatches stored risk."

    # Mandatory safety-floor invariant check against snapshot tampering.
    floors = snapshot.get("safety_floors_triggered") or []
    if (
        stored_risk in {RiskLevel.HIGH, RiskLevel.CRITICAL} or bool(floors)
    ) and (
        snapshot.get("requires_human_approval") is not True
        or snapshot.get("auto_approve_eligible") is True
    ):
        return False, "Mandatory safety floor violation in stored policy snapshot."

    if req.action_spec_hash is not None and not _is_valid_sha256_hex(req.action_spec_hash):
        return False, "Stored approval specification hash is malformed."

    if (req.entity_type in _HASH_BOUND_ENTITY_TYPES or require_hash_match) and not req.action_spec_hash:
        return False, "Hash-bound approval request is missing a valid action_spec_hash."

    if expected_action_spec_hash is not None:
        if not _is_valid_sha256_hex(expected_action_spec_hash) or not req.action_spec_hash:
            return False, "Approval specification hash validation failed."
        if not hmac.compare_digest(req.action_spec_hash, expected_action_spec_hash):
            return False, "Approval specification hash mismatch detected."

    return True, None


class ApprovalService:
    """Centralized governance service managing ApprovalRequest, Audit, and Notifications."""

    @classmethod
    def compute_canonical_action_hash(cls, payload: Mapping[str, Any]) -> str:
        """Compute canonical SHA-256 hash reusing Phase 9 secret_crypto primitive."""
        return canonical_sha256(dict(payload))

    @classmethod
    def compute_keyed_fingerprint(
        cls,
        payload: Mapping[str, Any],
        *,
        key_material: str | None,
        purpose: str,
    ) -> str:
        """Compute domain-separated keyed HMAC-SHA256 fingerprint for credential-bearing material."""
        return canonical_hmac_sha256(
            dict(payload),
            key_material=key_material,
            purpose=purpose,
        )

    @classmethod
    def record_audit_event(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        entity_type: ApprovalEntityType,
        entity_id: uuid.UUID,
        event_type: ApprovalAuditEventType,
        risk_level: RiskLevel,
        approval_request_id: uuid.UUID | None = None,
        action_spec_hash: str | None = None,
        requested_by_agent: str = "user",
        decided_by_user_id: uuid.UUID | None = None,
        decision_comment: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> ApprovalAuditLog:
        """Append an immutable, secret-scrubbed ApprovalAuditLog entry to the session."""
        entry = ApprovalAuditLog(
            owner_id=owner_id,
            approval_request_id=approval_request_id,
            entity_type=entity_type,
            entity_id=entity_id,
            event_type=event_type,
            risk_level=risk_level,
            action_spec_hash=action_spec_hash,
            requested_by_agent=(requested_by_agent or "user").strip()[:64] or "user",
            decided_by_user_id=decided_by_user_id,
            decision_comment=_sanitize_comment(decision_comment),
            details_json=_sanitize_audit_details(details),
            created_at=_now_utc(),
        )
        db.add(entry)
        db.flush()
        return entry

    @classmethod
    def create_notification(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        notification_type: GovernanceNotificationType,
        severity: str,
        title: str,
        message: str,
        approval_request_id: uuid.UUID | None = None,
        deduplicate: bool = True,
    ) -> GovernanceNotification:
        """Persist a secret-scrubbed GovernanceNotification with optional deduplication."""
        if deduplicate and approval_request_id is not None:
            existing = db.scalar(
                select(GovernanceNotification).where(
                    GovernanceNotification.owner_id == owner_id,
                    GovernanceNotification.approval_request_id == approval_request_id,
                    GovernanceNotification.notification_type == notification_type,
                )
            )
            if existing is not None:
                return existing

        clean_title, clean_message = _sanitize_notification_text(title, message)
        norm_severity = (severity or "INFO").strip().upper()[:24] or "INFO"

        notif = GovernanceNotification(
            owner_id=owner_id,
            approval_request_id=approval_request_id,
            notification_type=notification_type,
            severity=norm_severity,
            title=clean_title,
            message=clean_message,
            is_read=False,
            read_at=None,
            created_at=_now_utc(),
        )
        db.add(notif)
        db.flush()
        return notif

    @classmethod
    def create_approval_request(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        entity_type: ApprovalEntityType,
        entity_id: uuid.UUID,
        workflow_run_id: uuid.UUID | None = None,
        requested_by_agent: str = "user",
        action_spec_hash: str | None = None,
        redacted_payload: Mapping[str, Any] | None = None,
        tool_id: str | None = None,
        permission_level: str | None = None,
        requires_approval_hint: bool = False,
        category: str | None = None,
        arguments: Mapping[str, Any] | None = None,
        task_specs: Sequence[Mapping[str, Any]] | None = None,
        granted_permissions: Iterable[str] | None = None,
        has_credentials: bool = False,
        retry_count: int = 0,
        task_count: int = 0,
        parameter_substituted: bool = False,
        is_restricted_external_http: bool = False,
        untrusted_metadata: Mapping[str, Any] | None = None,
        scope_type: str = "GLOBAL",
        scope_key: str = "DEFAULT",
        now: datetime | None = None,
        commit: bool = True,
    ) -> ApprovalRequest:
        """Create a PENDING ApprovalRequest with server risk score, policy snapshot, audit, and alert."""
        if entity_type in _HASH_BOUND_ENTITY_TYPES and not _is_valid_sha256_hex(action_spec_hash):
            raise WorkflowIntegrityError(
                f"A valid SHA-256 action_spec_hash is required for '{entity_type.value}'."
            )
        if action_spec_hash is not None and not _is_valid_sha256_hex(action_spec_hash):
            raise WorkflowIntegrityError("Provided action_spec_hash is not a valid SHA-256 hex digest.")

        current_time = _as_utc(now) or _now_utc()
        risk: RiskAssessment = classify_action_risk(
            entity_type=entity_type,
            tool_id=tool_id,
            permission_level=permission_level,
            requires_approval=requires_approval_hint,
            category=category,
            arguments=arguments,
            task_specs=task_specs,
            granted_permissions=granted_permissions,
            has_credentials=has_credentials,
            retry_count=retry_count,
            task_count=task_count,
            parameter_substituted=parameter_substituted,
            untrusted_metadata=untrusted_metadata,
        )
        evaluation = evaluate_approval_policy(
            db,
            owner_id=owner_id,
            risk_assessment=risk,
            entity_type=entity_type,
            tool_id=tool_id,
            permission_level=permission_level,
            granted_permissions=granted_permissions,
            is_restricted_external_http=is_restricted_external_http,
            requires_approval_hint=requires_approval_hint,
            scope_type=scope_type,
            scope_key=scope_key,
            now=current_time,
        )

        # Ensure safety invariant: snapshot must match RiskLevel & enforce human approval on HIGH/CRITICAL.
        if (
            risk.risk_level in {RiskLevel.HIGH, RiskLevel.CRITICAL}
            and not evaluation.requires_human_approval
        ):
            raise PolicySafetyViolationError(
                "Mandatory safety floor violated: HIGH/CRITICAL actions must require human approval."
            )

        clean_agent = _CONTROL_CHARS_RE.sub("", str(requested_by_agent or "user")).strip()[:64] or "user"
        req = ApprovalRequest(
            owner_id=owner_id,
            entity_type=entity_type,
            entity_id=entity_id,
            workflow_run_id=workflow_run_id,
            status=ApprovalStatus.PENDING,
            risk_level=risk.risk_level,
            risk_score=risk.risk_score,
            risk_factors_json=list(risk.risk_factors),
            policy_id=evaluation.policy_id,
            policy_snapshot_json=evaluation.copy_snapshot(),
            requested_by_agent=clean_agent,
            action_spec_hash=action_spec_hash,
            redacted_payload_json=_sanitize_payload_snapshot(redacted_payload),
            expires_at=evaluation.expires_at,
        )

        try:
            db.add(req)
            db.flush()

            cls.record_audit_event(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                entity_type=entity_type,
                entity_id=entity_id,
                event_type=ApprovalAuditEventType.CREATED,
                risk_level=risk.risk_level,
                action_spec_hash=action_spec_hash,
                requested_by_agent=clean_agent,
                details={
                    "risk_score": risk.risk_score,
                    "risk_factors": risk.risk_factors,
                    "expires_at": evaluation.expires_at.isoformat(),
                },
            )
            cls.record_audit_event(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                entity_type=entity_type,
                entity_id=entity_id,
                event_type=ApprovalAuditEventType.POLICY_EVALUATED,
                risk_level=risk.risk_level,
                action_spec_hash=action_spec_hash,
                requested_by_agent=clean_agent,
                details={
                    "policy_id": str(evaluation.policy_id) if evaluation.policy_id else None,
                    "policy_version": evaluation.policy_version,
                    "requires_human_approval": evaluation.requires_human_approval,
                    "fail_closed": evaluation.fail_closed,
                    "safety_floors_triggered": list(evaluation.safety_floors_triggered),
                },
            )
            cls.create_notification(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                notification_type=GovernanceNotificationType.APPROVAL_REQUIRED,
                severity=risk.risk_level.value,
                title=f"{risk.risk_level.value} approval required for {entity_type.value}",
                message=(
                    f"Agent '{clean_agent}' requested {risk.risk_level.value}-risk action "
                    f"({entity_type.value} {entity_id})."
                ),
            )
            if commit:
                db.commit()
                db.refresh(req)
            else:
                db.flush()
            return req
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Failed to create approval request: %s", type(exc).__name__)
            raise ServiceDatabaseError("Unable to persist approval request.") from exc
        except Exception:
            if commit:
                db.rollback()
            raise

    @classmethod
    def get_approval_request(
        cls,
        db: Session,
        *,
        request_id: uuid.UUID,
        owner_id: uuid.UUID,
    ) -> ApprovalRequest:
        """Retrieve an ApprovalRequest after verifying owner authorization."""
        try:
            req = db.get(ApprovalRequest, request_id)
        except SQLAlchemyError as exc:
            raise_governance_database_error("retrieve approval request", exc)
        if req is None:
            raise ResourceNotFoundError(f"Approval request '{request_id}' was not found.")
        if req.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to access this approval request.")
        return req

    @classmethod
    def list_approval_requests(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        status: ApprovalStatus | None = None,
        risk_level: RiskLevel | None = None,
        entity_type: ApprovalEntityType | None = None,
        workflow_run_id: uuid.UUID | None = None,
        requested_by_agent: str | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ApprovalRequestListPage:
        """Return paginated, owner-scoped approval requests matching optional filters."""
        bounded_limit = max(1, min(int(limit), 200))
        bounded_offset = max(0, int(offset))

        filters = [ApprovalRequest.owner_id == owner_id]
        if status is not None:
            filters.append(ApprovalRequest.status == status)
        if risk_level is not None:
            filters.append(ApprovalRequest.risk_level == risk_level)
        if entity_type is not None:
            filters.append(ApprovalRequest.entity_type == entity_type)
        if workflow_run_id is not None:
            filters.append(ApprovalRequest.workflow_run_id == workflow_run_id)
        if requested_by_agent:
            filters.append(ApprovalRequest.requested_by_agent == requested_by_agent.strip())
        if created_after is not None:
            filters.append(ApprovalRequest.created_at >= (_as_utc(created_after) or created_after))
        if created_before is not None:
            filters.append(ApprovalRequest.created_at <= (_as_utc(created_before) or created_before))

        try:
            total = db.scalar(select(func.count()).select_from(ApprovalRequest).where(*filters)) or 0
            rows = list(
                db.scalars(
                    select(ApprovalRequest)
                    .where(*filters)
                    .order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
                    .limit(bounded_limit)
                    .offset(bounded_offset)
                ).all()
            )
        except SQLAlchemyError as exc:
            raise_governance_database_error("list approval requests", exc)
        return ApprovalRequestListPage(
            items=rows,
            total=int(total),
            limit=bounded_limit,
            offset=bounded_offset,
        )

    @classmethod
    def _expire_single_locked_request(
        cls,
        db: Session,
        *,
        req: ApprovalRequest,
        now: datetime,
        reason: str,
    ) -> bool:
        """Atomically transition one overdue PENDING request to EXPIRED with audit & alert."""
        res = db.execute(
            update(ApprovalRequest)
            .where(
                ApprovalRequest.id == req.id,
                ApprovalRequest.owner_id == req.owner_id,
                ApprovalRequest.status == ApprovalStatus.PENDING,
            )
            .values(
                status=ApprovalStatus.EXPIRED,
                decided_at=now,
                decision_comment=_sanitize_comment(reason),
                updated_at=now,
            )
        )
        if res.rowcount != 1:
            return False

        cls.record_audit_event(
            db,
            owner_id=req.owner_id,
            approval_request_id=req.id,
            entity_type=req.entity_type,
            entity_id=req.entity_id,
            event_type=ApprovalAuditEventType.EXPIRED,
            risk_level=req.risk_level,
            action_spec_hash=req.action_spec_hash,
            requested_by_agent=req.requested_by_agent,
            decision_comment=reason,
            details={"expired_at": now.isoformat(), "original_expires_at": str(req.expires_at)},
        )
        cls.create_notification(
            db,
            owner_id=req.owner_id,
            approval_request_id=req.id,
            notification_type=GovernanceNotificationType.APPROVAL_EXPIRED,
            severity="WARNING",
            title=f"Approval request expired ({req.entity_type.value})",
            message=f"Pending {req.risk_level.value}-risk approval for {req.entity_type.value} {req.entity_id} expired.",
        )
        return True

    @classmethod
    def expire_overdue_requests(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID | None = None,
        now: datetime | None = None,
        commit: bool = True,
    ) -> list[ApprovalRequest]:
        """Expire all overdue PENDING requests using server UTC time."""
        current_time = _as_utc(now) or _now_utc()
        filters = [
            ApprovalRequest.status == ApprovalStatus.PENDING,
            ApprovalRequest.expires_at.is_not(None),
            ApprovalRequest.expires_at <= current_time,
        ]
        if owner_id is not None:
            filters.append(ApprovalRequest.owner_id == owner_id)

        stmt = select(ApprovalRequest).where(*filters)
        if _uses_row_lock(db):
            stmt = stmt.with_for_update()

        candidates = list(db.scalars(stmt).all())
        if not candidates:
            return []

        expired_rows: list[ApprovalRequest] = []
        try:
            for req in candidates:
                transitioned = cls._expire_single_locked_request(
                    db,
                    req=req,
                    now=current_time,
                    reason="Approval request expired past TTL deadline.",
                )
                if transitioned:
                    expired_rows.append(req)
            if commit:
                db.commit()
                for req in expired_rows:
                    db.refresh(req)
            else:
                db.flush()
            return expired_rows
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Failed expiring overdue approval requests: %s", type(exc).__name__)
            raise ServiceDatabaseError("Unable to expire overdue approval requests.") from exc
        except Exception:
            if commit:
                db.rollback()
            raise

    @classmethod
    def _record_denial_and_raise(
        cls,
        db: Session,
        *,
        req: ApprovalRequest,
        actor_id: uuid.UUID,
        event_type: ApprovalAuditEventType,
        error_to_raise: Exception,
        reason: str,
        details: Mapping[str, Any] | None = None,
        commit: bool = True,
    ) -> None:
        """Persist a denial audit record without approving the request, then raise."""
        if not commit:
            raise error_to_raise
        try:
            cls.record_audit_event(
                db,
                owner_id=req.owner_id,
                approval_request_id=req.id,
                entity_type=req.entity_type,
                entity_id=req.entity_id,
                event_type=event_type,
                risk_level=req.risk_level,
                action_spec_hash=req.action_spec_hash,
                requested_by_agent=req.requested_by_agent,
                decided_by_user_id=actor_id,
                decision_comment=reason,
                details={"denied": True, **(dict(details) if details else {})},
            )
            db.commit()
        except Exception:
            db.rollback()
        raise error_to_raise

    @classmethod
    def approve_request(
        cls,
        db: Session,
        *,
        request_id: uuid.UUID,
        owner_id: uuid.UUID,
        comment: str | None = None,
        expected_action_spec_hash: str | None = None,
        mark_consumed: bool = False,
        now: datetime | None = None,
        commit: bool = True,
    ) -> ApprovalRequest:
        """Approve a PENDING request atomically after integrity, TTL, and safety checks."""
        current_time = _as_utc(now) or _now_utc()
        req = _load_request_for_decision(db, request_id=request_id)
        if req is None:
            raise ResourceNotFoundError(f"Approval request '{request_id}' was not found.")
        if req.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to approve this request.")

        if req.status != ApprovalStatus.PENDING:
            raise ConflictError(
                f"Approval request '{request_id}' cannot be approved in status '{req.status.value}'."
            )

        expires_at = _as_utc(req.expires_at)
        if expires_at is not None and current_time >= expires_at:
            if commit:
                try:
                    cls._expire_single_locked_request(
                        db,
                        req=req,
                        now=current_time,
                        reason="Approval attempted after request expiration.",
                    )
                    db.commit()
                except Exception:
                    db.rollback()
            raise ConflictError(
                f"Approval request '{request_id}' has expired and can no longer be approved."
            )

        valid_integrity, integrity_reason = _validate_stored_integrity(
            req,
            expected_action_spec_hash=expected_action_spec_hash,
            require_hash_match=expected_action_spec_hash is not None,
        )
        if not valid_integrity:
            cls._record_denial_and_raise(
                db,
                req=req,
                actor_id=owner_id,
                event_type=ApprovalAuditEventType.HASH_MISMATCH_BLOCKED,
                error_to_raise=WorkflowIntegrityError(
                    integrity_reason or "Approval request failed integrity validation."
                ),
                reason=integrity_reason or "Approval integrity validation failed.",
                details={"action": "decision_denied"},
                commit=commit,
            )

        scrubbed_comment = _sanitize_comment(comment)
        snapshot = req.policy_snapshot_json if isinstance(req.policy_snapshot_json, dict) else {}
        if req.risk_level == RiskLevel.CRITICAL and snapshot.get("require_comment_on_critical_approve", True):
            if not scrubbed_comment:
                raise ConflictError(
                    "An approval comment is required for CRITICAL-risk requests."
                )

        consumed_at = current_time if mark_consumed else None
        try:
            res = db.execute(
                update(ApprovalRequest)
                .where(
                    ApprovalRequest.id == req.id,
                    ApprovalRequest.owner_id == owner_id,
                    ApprovalRequest.status == ApprovalStatus.PENDING,
                )
                .values(
                    status=ApprovalStatus.APPROVED,
                    decided_by_user_id=owner_id,
                    decision_comment=scrubbed_comment,
                    decided_at=current_time,
                    consumed_at=consumed_at,
                    updated_at=current_time,
                )
            )
            if res.rowcount != 1:
                if commit:
                    db.rollback()
                raise ConflictError(
                    f"Approval request '{request_id}' was already decided concurrently."
                )

            cls.record_audit_event(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                entity_type=req.entity_type,
                entity_id=req.entity_id,
                event_type=ApprovalAuditEventType.APPROVED,
                risk_level=req.risk_level,
                action_spec_hash=req.action_spec_hash,
                requested_by_agent=req.requested_by_agent,
                decided_by_user_id=owner_id,
                decision_comment=scrubbed_comment,
                details={
                    "decided_at": current_time.isoformat(),
                    "policy_version": snapshot.get("policy_version"),
                },
            )
            if mark_consumed:
                cls.record_audit_event(
                    db,
                    owner_id=owner_id,
                    approval_request_id=req.id,
                    entity_type=req.entity_type,
                    entity_id=req.entity_id,
                    event_type=ApprovalAuditEventType.CONSUMED,
                    risk_level=req.risk_level,
                    action_spec_hash=req.action_spec_hash,
                    requested_by_agent=req.requested_by_agent,
                    decided_by_user_id=owner_id,
                    details={"consumed_at": current_time.isoformat()},
                )
            cls.create_notification(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                notification_type=GovernanceNotificationType.APPROVAL_DECIDED,
                severity="INFO",
                title=f"Approval granted ({req.entity_type.value})",
                message=(
                    f"Approved {req.risk_level.value}-risk request for {req.entity_type.value} "
                    f"{req.entity_id}."
                ),
            )
            if commit:
                db.commit()
                db.expire(req)
                db.refresh(req)
            else:
                db.flush()
                db.expire(req)
            return req
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Database error approving request %s: %s", request_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to persist approval decision.") from exc
        except Exception:
            if commit:
                db.rollback()
            raise

    @classmethod
    def reject_request(
        cls,
        db: Session,
        *,
        request_id: uuid.UUID,
        owner_id: uuid.UUID,
        comment: str | None = None,
        now: datetime | None = None,
        commit: bool = True,
    ) -> ApprovalRequest:
        """Reject a PENDING request atomically with audit log and notification."""
        current_time = _as_utc(now) or _now_utc()
        req = _load_request_for_decision(db, request_id=request_id)
        if req is None:
            raise ResourceNotFoundError(f"Approval request '{request_id}' was not found.")
        if req.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to reject this request.")

        if req.status != ApprovalStatus.PENDING:
            raise ConflictError(
                f"Approval request '{request_id}' cannot be rejected in status '{req.status.value}'."
            )

        expires_at = _as_utc(req.expires_at)
        if expires_at is not None and current_time >= expires_at:
            if commit:
                try:
                    cls._expire_single_locked_request(
                        db,
                        req=req,
                        now=current_time,
                        reason="Rejection attempted after request expiration.",
                    )
                    db.commit()
                except Exception:
                    db.rollback()
            raise ConflictError(
                f"Approval request '{request_id}' has already expired."
            )

        scrubbed_comment = _sanitize_comment(comment)
        snapshot = req.policy_snapshot_json if isinstance(req.policy_snapshot_json, dict) else {}
        if snapshot.get("require_comment_on_reject", True) and not scrubbed_comment:
            raise ConflictError(
                "A rejection comment/reason is required by the active approval policy."
            )

        try:
            res = db.execute(
                update(ApprovalRequest)
                .where(
                    ApprovalRequest.id == req.id,
                    ApprovalRequest.owner_id == owner_id,
                    ApprovalRequest.status == ApprovalStatus.PENDING,
                )
                .values(
                    status=ApprovalStatus.REJECTED,
                    decided_by_user_id=owner_id,
                    decision_comment=scrubbed_comment,
                    decided_at=current_time,
                    updated_at=current_time,
                )
            )
            if res.rowcount != 1:
                if commit:
                    db.rollback()
                raise ConflictError(
                    f"Approval request '{request_id}' was already decided concurrently."
                )

            cls.record_audit_event(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                entity_type=req.entity_type,
                entity_id=req.entity_id,
                event_type=ApprovalAuditEventType.REJECTED,
                risk_level=req.risk_level,
                action_spec_hash=req.action_spec_hash,
                requested_by_agent=req.requested_by_agent,
                decided_by_user_id=owner_id,
                decision_comment=scrubbed_comment,
                details={"decided_at": current_time.isoformat()},
            )
            cls.create_notification(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                notification_type=GovernanceNotificationType.APPROVAL_DECIDED,
                severity="WARNING",
                title=f"Approval rejected ({req.entity_type.value})",
                message=(
                    f"Rejected {req.risk_level.value}-risk request for {req.entity_type.value} "
                    f"{req.entity_id}."
                ),
            )
            if commit:
                db.commit()
                db.expire(req)
                db.refresh(req)
            else:
                db.flush()
                db.expire(req)
            return req
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Database error rejecting request %s: %s", request_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to persist rejection decision.") from exc
        except Exception:
            if commit:
                db.rollback()
            raise

    @classmethod
    def cancel_request(
        cls,
        db: Session,
        *,
        request_id: uuid.UUID,
        owner_id: uuid.UUID,
        reason: str | None = None,
        now: datetime | None = None,
        commit: bool = True,
    ) -> ApprovalRequest:
        """Cancel an eligible PENDING approval request cleanly."""
        current_time = _as_utc(now) or _now_utc()
        req = _load_request_for_decision(db, request_id=request_id)
        if req is None:
            raise ResourceNotFoundError(f"Approval request '{request_id}' was not found.")
        if req.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to cancel this approval request.")

        if req.status != ApprovalStatus.PENDING:
            raise ConflictError(
                f"Approval request '{request_id}' cannot be cancelled in status '{req.status.value}'."
            )

        scrubbed_reason = _sanitize_comment(reason) or "Cancelled by authenticated owner."
        try:
            res = db.execute(
                update(ApprovalRequest)
                .where(
                    ApprovalRequest.id == req.id,
                    ApprovalRequest.owner_id == owner_id,
                    ApprovalRequest.status == ApprovalStatus.PENDING,
                )
                .values(
                    status=ApprovalStatus.CANCELLED,
                    decided_by_user_id=owner_id,
                    decision_comment=scrubbed_reason,
                    decided_at=current_time,
                    updated_at=current_time,
                )
            )
            if res.rowcount != 1:
                if commit:
                    db.rollback()
                raise ConflictError(
                    f"Approval request '{request_id}' was already modified concurrently."
                )

            cls.record_audit_event(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                entity_type=req.entity_type,
                entity_id=req.entity_id,
                event_type=ApprovalAuditEventType.CANCELLED,
                risk_level=req.risk_level,
                action_spec_hash=req.action_spec_hash,
                requested_by_agent=req.requested_by_agent,
                decided_by_user_id=owner_id,
                decision_comment=scrubbed_reason,
                details={"cancelled_at": current_time.isoformat()},
            )
            cls.create_notification(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                notification_type=GovernanceNotificationType.APPROVAL_DECIDED,
                severity="INFO",
                title=f"Approval cancelled ({req.entity_type.value})",
                message=(
                    f"Cancelled pending {req.risk_level.value}-risk request for "
                    f"{req.entity_type.value} {req.entity_id}."
                ),
            )
            if commit:
                db.commit()
                db.expire(req)
                db.refresh(req)
            else:
                db.flush()
                db.expire(req)
            return req
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Database error cancelling request %s: %s", request_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to cancel approval request.") from exc
        except Exception:
            if commit:
                db.rollback()
            raise

    @classmethod
    def find_latest_request_for_entity(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        entity_type: ApprovalEntityType,
        entity_id: uuid.UUID,
        statuses: Sequence[ApprovalStatus] | None = None,
    ) -> ApprovalRequest | None:
        """Return most recent ApprovalRequest linked to a domain entity owned by `owner_id`."""
        filters = [
            ApprovalRequest.owner_id == owner_id,
            ApprovalRequest.entity_type == entity_type,
            ApprovalRequest.entity_id == entity_id,
        ]
        if statuses:
            filters.append(ApprovalRequest.status.in_(tuple(statuses)))
        return db.scalar(
            select(ApprovalRequest)
            .where(*filters)
            .order_by(ApprovalRequest.created_at.desc(), ApprovalRequest.id.desc())
            .limit(1)
        )

    @classmethod
    def ensure_pending_request_for_entity(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        entity_type: ApprovalEntityType,
        entity_id: uuid.UUID,
        workflow_run_id: uuid.UUID | None = None,
        requested_by_agent: str = "user",
        action_spec_hash: str | None = None,
        redacted_payload: Mapping[str, Any] | None = None,
        tool_id: str | None = None,
        permission_level: str | None = None,
        requires_approval_hint: bool = False,
        category: str | None = None,
        arguments: Mapping[str, Any] | None = None,
        task_specs: Sequence[Mapping[str, Any]] | None = None,
        granted_permissions: Iterable[str] | None = None,
        has_credentials: bool = False,
        retry_count: int = 0,
        task_count: int = 0,
        parameter_substituted: bool = False,
        is_restricted_external_http: bool = False,
        untrusted_metadata: Mapping[str, Any] | None = None,
        scope_type: str = "GLOBAL",
        scope_key: str = "DEFAULT",
        now: datetime | None = None,
        commit: bool = True,
    ) -> ApprovalRequest:
        """Reuse an unexpired matching PENDING request or create a fresh one cleanly."""
        current_time = _as_utc(now) or _now_utc()
        existing = cls.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=entity_type,
            entity_id=entity_id,
            statuses=(ApprovalStatus.PENDING,),
        )
        if existing is not None:
            expires_at = _as_utc(existing.expires_at)
            if expires_at is not None and current_time >= expires_at:
                cls._expire_single_locked_request(
                    db,
                    req=existing,
                    now=current_time,
                    reason="Stale approval request expired before re-staging.",
                )
            elif existing.action_spec_hash == action_spec_hash:
                if commit:
                    db.commit()
                    db.refresh(existing)
                else:
                    db.flush()
                return existing
            else:
                cls.cancel_request(
                    db,
                    request_id=existing.id,
                    owner_id=owner_id,
                    reason="Superseded by updated action specification.",
                    now=current_time,
                    commit=False,
                )

        return cls.create_approval_request(
            db,
            owner_id=owner_id,
            entity_type=entity_type,
            entity_id=entity_id,
            workflow_run_id=workflow_run_id,
            requested_by_agent=requested_by_agent,
            action_spec_hash=action_spec_hash,
            redacted_payload=redacted_payload,
            tool_id=tool_id,
            permission_level=permission_level,
            requires_approval_hint=requires_approval_hint,
            category=category,
            arguments=arguments,
            task_specs=task_specs,
            granted_permissions=granted_permissions,
            has_credentials=has_credentials,
            retry_count=retry_count,
            task_count=task_count,
            parameter_substituted=parameter_substituted,
            is_restricted_external_http=is_restricted_external_http,
            untrusted_metadata=untrusted_metadata,
            scope_type=scope_type,
            scope_key=scope_key,
            now=current_time,
            commit=commit,
        )

    @classmethod
    def validate_approved_request_for_execution(
        cls,
        db: Session,
        *,
        request_id: uuid.UUID,
        owner_id: uuid.UUID,
        expected_action_spec_hash: str | None = None,
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Read-only pre-execution verification of an APPROVED, unconsumed, non-expired request."""
        current_time = _as_utc(now) or _now_utc()
        req = db.get(ApprovalRequest, request_id)
        if req is None:
            raise ResourceNotFoundError(f"Approval request '{request_id}' was not found.")
        if req.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to use this approval request.")
        if req.status != ApprovalStatus.APPROVED:
            raise ConflictError(
                f"Approval request '{request_id}' is not APPROVED (status: {req.status.value})."
            )
        if req.consumed_at is not None:
            raise ConflictError(
                f"Approval request '{request_id}' has already been consumed and cannot be replayed."
            )
        expires_at = _as_utc(req.expires_at)
        if expires_at is not None and current_time >= expires_at:
            raise ConflictError(
                f"Approval request '{request_id}' has expired and cannot authorize execution."
            )
        valid_integrity, integrity_reason = _validate_stored_integrity(
            req,
            expected_action_spec_hash=expected_action_spec_hash,
            require_hash_match=expected_action_spec_hash is not None,
        )
        if not valid_integrity:
            raise WorkflowIntegrityError(
                integrity_reason or "Approval request failed integrity validation."
            )
        return req

    @classmethod
    def verify_active_workflow_claim(
        cls,
        db: Session,
        *,
        request_id: uuid.UUID,
        owner_id: uuid.UUID,
        expected_action_spec_hash: str,
        now: datetime | None = None,
    ) -> ApprovalRequest:
        """Verify an already-claimed in-flight workflow ApprovalRequest (status=APPROVED, consumed_at!=None)."""
        current_time = _as_utc(now) or _now_utc()
        req = db.get(ApprovalRequest, request_id)
        if req is None:
            raise ResourceNotFoundError(f"Approval request '{request_id}' was not found.")
        if req.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to use this approval request.")
        if req.status != ApprovalStatus.APPROVED:
            raise ConflictError(
                f"Approval request '{request_id}' is not APPROVED (status: {req.status.value})."
            )
        if req.consumed_at is None:
            raise WorkflowIntegrityError(
                f"Approval request '{request_id}' has not been durably claimed prior to execution."
            )
        expires_at = _as_utc(req.expires_at)
        if expires_at is not None and current_time >= expires_at:
            raise ConflictError(
                f"Approval request '{request_id}' has expired."
            )
        valid_integrity, integrity_reason = _validate_stored_integrity(
            req,
            expected_action_spec_hash=expected_action_spec_hash,
            require_hash_match=True,
        )
        if not valid_integrity:
            raise WorkflowIntegrityError(
                integrity_reason or "Claimed approval request failed integrity validation."
            )
        return req

    @classmethod
    def consume_approved_request(
        cls,
        db: Session,
        *,
        request_id: uuid.UUID,
        owner_id: uuid.UUID,
        expected_action_spec_hash: str | None = None,
        now: datetime | None = None,
        commit: bool = True,
    ) -> ApprovalRequest:
        """Atomically consume a valid, unexpired APPROVED request (one-time use)."""
        current_time = _as_utc(now) or _now_utc()
        req = _load_request_for_decision(db, request_id=request_id)
        if req is None:
            raise ResourceNotFoundError(f"Approval request '{request_id}' was not found.")
        if req.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to consume this approval request.")
        if req.status != ApprovalStatus.APPROVED:
            raise ConflictError(
                f"Approval request '{request_id}' is not APPROVED (status: {req.status.value})."
            )
        if req.consumed_at is not None:
            raise ConflictError(
                f"Approval request '{request_id}' has already been consumed and cannot be replayed."
            )
        expires_at = _as_utc(req.expires_at)
        if expires_at is not None and current_time >= expires_at:
            raise ConflictError(
                f"Approval request '{request_id}' has expired and cannot authorize execution."
            )

        valid_integrity, integrity_reason = _validate_stored_integrity(
            req,
            expected_action_spec_hash=expected_action_spec_hash,
            require_hash_match=expected_action_spec_hash is not None,
        )
        if not valid_integrity:
            cls._record_denial_and_raise(
                db,
                req=req,
                actor_id=owner_id,
                event_type=ApprovalAuditEventType.HASH_MISMATCH_BLOCKED,
                error_to_raise=WorkflowIntegrityError(
                    integrity_reason or "Approval specification failed integrity validation."
                ),
                reason=integrity_reason or "Approval specification failed integrity validation.",
                details={"action": "consume_denied"},
                commit=commit,
            )

        try:
            res = db.execute(
                update(ApprovalRequest)
                .where(
                    ApprovalRequest.id == req.id,
                    ApprovalRequest.owner_id == owner_id,
                    ApprovalRequest.status == ApprovalStatus.APPROVED,
                    ApprovalRequest.consumed_at.is_(None),
                )
                .values(consumed_at=current_time, updated_at=current_time)
            )
            if res.rowcount != 1:
                if commit:
                    db.rollback()
                raise ConflictError(
                    f"Approval request '{request_id}' was already consumed concurrently."
                )

            cls.record_audit_event(
                db,
                owner_id=owner_id,
                approval_request_id=req.id,
                entity_type=req.entity_type,
                entity_id=req.entity_id,
                event_type=ApprovalAuditEventType.CONSUMED,
                risk_level=req.risk_level,
                action_spec_hash=req.action_spec_hash,
                requested_by_agent=req.requested_by_agent,
                decided_by_user_id=owner_id,
                details={"consumed_at": current_time.isoformat()},
            )
            if commit:
                db.commit()
                db.expire(req)
                db.refresh(req)
            else:
                db.flush()
                db.expire(req)
            return req
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Failed consuming approval request %s: %s", request_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to consume approval request.") from exc
        except Exception:
            if commit:
                db.rollback()
            raise

    @classmethod
    def invalidate_approvals_for_entity(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        entity_type: ApprovalEntityType,
        entity_id: uuid.UUID,
        reason: str,
        now: datetime | None = None,
        commit: bool = True,
    ) -> int:
        """Invalidate any active PENDING or unconsumed APPROVED requests when an entity changes."""
        current_time = _as_utc(now) or _now_utc()
        scrubbed_reason = _sanitize_comment(reason) or "Specification modified; prior approval invalidated."
        rows = list(
            db.scalars(
                select(ApprovalRequest).where(
                    ApprovalRequest.owner_id == owner_id,
                    ApprovalRequest.entity_type == entity_type,
                    ApprovalRequest.entity_id == entity_id,
                    ApprovalRequest.status.in_((ApprovalStatus.PENDING, ApprovalStatus.APPROVED)),
                    ApprovalRequest.consumed_at.is_(None),
                )
            ).all()
        )
        if not rows:
            return 0

        invalidated = 0
        try:
            for req in rows:
                res = db.execute(
                    update(ApprovalRequest)
                    .where(
                        ApprovalRequest.id == req.id,
                        ApprovalRequest.owner_id == owner_id,
                        ApprovalRequest.status.in_((ApprovalStatus.PENDING, ApprovalStatus.APPROVED)),
                        ApprovalRequest.consumed_at.is_(None),
                    )
                    .values(
                        status=ApprovalStatus.CANCELLED,
                        decided_by_user_id=owner_id,
                        decision_comment=scrubbed_reason,
                        decided_at=current_time,
                        updated_at=current_time,
                    )
                )
                if res.rowcount == 1:
                    invalidated += 1
                    cls.record_audit_event(
                        db,
                        owner_id=owner_id,
                        approval_request_id=req.id,
                        entity_type=req.entity_type,
                        entity_id=req.entity_id,
                        event_type=ApprovalAuditEventType.CANCELLED,
                        risk_level=req.risk_level,
                        action_spec_hash=req.action_spec_hash,
                        requested_by_agent=req.requested_by_agent,
                        decided_by_user_id=owner_id,
                        decision_comment=scrubbed_reason,
                        details={"invalidated_at": current_time.isoformat()},
                    )
            if commit:
                db.commit()
            else:
                db.flush()
            return invalidated
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Failed invalidating entity approvals: %s", type(exc).__name__)
            raise ServiceDatabaseError("Unable to invalidate prior approvals.") from exc
        except Exception:
            if commit:
                db.rollback()
            raise

    @classmethod
    def get_request_audit_history(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        request_id: uuid.UUID | None = None,
        entity_type: ApprovalEntityType | None = None,
        entity_id: uuid.UUID | None = None,
        limit: int = 100,
    ) -> list[ApprovalAuditLog]:
        """Return append-only audit logs scoped strictly to the owner."""
        bounded_limit = max(1, min(int(limit), 500))
        filters = [ApprovalAuditLog.owner_id == owner_id]
        try:
            if request_id is not None:
                # Verify ownership if the ApprovalRequest still exists.
                existing_req = db.get(ApprovalRequest, request_id)
                if existing_req is not None and existing_req.owner_id != owner_id:
                    raise ForbiddenError("You do not have permission to view this audit history.")
                filters.append(ApprovalAuditLog.approval_request_id == request_id)
            if entity_type is not None:
                filters.append(ApprovalAuditLog.entity_type == entity_type)
            if entity_id is not None:
                filters.append(ApprovalAuditLog.entity_id == entity_id)

            return list(
                db.scalars(
                    select(ApprovalAuditLog)
                    .where(*filters)
                    .order_by(ApprovalAuditLog.created_at.asc(), ApprovalAuditLog.id.asc())
                    .limit(bounded_limit)
                ).all()
            )
        except SQLAlchemyError as exc:
            raise_governance_database_error("retrieve approval audit history", exc)

    @classmethod
    def list_audit_logs(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        approval_request_id: uuid.UUID | None = None,
        entity_type: ApprovalEntityType | None = None,
        entity_id: uuid.UUID | None = None,
        event_type: ApprovalAuditEventType | None = None,
        risk_level: RiskLevel | None = None,
        created_after: datetime | None = None,
        created_before: datetime | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> ApprovalAuditLogListPage:
        """Return paginated, owner-scoped read-only governance audit trail events."""
        bounded_limit = max(1, min(int(limit), 200))
        bounded_offset = max(0, int(offset))

        filters = [ApprovalAuditLog.owner_id == owner_id]
        try:
            if approval_request_id is not None:
                existing_req = db.get(ApprovalRequest, approval_request_id)
                if existing_req is not None and existing_req.owner_id != owner_id:
                    raise ForbiddenError("You do not have permission to view this audit history.")
                filters.append(ApprovalAuditLog.approval_request_id == approval_request_id)
            if entity_type is not None:
                filters.append(ApprovalAuditLog.entity_type == entity_type)
            if entity_id is not None:
                filters.append(ApprovalAuditLog.entity_id == entity_id)
            if event_type is not None:
                filters.append(ApprovalAuditLog.event_type == event_type)
            if risk_level is not None:
                filters.append(ApprovalAuditLog.risk_level == risk_level)
            if created_after is not None:
                filters.append(ApprovalAuditLog.created_at >= (_as_utc(created_after) or created_after))
            if created_before is not None:
                filters.append(ApprovalAuditLog.created_at <= (_as_utc(created_before) or created_before))

            total = db.scalar(select(func.count()).select_from(ApprovalAuditLog).where(*filters)) or 0
            rows = list(
                db.scalars(
                    select(ApprovalAuditLog)
                    .where(*filters)
                    .order_by(ApprovalAuditLog.created_at.desc(), ApprovalAuditLog.id.desc())
                    .limit(bounded_limit)
                    .offset(bounded_offset)
                ).all()
            )
        except SQLAlchemyError as exc:
            raise_governance_database_error("list governance audit logs", exc)
        return ApprovalAuditLogListPage(
            items=rows,
            total=int(total),
            limit=bounded_limit,
            offset=bounded_offset,
        )

    @classmethod
    def get_notification(
        cls,
        db: Session,
        *,
        notification_id: uuid.UUID,
        owner_id: uuid.UUID,
    ) -> GovernanceNotification:
        """Retrieve a single GovernanceNotification after verifying owner authorization."""
        try:
            notif = db.get(GovernanceNotification, notification_id)
        except SQLAlchemyError as exc:
            raise_governance_database_error("retrieve governance notification", exc)
        if notif is None:
            raise ResourceNotFoundError(f"Notification '{notification_id}' was not found.")
        if notif.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to access this notification.")
        return notif

    @classmethod
    def list_notifications(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        unread_only: bool = False,
        notification_type: GovernanceNotificationType | None = None,
        severity: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> GovernanceNotificationListPage:
        """Return paginated owner-scoped governance notifications and unread count."""
        bounded_limit = max(1, min(int(limit), 200))
        bounded_offset = max(0, int(offset))

        base_filters = [GovernanceNotification.owner_id == owner_id]
        list_filters = list(base_filters)
        if unread_only:
            list_filters.append(GovernanceNotification.is_read.is_(False))
        if notification_type is not None:
            list_filters.append(GovernanceNotification.notification_type == notification_type)
        if severity and severity.strip():
            list_filters.append(GovernanceNotification.severity == severity.strip().upper())

        try:
            unread_count = (
                db.scalar(
                    select(func.count())
                    .select_from(GovernanceNotification)
                    .where(*base_filters, GovernanceNotification.is_read.is_(False))
                )
                or 0
            )
            total = (
                db.scalar(
                    select(func.count()).select_from(GovernanceNotification).where(*list_filters)
                )
                or 0
            )
            rows = list(
                db.scalars(
                    select(GovernanceNotification)
                    .where(*list_filters)
                    .order_by(GovernanceNotification.created_at.desc(), GovernanceNotification.id.desc())
                    .limit(bounded_limit)
                    .offset(bounded_offset)
                ).all()
            )
        except SQLAlchemyError as exc:
            raise_governance_database_error("list governance notifications", exc)
        return GovernanceNotificationListPage(
            items=rows,
            total=int(total),
            unread_count=int(unread_count),
            limit=bounded_limit,
            offset=bounded_offset,
        )

    @classmethod
    def mark_notification_read(
        cls,
        db: Session,
        *,
        notification_id: uuid.UUID,
        owner_id: uuid.UUID,
        now: datetime | None = None,
        commit: bool = True,
    ) -> GovernanceNotification:
        """Mark one owned notification as read idempotently."""
        notif = db.get(GovernanceNotification, notification_id)
        if notif is None:
            raise ResourceNotFoundError(f"Notification '{notification_id}' was not found.")
        if notif.owner_id != owner_id:
            raise ForbiddenError("You do not have permission to access this notification.")

        if notif.is_read:
            return notif

        current_time = _as_utc(now) or _now_utc()
        try:
            notif.is_read = True
            notif.read_at = current_time
            if commit:
                db.commit()
                db.refresh(notif)
            else:
                db.flush()
            return notif
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Failed marking notification read: %s", type(exc).__name__)
            raise ServiceDatabaseError("Unable to update notification status.") from exc

    @classmethod
    def mark_all_notifications_read(
        cls,
        db: Session,
        *,
        owner_id: uuid.UUID,
        now: datetime | None = None,
        commit: bool = True,
    ) -> int:
        """Mark all unread notifications owned by `owner_id` as read and return updated count."""
        current_time = _as_utc(now) or _now_utc()
        try:
            res = db.execute(
                update(GovernanceNotification)
                .where(
                    GovernanceNotification.owner_id == owner_id,
                    GovernanceNotification.is_read.is_(False),
                )
                .values(is_read=True, read_at=current_time)
            )
            if commit:
                db.commit()
            else:
                db.flush()
            return int(res.rowcount or 0)
        except SQLAlchemyError as exc:
            if commit:
                db.rollback()
            logger.warning("Failed marking all notifications read: %s", type(exc).__name__)
            raise ServiceDatabaseError("Unable to update notification statuses.") from exc


__all__ = [
    "ApprovalAuditLogListPage",
    "ApprovalRequestListPage",
    "ApprovalService",
    "GovernanceNotificationListPage",
    "MAX_COMMENT_LENGTH",
]
