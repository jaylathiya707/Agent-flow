"""Persistence, ownership, HITL approval, resume, retry, and cancel services for Phase 7 LangGraph Orchestration."""

from datetime import datetime, timedelta, timezone
import hmac
import logging
from pathlib import Path
import sys
from typing import Any
import uuid

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

# Ensure repository root (`ai_engine/`) is importable regardless of working directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.orchestration import (  # noqa: E402
    MultiAgentOrchestrator,
    OrchestrationState,
    SQLAlchemyCheckpointSaver,
)
from ai_engine.orchestration.secret_crypto import (  # noqa: E402
    WorkflowEncryptionError,
    WorkflowEncryptionKeyError,
    WorkflowSecretIntegrityError,
    canonical_sha256,
    decrypt_json_payload,
    encrypt_json_payload,
)
from ai_engine.tools import redact_sensitive_data, redact_sensitive_text  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.session import get_session_factory  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalEntityType,
    ApprovalStatus,
    FailureCategory,
    MemoryScope,
    ReliabilityAlertSeverity,
    ReliabilityComponent,
    WorkflowStatus,
)
from app.models.execution import ExecutionSession  # noqa: E402
from app.models.planner import PlanningSession  # noqa: E402
from app.models.workflow import WorkflowCheckpoint, WorkflowRun  # noqa: E402
from app.schemas.execution import (  # noqa: E402
    ExecutionRetryRequest,
    ExecutionStartRequest,
    ExecutionTaskOverride,
)
from app.schemas.memory import AgentMemoryCreate  # noqa: E402
from app.schemas.orchestration import (  # noqa: E402
    WorkflowApproveRequest,
    WorkflowHistoryClearResponse,
    WorkflowListResponse,
    WorkflowRejectRequest,
    WorkflowResumeRequest,
    WorkflowRunRead,
    WorkflowRunSummary,
    WorkflowStartRequest,
)
from app.schemas.planner import (  # noqa: E402
    PlanApproveRequest,
    PlanRejectRequest,
    PlannerGenerateRequest,
    PlannerValidateRequest,
)
from app.schemas.research import ResearchGenerateRequest  # noqa: E402
from app.schemas.tools import ExternalToolExecuteRequest  # noqa: E402
from app.services import (  # noqa: E402
    execution_service,
    memory_service,
    planner_service,
    research_service,
    tool_service,
)
from app.services.approval_service import ApprovalService  # noqa: E402
from app.services.memory_service import MemoryValidationError  # noqa: E402
from app.services.reliability_telemetry import (  # noqa: E402
    record_event_with_factory,
    record_reliability_alert,
    record_reliability_event,
)
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
    WorkflowIntegrityError,
    WorkflowSecurityConfigurationError,
)

logger = logging.getLogger(__name__)

_ACTIVE_WORKFLOW_STATUSES: tuple[WorkflowStatus, ...] = (
    WorkflowStatus.PENDING,
    WorkflowStatus.RUNNING,
    WorkflowStatus.AWAITING_APPROVAL,
    WorkflowStatus.APPROVED,
)

_TERMINAL_WORKFLOW_STATUSES: tuple[WorkflowStatus, ...] = (
    WorkflowStatus.COMPLETED,
    WorkflowStatus.REJECTED,
    WorkflowStatus.CANCELLED,
)

_DELETABLE_WORKFLOW_STATUSES: tuple[WorkflowStatus, ...] = (
    WorkflowStatus.COMPLETED,
    WorkflowStatus.FAILED,
    WorkflowStatus.REJECTED,
    WorkflowStatus.CANCELLED,
)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


DEFAULT_WORKFLOW_CLAIM_LEASE_SECONDS = 300


def _inspect_checkpoint_advancement(
    orchestrator: Any, workflow_id: uuid.UUID
) -> tuple[bool, dict[str, Any]]:
    """Inspect persisted LangGraph checkpoint state without re-executing nodes."""
    try:
        snap = (
            orchestrator._graph.get_state(orchestrator._thread_config(str(workflow_id)))
            if hasattr(orchestrator, "_graph")
            else None
        )
    except WorkflowEncryptionKeyError as exc:
        raise WorkflowSecurityConfigurationError(str(exc)) from exc
    except WorkflowSecretIntegrityError as exc:
        raise WorkflowIntegrityError(str(exc)) from exc
    snap_vals = dict(getattr(snap, "values", None) or {})
    snap_next = tuple(getattr(snap, "next", ()) or ())
    cp_status = str(snap_vals.get("workflow_status") or "").upper()
    advanced = (
        (not snap_next and cp_status in ("COMPLETED", "FAILED", "REJECTED", "CANCELLED"))
        or (
            snap_vals.get("current_stage") == "HUMAN_APPROVAL"
            and snap_vals.get("tool_execution_status") == "COMPLETED"
            and cp_status == "AWAITING_APPROVAL"
        )
    )
    return advanced, snap_vals


def _fence_and_release_workflow_claim(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    owner_id: uuid.UUID,
    claim_id: str,
) -> WorkflowRun:
    """Verify active fencing claim_id on WorkflowRun and clear lease columns before final sync."""
    fence_result = db.execute(
        update(WorkflowRun)
        .where(
            WorkflowRun.id == workflow_id,
            WorkflowRun.owner_id == owner_id,
            WorkflowRun.workflow_status == WorkflowStatus.RUNNING,
            WorkflowRun.claim_id == claim_id,
        )
        .values(
            claim_id=None,
            claim_acquired_at=None,
            claim_expires_at=None,
            updated_at=_now_utc(),
        )
        .execution_options(synchronize_session=False)
    )
    if fence_result.rowcount != 1:
        db.rollback()
        raise ConflictError(
            f"Workflow '{workflow_id}' execution claim lease was lost or superseded."
        )
    fenced_row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    db.refresh(fenced_row)
    return fenced_row


def _handle_post_claim_execution_exception(
    db: Session,
    *,
    workflow_id: uuid.UUID,
    owner_id: uuid.UUID,
    active_claim_id: str,
    orchestrator: Any,
    failure_prefix: str,
    exc: Exception,
) -> None:
    """Handle exception after claim commit: fail closed if checkpoint un-advanced, else yield lease for sync recovery."""
    db.rollback()
    checkpoint_advanced = False
    if not isinstance(exc, (WorkflowEncryptionKeyError, WorkflowSecretIntegrityError)):
        try:
            checkpoint_advanced, _ = _inspect_checkpoint_advancement(orchestrator, workflow_id)
        except Exception:
            checkpoint_advanced = False

    now_utc = _now_utc()
    if checkpoint_advanced:
        try:
            db.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == workflow_id,
                    WorkflowRun.owner_id == owner_id,
                    WorkflowRun.workflow_status == WorkflowStatus.RUNNING,
                    WorkflowRun.claim_id == active_claim_id,
                )
                .values(claim_expires_at=now_utc, updated_at=now_utc)
                .execution_options(synchronize_session=False)
            )
            db.commit()
        except SQLAlchemyError:
            db.rollback()
    else:
        try:
            fail_row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
            if (
                fail_row.workflow_status == WorkflowStatus.RUNNING
                and fail_row.claim_id == active_claim_id
            ):
                fail_row.workflow_status = WorkflowStatus.FAILED
                fail_row.claim_id = None
                fail_row.claim_acquired_at = None
                fail_row.claim_expires_at = None
                fail_row.approved_spec_hash = None
                fail_row.approval_decision = None
                fail_row.tool_approval_hash = None
                fail_row.completed_at = now_utc
                fail_row.errors_json = [
                    *(fail_row.errors_json or []),
                    f"{failure_prefix}: {redact_sensitive_text(str(exc))}",
                ]
                db.commit()
        except SQLAlchemyError:
            db.rollback()

    if isinstance(exc, WorkflowEncryptionKeyError):
        raise WorkflowSecurityConfigurationError(str(exc)) from exc
    if isinstance(exc, WorkflowSecretIntegrityError):
        raise WorkflowIntegrityError(str(exc)) from exc
    if isinstance(exc, SQLAlchemyError):
        logger.warning("Database error during workflow '%s' recovery/execution: %s", workflow_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to persist workflow execution state.") from exc
    raise exc


def _recover_stale_running_workflow(
    db: Session,
    *,
    row: WorkflowRun,
    owner_id: uuid.UUID,
    orchestrator: Any,
    lease_seconds: int = DEFAULT_WORKFLOW_CLAIM_LEASE_SECONDS,
) -> WorkflowRunRead:
    """Acquire an atomic recovery lease for RUNNING workflows and reconcile without re-running protected nodes."""
    now_utc = _now_utc()
    lease_exp = _as_utc(row.claim_expires_at)
    if lease_exp is not None and now_utc < lease_exp:
        raise ConflictError(
            f"Workflow '{row.id}' is currently running under an active claim lease (expires at {lease_exp.isoformat()})."
        )

    recovery_claim_id = uuid.uuid4().hex
    recovery_expires_at = now_utc + timedelta(seconds=lease_seconds)
    try:
        cas_res = db.execute(
            update(WorkflowRun)
            .where(
                WorkflowRun.id == row.id,
                WorkflowRun.owner_id == owner_id,
                WorkflowRun.workflow_status == WorkflowStatus.RUNNING,
                or_(
                    WorkflowRun.claim_expires_at.is_(None),
                    WorkflowRun.claim_expires_at <= now_utc,
                ),
            )
            .values(
                claim_id=recovery_claim_id,
                claim_acquired_at=now_utc,
                claim_expires_at=recovery_expires_at,
                updated_at=now_utc,
            )
            .execution_options(synchronize_session=False)
        )
        if cas_res.rowcount != 1:
            db.rollback()
            record_event_with_factory(
                get_session_factory(),
                owner_id=owner_id,
                component=ReliabilityComponent.WORKFLOW,
                operation="recover_stale_workflow",
                entity_id=row.id,
                status="CONFLICT",
                error_code="WORKFLOW_RECOVERY_CONFLICT",
                failure_category=FailureCategory.INTERNAL,
                metadata={"workflow_status": row.workflow_status.value},
            )
            raise ConflictError(
                f"Workflow '{row.id}' recovery lease could not be acquired concurrently."
            )
        record_reliability_event(
            db,
            owner_id=owner_id,
            component=ReliabilityComponent.WORKFLOW,
            operation="recover_stale_workflow",
            entity_id=row.id,
            status="STALE_DETECTED",
            metadata={"recovery_claim_id": recovery_claim_id},
            commit=False,
        )
        db.commit()
        db.refresh(row)
    except ConflictError:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed acquiring recovery lease for workflow %s: %s", row.id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to acquire workflow recovery lease.") from exc

    advanced, snap_vals = _inspect_checkpoint_advancement(orchestrator, row.id)
    if advanced:
        final_state = orchestrator._normalize_result(str(row.id), snap_vals)
        try:
            fenced_row = _fence_and_release_workflow_claim(
                db,
                workflow_id=row.id,
                owner_id=owner_id,
                claim_id=recovery_claim_id,
            )
            _sync_workflow_from_state(fenced_row, final_state)
            _sync_workflow_gate_approval_request(
                db,
                row=fenced_row,
                orchestrator=orchestrator,
                commit=False,
            )
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=ReliabilityComponent.WORKFLOW,
                operation="recover_stale_workflow",
                entity_id=row.id,
                status="RECOVERED",
                failure_category=FailureCategory.NONE,
                metadata={
                    "checkpoint_advanced": True,
                    "workflow_status": fenced_row.workflow_status.value,
                },
                commit=False,
            )
            db.commit()
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            db.rollback()
            logger.warning("Failed reconciling checkpoint for workflow %s: %s", row.id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to reconcile workflow checkpoint state.") from exc
        _record_workflow_completion_memory(db, owner_id=owner_id, row=fenced_row, state=final_state)
        return _serialize_workflow(_get_owned_workflow_or_raise(db, row.id, owner_id))

    # Checkpoint did NOT advance: never blindly rerun protected node with a consumed approval!
    try:
        fenced_row = _fence_and_release_workflow_claim(
            db,
            workflow_id=row.id,
            owner_id=owner_id,
            claim_id=recovery_claim_id,
        )
        fenced_row.workflow_status = WorkflowStatus.FAILED
        fenced_row.approved_spec_hash = None
        fenced_row.approval_decision = None
        fenced_row.tool_approval_hash = None
        fenced_row.completed_at = _now_utc()
        fenced_row.errors_json = [
            *(fenced_row.errors_json or []),
            "Abandoned workflow claim recovered after lease expiry; checkpoint did not advance. Consumed approval cannot be replayed and a new approval is required.",
        ]
        record_reliability_event(
            db,
            owner_id=owner_id,
            component=ReliabilityComponent.WORKFLOW,
            operation="recover_stale_workflow",
            entity_id=row.id,
            status="FAILED",
            error_code="ABANDONED_WORKFLOW_CLAIM",
            failure_category=FailureCategory.APPROVAL,
            metadata={"checkpoint_advanced": False},
            commit=False,
        )
        record_reliability_alert(
            db,
            owner_id=owner_id,
            alert_type="STALE_RUN_DETECTED",
            severity=ReliabilityAlertSeverity.CRITICAL,
            component=ReliabilityComponent.WORKFLOW,
            title="Abandoned workflow failed closed",
            message=(
                f"Workflow {row.id} claim lease expired before checkpoint advancement and now "
                "requires fresh approval."
            ),
            commit=False,
        )
        db.commit()
    except ConflictError:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed failing closed abandoned claim for workflow %s: %s", row.id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to finalize abandoned workflow recovery state.") from exc

    raise ConflictError(
        f"Workflow '{row.id}' abandoned claim recovered to FAILED after lease expiry; checkpoint did not advance and consumed approval cannot be replayed."
    )


def _require_workflow_encryption_key() -> str:
    """Validate and return configured AES-256-GCM key, failing closed if missing/invalid."""
    try:
        return get_settings().require_workflow_encryption_key()
    except ValueError as exc:
        raise WorkflowSecurityConfigurationError(str(exc)) from exc


def _redact_task_overrides_list(overrides: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    redacted: list[dict[str, Any]] = []
    for ov in overrides or []:
        if not isinstance(ov, dict):
            continue
        item = dict(ov)
        if "tool_arguments" in item and isinstance(item["tool_arguments"], dict):
            item["tool_arguments"] = redact_sensitive_data(item["tool_arguments"])
        redacted.append(item)
    return redacted


def _encrypt_task_overrides(workflow_id: uuid.UUID, overrides: list[dict[str, Any]]) -> str:
    enc_key = _require_workflow_encryption_key()
    return encrypt_json_payload(
        overrides,
        encryption_key=enc_key,
        aad=f"wf:{workflow_id}:task_overrides",
    )


def _decrypt_task_overrides(row: WorkflowRun) -> list[dict[str, Any]]:
    if not row.encrypted_task_overrides:
        return list(row.task_overrides_json or [])
    enc_key = _require_workflow_encryption_key()
    try:
        decrypted = decrypt_json_payload(
            row.encrypted_task_overrides,
            encryption_key=enc_key,
            aad=f"wf:{row.id}:task_overrides",
        )
    except WorkflowEncryptionKeyError as exc:
        raise WorkflowSecurityConfigurationError(str(exc)) from exc
    except WorkflowSecretIntegrityError as exc:
        raise WorkflowIntegrityError(
            "Encrypted workflow task overrides failed integrity verification."
        ) from exc
    if not isinstance(decrypted, list):
        raise WorkflowIntegrityError("Decrypted workflow task overrides payload is malformed.")
    return decrypted


def _canonical_override_item(ov: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": str(ov.get("task_id") or ""),
        "tool_name": str(ov.get("tool_name") or ""),
        "tool_arguments": dict(ov.get("tool_arguments") or {}),
        "requires_human_approval": ov.get("requires_human_approval"),
    }


def _compute_workflow_spec_hash(
    *,
    workflow_id: uuid.UUID,
    owner_id: uuid.UUID,
    planning_session_id: uuid.UUID | None,
    granted_permissions: list[str],
    task_overrides: list[dict[str, Any]],
) -> str:
    """Compute canonical SHA-256 hash binding workflow approval to exact specs & permissions."""
    return canonical_sha256(
        {
            "workflow_id": str(workflow_id),
            "owner_id": str(owner_id),
            "planning_session_id": str(planning_session_id or ""),
            "granted_permissions": sorted({str(p).upper() for p in granted_permissions}),
            "task_overrides": [_canonical_override_item(ov) for ov in (task_overrides or [])],
        }
    )


def _compute_tool_approval_hash(
    *,
    workflow_id: uuid.UUID,
    owner_id: uuid.UUID,
    granted_permissions: list[str],
    pending_items: list[dict[str, Any]],
) -> str:
    """Bind workflow TOOL_APPROVAL to exact pending tool IDs, permissions & arguments."""
    normalized = [
        {
            "tool_id": str(item.get("tool_id") or ""),
            "permission_level": str(item.get("permission_level") or ""),
            "arguments": dict(item.get("arguments") or {}),
        }
        for item in (pending_items or [])
    ]
    return canonical_sha256(
        {
            "workflow_id": str(workflow_id),
            "owner_id": str(owner_id),
            "granted_permissions": sorted({str(p).upper() for p in granted_permissions}),
            "pending_items": normalized,
        }
    )


def _workflow_overrides_require_restricted_approval(
    overrides: list[dict[str, Any]],
    *,
    owner_id: uuid.UUID,
) -> bool:
    """Return True if any workflow task override targets a restricted WRITE/DESTRUCTIVE/HITL tool."""
    if not overrides:
        return False
    exec_agent = execution_service.build_execution_agent_for_user(owner_id)
    for ov in overrides:
        if ov.get("requires_human_approval") is True:
            return True
        tool_name = str(ov.get("tool_name") or "").strip()
        if not tool_name:
            continue
        if tool_name in exec_agent._tool_registry._tools:
            meta = exec_agent._tool_registry.get_tool_metadata(tool_name)
            if meta.requires_approval or meta.permission == "WRITE":
                return True
        elif (
            exec_agent._external_tool_executor is not None
            and tool_name in exec_agent._external_tool_executor._registry._tools
        ):
            defn = exec_agent._external_tool_executor._registry.get_entry(tool_name).definition
            if defn.requires_approval or defn.permission_level in {"WRITE", "DESTRUCTIVE"}:
                return True
        else:
            return True
    return False


class _BackendOrchestrationServiceAdapter:
    """Connects LangGraph nodes directly to AgentFlow backend service modules."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def prepare_external_tools(
        self,
        *,
        owner_id: str,
        workflow_id: str,
        tool_requests: list[dict[str, Any]],
        granted_permissions: list[str],
    ) -> dict[str, Any]:
        _ = workflow_id
        owner_uuid = uuid.UUID(owner_id)
        reg = tool_service.build_external_tool_registry_for_user(owner_uuid)
        overrides = tool_service._load_user_overrides(self._db, owner_uuid)
        granted = {str(p).upper() for p in granted_permissions}
        if "COMPUTE" in granted or "TRANSFORM" in granted:
            granted.add("READ")

        approval_required = False
        pending_items: list[dict[str, Any]] = []
        for idx, req in enumerate(tool_requests):
            tool_id = str(req.get("tool_id") or "").strip()
            args = dict(req.get("arguments") or {})
            entry = reg.get_entry(tool_id, overrides=overrides)
            defn = entry.definition
            if not defn.enabled:
                raise ValueError(f"Tool '{tool_id}' is disabled for your account.")
            if defn.permission_level not in granted:
                raise ValueError(
                    f"Permission '{defn.permission_level}' must be granted for tool '{tool_id}'."
                )
            reg.validate_input(entry, args)
            if not defn.configured:
                raise ValueError(defn.configuration_note or f"Tool '{tool_id}' is not configured.")
            needs_app = defn.requires_approval or defn.permission_level in {"WRITE", "DESTRUCTIVE"}
            if needs_app:
                approval_required = True
            pending_items.append(
                {
                    "index": idx,
                    "tool_id": tool_id,
                    "permission_level": defn.permission_level,
                    "requires_approval": needs_app,
                    "granted_permissions": sorted(granted),
                    "arguments": args,
                }
            )
        return {"approval_required": approval_required, "pending_items": pending_items}

    def execute_prepared_tools(
        self,
        *,
        owner_id: str,
        workflow_id: str,
        pending_items: list[dict[str, Any]],
        human_approved: bool,
    ) -> list[dict[str, Any]]:
        owner_uuid = uuid.UUID(owner_id)
        wf_uuid = uuid.UUID(workflow_id)
        wf_row = _get_owned_workflow_or_raise(self._db, wf_uuid, owner_uuid)
        needs_restricted = any(bool(item.get("requires_approval")) for item in (pending_items or []))
        verified_tool_approval = False
        if needs_restricted:
            if not human_approved or not wf_row.tool_approval_hash:
                raise WorkflowIntegrityError(
                    "Restricted workflow external tool execution requires verified owner approval."
                )
            expected_tool_hash = _compute_tool_approval_hash(
                workflow_id=wf_uuid,
                owner_id=owner_uuid,
                granted_permissions=list(wf_row.granted_permissions_json or []),
                pending_items=pending_items,
            )
            if not hmac.compare_digest(wf_row.tool_approval_hash, expected_tool_hash):
                raise WorkflowIntegrityError(
                    "Workflow external tool approval hash mismatch; execution blocked."
                )
            tool_req = ApprovalService.find_latest_request_for_entity(
                self._db,
                owner_id=owner_uuid,
                entity_type=ApprovalEntityType.WORKFLOW_TOOL,
                entity_id=wf_uuid,
            )
            if tool_req is None:
                raise WorkflowIntegrityError(
                    "Missing canonical workflow tool approval request."
                )
            if wf_row.workflow_status != WorkflowStatus.RUNNING:
                raise WorkflowIntegrityError(
                    "Restricted workflow external tool execution requires a claimed RUNNING workflow."
                )
            lease_exp = _as_utc(wf_row.claim_expires_at)
            if not wf_row.claim_id or lease_exp is None or _now_utc() >= lease_exp:
                raise WorkflowIntegrityError(
                    "Workflow external tool execution claim lease is missing or expired."
                )
            ApprovalService.verify_active_workflow_claim(
                self._db,
                request_id=tool_req.id,
                owner_id=owner_uuid,
                expected_action_spec_hash=expected_tool_hash,
            )
            verified_tool_approval = True

        results: list[dict[str, Any]] = []
        for item in pending_items:
            tool_id = str(item["tool_id"])
            perms = [
                p
                for p in item.get("granted_permissions", ["READ"])
                if p in {"READ", "WRITE", "DESTRUCTIVE"}
            ] or ["READ"]
            exec_res = tool_service.request_tool_execution(
                self._db,
                owner_id=owner_uuid,
                payload=ExternalToolExecuteRequest(
                    tool_id=tool_id,
                    arguments=dict(item.get("arguments") or {}),
                    granted_permissions=perms,  # type: ignore[arg-type]
                    workflow_run_id=wf_uuid,
                    requested_by_agent="orchestration",
                ),
                allow_pre_approved=verified_tool_approval,
                approved_by_user_id=owner_uuid if verified_tool_approval else None,
            )
            results.append(
                {
                    "execution_id": str(exec_res.id),
                    "tool_id": exec_res.tool_id,
                    "status": exec_res.status.value,
                    "output": exec_res.output,
                    "error_message": exec_res.error_message,
                }
            )
            if exec_res.status.value == "FAILED":
                raise RuntimeError(
                    redact_sensitive_text(
                        exec_res.error_message or f"Workflow external tool '{tool_id}' failed."
                    )
                )
        return results

    def run_research(
        self,
        *,
        owner_id: str,
        goal: str,
        constraints: str | None,
        preferred_tech_stack: str | None,
        project_id: str | None = None,
        use_rag: bool = True,
        use_web_search: bool = False,
    ) -> dict[str, Any]:
        res = research_service.generate_and_save_research(
            self._db,
            owner_id=uuid.UUID(owner_id),
            payload=ResearchGenerateRequest(
                goal=goal,
                constraints=constraints,
                preferred_tech_stack=preferred_tech_stack,
                project_id=uuid.UUID(project_id) if project_id else None,
                use_rag=use_rag,
                use_web_search=use_web_search,
            ),
        )
        return res.model_dump(mode="json")

    def run_planner(
        self,
        *,
        owner_id: str,
        goal: str,
        constraints: str | None,
        preferred_tech_stack: str | None,
        max_tasks: int,
        research_report_id: str | None,
        project_id: str | None = None,
        use_rag: bool = True,
        tool_execution_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        exec_uuids = [uuid.UUID(x) for x in (tool_execution_ids or [])]
        plan = planner_service.generate_and_save_plan(
            self._db,
            owner_id=uuid.UUID(owner_id),
            payload=PlannerGenerateRequest(
                goal=goal,
                constraints=constraints,
                preferred_tech_stack=preferred_tech_stack,
                max_tasks=max_tasks,
                research_report_id=(
                    uuid.UUID(research_report_id) if research_report_id else None
                ),
                project_id=uuid.UUID(project_id) if project_id else None,
                use_rag=use_rag,
                tool_execution_ids=exec_uuids,
            ),
        )
        return plan.model_dump(mode="json")

    def validate_plan(
        self,
        *,
        plan_payload: dict[str, Any],
        max_tasks: int,
    ) -> dict[str, Any]:
        req = PlannerValidateRequest(
            plan_title=plan_payload.get("plan_title", "Proposed Plan"),
            plan_summary=plan_payload.get("plan_summary", ""),
            objective=plan_payload.get("objective", ""),
            goal_analysis=plan_payload.get("goal_analysis"),
            milestones=list(plan_payload.get("milestones", [])),
            tasks=list(plan_payload.get("tasks", [])),
            risks=list(plan_payload.get("risks", [])),
            assumptions=list(plan_payload.get("assumptions", [])),
            max_tasks=max_tasks,
        )
        report = planner_service.validate_proposed_plan(req)
        return report.model_dump(mode="json")

    def get_plan_state(
        self,
        *,
        owner_id: str,
        planning_session_id: str,
    ) -> dict[str, Any]:
        plan = planner_service.get_planning_session(
            self._db,
            uuid.UUID(planning_session_id),
            owner_id=uuid.UUID(owner_id),
        )
        dumped = plan.model_dump(mode="json")
        return {
            "status": plan.status.value,
            "approved_project_id": (
                str(plan.approved_project_id) if plan.approved_project_id else None
            ),
            "plan_payload": dumped,
        }

    def _verify_workflow_execution_approval(
        self,
        *,
        owner_uuid: uuid.UUID,
        workflow_id: str | None,
        planning_session_id: uuid.UUID | None,
        granted_permissions: list[str],
        raw_overrides: list[dict[str, Any]],
        caller_approved: bool,
    ) -> bool:
        """Never trust caller-supplied human_approved alone; verify DB WorkflowRun approval hash."""
        if not workflow_id:
            return False
        wf_row = _get_owned_workflow_or_raise(self._db, uuid.UUID(workflow_id), owner_uuid)
        if wf_row.workflow_status not in (
            WorkflowStatus.RUNNING,
            WorkflowStatus.FAILED,
        ):
            raise WorkflowIntegrityError("Workflow is not in an active claimed RUNNING or retryable FAILED state.")

        is_restricted = _workflow_overrides_require_restricted_approval(
            raw_overrides, owner_id=owner_uuid
        )
        if wf_row.approved_spec_hash and wf_row.approval_decision == "APPROVED":
            expected_hash = _compute_workflow_spec_hash(
                workflow_id=wf_row.id,
                owner_id=owner_uuid,
                planning_session_id=planning_session_id or wf_row.planning_session_id,
                granted_permissions=granted_permissions,
                task_overrides=raw_overrides,
            )
            if hmac.compare_digest(wf_row.approved_spec_hash, expected_hash):
                plan_req = ApprovalService.find_latest_request_for_entity(
                    self._db,
                    owner_id=owner_uuid,
                    entity_type=ApprovalEntityType.WORKFLOW_PLAN,
                    entity_id=wf_row.id,
                )
                if wf_row.workflow_status == WorkflowStatus.RUNNING:
                    lease_exp = _as_utc(wf_row.claim_expires_at)
                    if not wf_row.claim_id or lease_exp is None or _now_utc() >= lease_exp:
                        raise WorkflowIntegrityError(
                            "Workflow execution claim lease is missing or expired."
                        )
                    if plan_req is None:
                        raise WorkflowIntegrityError(
                            "Missing canonical workflow plan approval request for active workflow execution."
                        )
                    ApprovalService.verify_active_workflow_claim(
                        self._db,
                        request_id=plan_req.id,
                        owner_id=owner_uuid,
                        expected_action_spec_hash=expected_hash,
                    )
                elif plan_req is not None:
                    ApprovalService.verify_active_workflow_claim(
                        self._db,
                        request_id=plan_req.id,
                        owner_id=owner_uuid,
                        expected_action_spec_hash=expected_hash,
                    )
                return bool(caller_approved)
            if is_restricted or wf_row.workflow_status in (
                WorkflowStatus.APPROVED,
                WorkflowStatus.RUNNING,
            ):
                raise WorkflowIntegrityError(
                    "Workflow approval hash mismatch; execution overrides require fresh approval."
                )
            return False

        if is_restricted:
            raise WorkflowIntegrityError(
                "Restricted workflow execution requires bound owner approval hash."
            )
        return False

    def run_execution(
        self,
        *,
        owner_id: str,
        planning_session_id: str,
        granted_permissions: list[str],
        max_retries: int,
        task_overrides: list[dict[str, Any]] | None,
        human_approved: bool,
        workflow_id: str | None = None,
    ) -> dict[str, Any]:
        owner_uuid = uuid.UUID(owner_id)
        plan_uuid = uuid.UUID(planning_session_id)
        raw_overrides = list(task_overrides or [])
        verified_approved = self._verify_workflow_execution_approval(
            owner_uuid=owner_uuid,
            workflow_id=workflow_id,
            planning_session_id=plan_uuid,
            granted_permissions=list(granted_permissions),
            raw_overrides=raw_overrides,
            caller_approved=human_approved,
        )
        overrides = (
            [ExecutionTaskOverride.model_validate(item) for item in raw_overrides]
            if raw_overrides
            else None
        )
        exec_read = execution_service.start_execution(
            self._db,
            owner_id=owner_uuid,
            payload=ExecutionStartRequest(
                planning_session_id=plan_uuid,
                granted_permissions=granted_permissions,  # type: ignore[arg-type]
                max_retries=max_retries,
                task_overrides=overrides,
                human_approved=verified_approved,
            ),
            allow_workflow_approved=verified_approved,
        )
        return exec_read.model_dump(mode="json")

    def retry_execution(
        self,
        *,
        owner_id: str,
        execution_session_id: str,
        human_approved: bool,
        task_overrides: list[dict[str, Any]] | None,
        workflow_id: str | None = None,
    ) -> dict[str, Any]:
        owner_uuid = uuid.UUID(owner_id)
        exec_uuid = uuid.UUID(execution_session_id)
        raw_overrides = list(task_overrides or [])
        verified_approved = False
        if workflow_id:
            wf_row = _get_owned_workflow_or_raise(self._db, uuid.UUID(workflow_id), owner_uuid)
            verified_approved = self._verify_workflow_execution_approval(
                owner_uuid=owner_uuid,
                workflow_id=workflow_id,
                planning_session_id=wf_row.planning_session_id,
                granted_permissions=list(wf_row.granted_permissions_json or []),
                raw_overrides=raw_overrides,
                caller_approved=human_approved,
            )
        overrides = (
            [ExecutionTaskOverride.model_validate(item) for item in raw_overrides]
            if raw_overrides
            else None
        )
        exec_read = execution_service.retry_execution(
            self._db,
            exec_uuid,
            owner_id=owner_uuid,
            payload=ExecutionRetryRequest(
                human_approved=True if verified_approved else None,
                task_overrides=overrides,
            ),
            allow_workflow_approved=verified_approved,
        )
        return exec_read.model_dump(mode="json")

    def get_execution_details(
        self,
        *,
        owner_id: str,
        execution_session_id: str,
    ) -> dict[str, Any]:
        exec_read = execution_service.get_execution_session(
            self._db,
            uuid.UUID(execution_session_id),
            owner_id=uuid.UUID(owner_id),
        )
        return exec_read.model_dump(mode="json")


def _build_orchestrator(
    db: Session,
    *,
    services: Any | None = None,
) -> MultiAgentOrchestrator:
    adapter = services or _BackendOrchestrationServiceAdapter(db)
    encryption_key = _require_workflow_encryption_key()
    try:
        checkpointer = SQLAlchemyCheckpointSaver(
            session_factory=get_session_factory(),
            checkpoint_model=WorkflowCheckpoint,
            encryption_key=encryption_key,
        )
    except WorkflowEncryptionKeyError as exc:
        raise WorkflowSecurityConfigurationError(str(exc)) from exc
    return MultiAgentOrchestrator(adapter, checkpointer=checkpointer)


def _get_owned_workflow_or_raise(
    db: Session,
    workflow_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> WorkflowRun:
    row = db.scalar(
        select(WorkflowRun)
        .where(WorkflowRun.id == workflow_id)
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise ResourceNotFoundError(f"Workflow '{workflow_id}' was not found.")
    if row.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this workflow.")
    return row


def _serialize_workflow(row: WorkflowRun) -> WorkflowRunRead:
    return WorkflowRunRead(
        id=row.id,
        owner_id=row.owner_id,
        original_goal=row.original_goal,
        constraints=row.constraints,
        preferred_tech_stack=row.preferred_tech_stack,
        max_tasks=row.max_tasks,
        granted_permissions=list(row.granted_permissions_json or []),
        current_stage=row.current_stage,
        workflow_status=row.workflow_status,
        research_report_id=row.research_report_id,
        planning_session_id=row.planning_session_id,
        execution_session_id=row.execution_session_id,
        approved_project_id=row.approved_project_id,
        human_approval_required=row.human_approval_required,
        approval_decision=row.approval_decision,
        rejection_reason=row.rejection_reason,
        cancel_requested=row.cancel_requested,
        retry_count=row.retry_count,
        max_retries=row.max_retries,
        research_summary=row.research_summary_json,
        plan_summary=row.plan_summary_json,
        execution_summary=row.execution_summary_json,
        messages=list(row.messages_json or []),
        errors=list(row.errors_json or []),
        stage_history=list(row.stage_history_json or []),
        final_result=dict(row.final_result_json or {}),
        started_at=_as_utc(row.started_at),
        completed_at=_as_utc(row.completed_at),
        created_at=_as_utc(row.created_at) or _now_utc(),
        updated_at=_as_utc(row.updated_at) or _now_utc(),
    )


def _sync_workflow_from_state(row: WorkflowRun, state: dict[str, Any]) -> None:
    """Persist safe LangGraph output fields back onto `WorkflowRun`."""
    if state.get("research_report_id"):
        row.research_report_id = uuid.UUID(str(state["research_report_id"]))
    if state.get("planning_session_id"):
        row.planning_session_id = uuid.UUID(str(state["planning_session_id"]))
    if state.get("execution_session_id"):
        row.execution_session_id = uuid.UUID(str(state["execution_session_id"]))
    if state.get("approved_project_id"):
        row.approved_project_id = uuid.UUID(str(state["approved_project_id"]))

    if state.get("current_stage"):
        row.current_stage = str(state["current_stage"])
    if state.get("workflow_status"):
        row.workflow_status = WorkflowStatus(str(state["workflow_status"]))

    if "human_approval_required" in state:
        row.human_approval_required = bool(state["human_approval_required"])
    if "approval_decision" in state:
        row.approval_decision = state["approval_decision"]
    if "rejection_reason" in state:
        row.rejection_reason = state["rejection_reason"]
    if "cancel_requested" in state:
        row.cancel_requested = bool(state["cancel_requested"])
    if "retry_count" in state:
        row.retry_count = int(state["retry_count"])

    if "research_summary" in state and state["research_summary"] is not None:
        row.research_summary_json = state["research_summary"]
    if "plan_summary" in state and state["plan_summary"] is not None:
        row.plan_summary_json = state["plan_summary"]
    if "execution_summary" in state and state["execution_summary"] is not None:
        safe_exec = redact_sensitive_data(state["execution_summary"])
        row.execution_summary_json = safe_exec if isinstance(safe_exec, dict) else {}
    if "messages" in state:
        safe_msgs = redact_sensitive_data(list(state["messages"] or []))
        row.messages_json = safe_msgs if isinstance(safe_msgs, list) else []
    if "errors" in state:
        row.errors_json = [redact_sensitive_text(str(err)) for err in (state["errors"] or [])]
    if "stage_history" in state:
        safe_hist = redact_sensitive_data(list(state["stage_history"] or []))
        row.stage_history_json = safe_hist if isinstance(safe_hist, list) else []
    if "final_result" in state and state["final_result"] is not None:
        safe_final = redact_sensitive_data(dict(state["final_result"]))
        row.final_result_json = safe_final if isinstance(safe_final, dict) else {}

    if row.workflow_status in (*_TERMINAL_WORKFLOW_STATUSES, WorkflowStatus.FAILED):
        row.completed_at = _now_utc()
    else:
        row.completed_at = None


def _record_workflow_completion_memory(
    db: Session,
    *,
    owner_id: uuid.UUID,
    row: WorkflowRun,
    state: dict[str, Any],
) -> None:
    """Persist a concise secret-free workflow outcome memory on COMPLETED workflows."""
    if row.workflow_status != WorkflowStatus.COMPLETED:
        return
    if not bool(state.get("save_workflow_memory", True)):
        return
    research_title = (row.research_summary_json or {}).get("report_title") or "N/A"
    plan_title = (row.plan_summary_json or {}).get("plan_title") or "N/A"
    exec_status = (row.execution_summary_json or {}).get("status") or "SUCCEEDED"
    project_id = row.approved_project_id
    if state.get("project_id") and project_id is None:
        try:
            project_id = uuid.UUID(str(state["project_id"]))
        except ValueError:
            project_id = None
    content = (
        f"Completed workflow for goal: {row.original_goal}. "
        f"Research: {research_title}. Plan: {plan_title}. Execution: {exec_status}."
    )
    try:
        memory_service.create_memory(
            db,
            owner_id=owner_id,
            payload=AgentMemoryCreate(
                title=f"Workflow Outcome: {row.original_goal[:140]}",
                content=content,
                scope=MemoryScope.WORKFLOW,
                category="workflow_outcome",
                project_id=project_id,
                source_type="workflow",
                source_id=str(row.id),
                tags=["workflow", "completed"],
            ),
        )
    except (MemoryValidationError, Exception) as exc:
        logger.debug(
            "Skipped workflow completion memory capture (%s): %s",
            type(exc).__name__,
            redact_sensitive_text(str(exc)),
        )


def _extract_pending_tool_items(orchestrator: Any, workflow_id: uuid.UUID) -> list[dict[str, Any]]:
    snap = (
        orchestrator._graph.get_state(orchestrator._thread_config(str(workflow_id)))
        if hasattr(orchestrator, "_graph")
        else None
    )
    return list((getattr(snap, "values", None) or {}).get("pending_tool_executions") or [])


def _sync_workflow_gate_approval_request(
    db: Session,
    *,
    row: WorkflowRun,
    orchestrator: Any,
    commit: bool = False,
) -> None:
    """Create or reuse canonical ApprovalRequest matching active LangGraph interrupt gate."""
    if row.workflow_status != WorkflowStatus.AWAITING_APPROVAL:
        return

    if row.current_stage == "TOOL_APPROVAL":
        pending_items = _extract_pending_tool_items(orchestrator, row.id)
        tool_hash = _compute_tool_approval_hash(
            workflow_id=row.id,
            owner_id=row.owner_id,
            granted_permissions=list(row.granted_permissions_json or []),
            pending_items=pending_items,
        )
        tool_specs = [
            {
                "tool_name": item.get("tool_id"),
                "permission_level": item.get("permission_level"),
                "requires_approval": bool(item.get("requires_approval")),
                "tool_arguments": dict(item.get("arguments") or {}),
            }
            for item in pending_items
        ]
        ApprovalService.ensure_pending_request_for_entity(
            db,
            owner_id=row.owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_TOOL,
            entity_id=row.id,
            workflow_run_id=row.id,
            requested_by_agent="orchestration",
            action_spec_hash=tool_hash,
            redacted_payload={
                "workflow_id": str(row.id),
                "stage": "TOOL_APPROVAL",
                "tool_ids": [str(item.get("tool_id") or "") for item in pending_items],
            },
            task_specs=tool_specs,
            granted_permissions=list(row.granted_permissions_json or []),
            task_count=len(pending_items),
            requires_approval_hint=True,
            commit=commit,
        )
        return

    current_overrides = _decrypt_task_overrides(row)
    wf_hash = _compute_workflow_spec_hash(
        workflow_id=row.id,
        owner_id=row.owner_id,
        planning_session_id=row.planning_session_id,
        granted_permissions=list(row.granted_permissions_json or []),
        task_overrides=current_overrides,
    )
    task_count = int((row.plan_summary_json or {}).get("task_count") or len(current_overrides) or 1)
    ApprovalService.ensure_pending_request_for_entity(
        db,
        owner_id=row.owner_id,
        entity_type=ApprovalEntityType.WORKFLOW_PLAN,
        entity_id=row.id,
        workflow_run_id=row.id,
        requested_by_agent="orchestration",
        action_spec_hash=wf_hash,
        redacted_payload={
            "workflow_id": str(row.id),
            "stage": row.current_stage,
            "planning_session_id": str(row.planning_session_id) if row.planning_session_id else None,
            "task_count": task_count,
        },
        task_specs=current_overrides,
        granted_permissions=list(row.granted_permissions_json or []),
        task_count=task_count,
        requires_approval_hint=True,
        commit=commit,
    )


def start_workflow(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowStartRequest,
    services: Any | None = None,
) -> WorkflowRunRead:
    """Create a persistent WorkflowRun and execute LangGraph until completion or HITL pause."""
    normalized_goal = payload.goal.strip()
    existing_active = db.scalar(
        select(WorkflowRun.id).where(
            WorkflowRun.owner_id == owner_id,
            WorkflowRun.original_goal == normalized_goal,
            WorkflowRun.workflow_status.in_(_ACTIVE_WORKFLOW_STATUSES),
        )
    )
    if existing_active is not None:
        raise ConflictError(
            f"An active workflow ('{existing_active}') for this goal is already running or awaiting approval."
        )

    granted_perms = list(dict.fromkeys(payload.granted_permissions))
    overrides_dump = [ov.model_dump(mode="json") for ov in payload.task_overrides]
    workflow_id = uuid.uuid4()
    encrypted_overrides = _encrypt_task_overrides(workflow_id, overrides_dump)
    redacted_overrides = _redact_task_overrides_list(overrides_dump)
    orchestrator = _build_orchestrator(db, services=services)

    workflow = WorkflowRun(
        id=workflow_id,
        owner_id=owner_id,
        original_goal=normalized_goal,
        constraints=payload.constraints,
        preferred_tech_stack=payload.preferred_tech_stack,
        max_tasks=payload.max_tasks,
        granted_permissions_json=granted_perms,
        task_overrides_json=redacted_overrides,
        encrypted_task_overrides=encrypted_overrides,
        current_stage="INPUT_VALIDATION",
        workflow_status=WorkflowStatus.PENDING,
        human_approval_required=True,
        retry_count=0,
        max_retries=payload.max_retries,
        started_at=_now_utc(),
    )

    try:
        db.add(workflow)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to create workflow run: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to initialize orchestration workflow.") from exc

    initial_state: OrchestrationState = {
        "workflow_id": str(workflow.id),
        "user_id": str(owner_id),
        "original_goal": normalized_goal,
        "constraints": payload.constraints,
        "preferred_tech_stack": payload.preferred_tech_stack,
        "max_tasks": payload.max_tasks,
        "project_id": str(payload.project_id) if payload.project_id else None,
        "use_rag": payload.use_rag,
        "use_web_search": payload.use_web_search,
        "save_workflow_memory": payload.save_workflow_memory,
        "tool_requests": [req.model_dump(mode="json") for req in payload.tool_requests],
        "granted_permissions": granted_perms,
        "task_overrides": overrides_dump,
        "retry_count": 0,
        "max_retries": payload.max_retries,
        "human_approval_required": True,
        "cancel_requested": False,
        "messages": [],
        "stage_history": [],
        "errors": [],
    }

    try:
        final_state = orchestrator.start(initial_state)
        refreshed_row = _get_owned_workflow_or_raise(db, workflow.id, owner_id)
        _sync_workflow_from_state(refreshed_row, final_state)
        _sync_workflow_gate_approval_request(
            db,
            row=refreshed_row,
            orchestrator=orchestrator,
            commit=False,
        )
        db.commit()
    except WorkflowEncryptionKeyError as exc:
        db.rollback()
        raise WorkflowSecurityConfigurationError(str(exc)) from exc
    except WorkflowSecretIntegrityError as exc:
        db.rollback()
        raise WorkflowIntegrityError(str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to persist workflow state %s: %s", workflow.id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to persist workflow state.") from exc

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow.id, owner_id))


def list_workflows(
    db: Session,
    *,
    owner_id: uuid.UUID,
    status_filter: WorkflowStatus | None = None,
    limit: int = 20,
    offset: int = 0,
) -> WorkflowListResponse:
    """List paginated WorkflowRuns owned by `owner_id`."""
    filters = [WorkflowRun.owner_id == owner_id]
    if status_filter is not None:
        filters.append(WorkflowRun.workflow_status == status_filter)

    total = db.scalar(select(func.count(WorkflowRun.id)).where(*filters)) or 0
    rows = list(
        db.scalars(
            select(WorkflowRun)
            .where(*filters)
            .order_by(WorkflowRun.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    items = [
        WorkflowRunSummary(
            id=r.id,
            owner_id=r.owner_id,
            original_goal=r.original_goal,
            current_stage=r.current_stage,
            workflow_status=r.workflow_status,
            research_report_id=r.research_report_id,
            planning_session_id=r.planning_session_id,
            execution_session_id=r.execution_session_id,
            approved_project_id=r.approved_project_id,
            human_approval_required=r.human_approval_required,
            approval_decision=r.approval_decision,
            retry_count=r.retry_count,
            max_retries=r.max_retries,
            started_at=_as_utc(r.started_at),
            completed_at=_as_utc(r.completed_at),
            created_at=_as_utc(r.created_at) or _now_utc(),
            updated_at=_as_utc(r.updated_at) or _now_utc(),
        )
        for r in rows
    ]
    return WorkflowListResponse(items=items, total=int(total), limit=limit, offset=offset)


def get_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> WorkflowRunRead:
    """Retrieve full details for an owned WorkflowRun."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    return _serialize_workflow(row)


def approve_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowApproveRequest | None = None,
    services: Any | None = None,
    decision_comment: str | None = None,
) -> WorkflowRunRead:
    """Approve a paused workflow (either restricted external tools OR draft execution plan)."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    if row.workflow_status != WorkflowStatus.AWAITING_APPROVAL:
        raise ConflictError(
            f"Workflow '{workflow_id}' cannot be approved in status '{row.workflow_status.value}'."
        )

    # Phase 9/10: If paused at TOOL_APPROVAL (before Research/Planner), bind hash & verify central request!
    if row.current_stage == "TOOL_APPROVAL":
        orchestrator = _build_orchestrator(db, services=services)
        now_utc = _now_utc()
        try:
            pending_items = _extract_pending_tool_items(orchestrator, workflow_id)
            expected_tool_hash = _compute_tool_approval_hash(
                workflow_id=workflow_id,
                owner_id=owner_id,
                granted_permissions=list(row.granted_permissions_json or []),
                pending_items=pending_items,
            )
            tool_req = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.WORKFLOW_TOOL,
                entity_id=row.id,
            )
            if tool_req is None:
                tool_req = ApprovalService.ensure_pending_request_for_entity(
                    db,
                    owner_id=owner_id,
                    entity_type=ApprovalEntityType.WORKFLOW_TOOL,
                    entity_id=row.id,
                    workflow_run_id=row.id,
                    requested_by_agent="orchestration",
                    action_spec_hash=expected_tool_hash,
                    granted_permissions=list(row.granted_permissions_json or []),
                    task_count=len(pending_items),
                    requires_approval_hint=True,
                    now=now_utc,
                    commit=False,
                )
            elif tool_req.status == ApprovalStatus.PENDING and tool_req.expires_at is not None:
                exp = _as_utc(tool_req.expires_at)
                if exp is not None and now_utc >= exp:
                    ApprovalService.expire_overdue_requests(
                        db, owner_id=owner_id, now=now_utc, commit=True
                    )
                    raise ConflictError(
                        f"Workflow '{workflow_id}' tool approval request has expired."
                    )

            if tool_req.status == ApprovalStatus.APPROVED:
                ApprovalService.consume_approved_request(
                    db,
                    request_id=tool_req.id,
                    owner_id=owner_id,
                    expected_action_spec_hash=expected_tool_hash,
                    now=now_utc,
                    commit=False,
                )
            else:
                ApprovalService.approve_request(
                    db,
                    request_id=tool_req.id,
                    owner_id=owner_id,
                    comment=decision_comment or "Approved workflow external tool execution gate.",
                    expected_action_spec_hash=expected_tool_hash,
                    mark_consumed=True,
                    now=now_utc,
                    commit=False,
                )

            claim_id = uuid.uuid4().hex
            claim_expires_at = now_utc + timedelta(seconds=DEFAULT_WORKFLOW_CLAIM_LEASE_SECONDS)
            claim_result = db.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == workflow_id,
                    WorkflowRun.owner_id == owner_id,
                    WorkflowRun.workflow_status == WorkflowStatus.AWAITING_APPROVAL,
                    WorkflowRun.claim_id.is_(None),
                )
                .values(
                    workflow_status=WorkflowStatus.RUNNING,
                    claim_id=claim_id,
                    claim_acquired_at=now_utc,
                    claim_expires_at=claim_expires_at,
                    tool_approval_hash=expected_tool_hash,
                    approved_at=now_utc,
                    approved_by_user_id=owner_id,
                    updated_at=now_utc,
                )
                .execution_options(synchronize_session=False)
            )
            if claim_result.rowcount != 1:
                db.rollback()
                raise ConflictError(
                    f"Workflow '{workflow_id}' was already claimed or modified concurrently."
                )
            db.commit()
        except (ConflictError, ForbiddenError, WorkflowIntegrityError):
            db.rollback()
            raise
        except WorkflowEncryptionKeyError as exc:
            db.rollback()
            raise WorkflowSecurityConfigurationError(str(exc)) from exc
        except WorkflowSecretIntegrityError as exc:
            db.rollback()
            raise WorkflowIntegrityError(str(exc)) from exc
        except SQLAlchemyError as exc:
            db.rollback()
            logger.warning("Failed claiming workflow tool gate %s: %s", workflow_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to claim workflow tool approval.") from exc

        try:
            final_state = orchestrator.resume_from_approval(
                str(workflow_id),
                decision="approved",
            )
            row = _fence_and_release_workflow_claim(
                db,
                workflow_id=workflow_id,
                owner_id=owner_id,
                claim_id=claim_id,
            )
            _sync_workflow_from_state(row, final_state)
            _sync_workflow_gate_approval_request(
                db,
                row=row,
                orchestrator=orchestrator,
                commit=False,
            )
            db.commit()
        except Exception as exc:
            _handle_post_claim_execution_exception(
                db,
                workflow_id=workflow_id,
                owner_id=owner_id,
                active_claim_id=claim_id,
                orchestrator=orchestrator,
                failure_prefix="Workflow tool resume failed after approval consumption",
                exc=exc,
            )
        return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))

    if row.planning_session_id is None:
        raise ConflictError(
            f"Workflow '{workflow_id}' cannot be approved without a draft planning session."
        )

    now_utc = _now_utc()
    wf_plan_req = ApprovalService.find_latest_request_for_entity(
        db,
        owner_id=owner_id,
        entity_type=ApprovalEntityType.WORKFLOW_PLAN,
        entity_id=row.id,
    )
    if wf_plan_req is not None:
        if wf_plan_req.status == ApprovalStatus.PENDING and wf_plan_req.expires_at is not None:
            exp = _as_utc(wf_plan_req.expires_at)
            if exp is not None and now_utc >= exp:
                ApprovalService.expire_overdue_requests(
                    db, owner_id=owner_id, now=now_utc, commit=True
                )
                raise ConflictError(
                    f"Workflow '{workflow_id}' approval request has expired."
                )
        elif wf_plan_req.status in (ApprovalStatus.EXPIRED, ApprovalStatus.REJECTED):
            raise ConflictError(
                f"Workflow '{workflow_id}' approval request is '{wf_plan_req.status.value}' and cannot approve execution."
            )
        elif wf_plan_req.status == ApprovalStatus.APPROVED and wf_plan_req.consumed_at is not None:
            raise ConflictError(
                f"Workflow '{workflow_id}' approval request has already been consumed."
            )

    existing_plan = db.get(PlanningSession, row.planning_session_id)
    if (
        row.approved_project_id is not None
        and existing_plan is not None
        and existing_plan.status.value == "APPROVED"
    ):
        approved_project_id = row.approved_project_id
        project_name = str((row.plan_summary_json or {}).get("project_name") or existing_plan.plan_title)
        plan_title = str((row.plan_summary_json or {}).get("plan_title") or existing_plan.plan_title)
        task_count = int((row.plan_summary_json or {}).get("task_count") or 0)
        plan_status_val = existing_plan.status.value
    else:
        plan_approve_payload = (
            PlanApproveRequest(
                project_name=payload.project_name,
                project_description=payload.project_description,
                tasks=payload.tasks,
            )
            if payload
            else None
        )
        approved_res = planner_service.approve_planning_session(
            db,
            row.planning_session_id,
            owner_id=owner_id,
            payload=plan_approve_payload,
            commit=False,
        )
        approved_project_id = approved_res.project_id
        project_name = approved_res.project_name
        plan_title = approved_res.plan.plan_title
        task_count = approved_res.created_task_count
        plan_status_val = approved_res.plan.status.value

    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    current_overrides = _decrypt_task_overrides(row)
    wf_spec_hash = _compute_workflow_spec_hash(
        workflow_id=row.id,
        owner_id=owner_id,
        planning_session_id=row.planning_session_id,
        granted_permissions=list(row.granted_permissions_json or []),
        task_overrides=current_overrides,
    )

    try:
        if wf_plan_req is None:
            wf_plan_req = ApprovalService.ensure_pending_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.WORKFLOW_PLAN,
                entity_id=row.id,
                workflow_run_id=row.id,
                requested_by_agent="orchestration",
                action_spec_hash=wf_spec_hash,
                task_specs=current_overrides,
                granted_permissions=list(row.granted_permissions_json or []),
                task_count=task_count,
                requires_approval_hint=True,
                now=now_utc,
                commit=False,
            )
        if wf_plan_req.status == ApprovalStatus.APPROVED:
            ApprovalService.validate_approved_request_for_execution(
                db,
                request_id=wf_plan_req.id,
                owner_id=owner_id,
                expected_action_spec_hash=wf_spec_hash,
                now=now_utc,
            )
        else:
            ApprovalService.approve_request(
                db,
                request_id=wf_plan_req.id,
                owner_id=owner_id,
                comment=decision_comment or f"Approved workflow plan '{plan_title}'.",
                expected_action_spec_hash=wf_spec_hash,
                mark_consumed=False,
                now=now_utc,
                commit=False,
            )

        row.workflow_status = WorkflowStatus.APPROVED
        row.approval_decision = "APPROVED"
        row.human_approval_required = False
        row.approved_project_id = approved_project_id
        row.approved_spec_hash = wf_spec_hash
        row.approved_at = now_utc
        row.approved_by_user_id = owner_id
        row.approval_reason = f"Approved workflow plan '{plan_title}'."
        row.plan_summary_json = {
            **(row.plan_summary_json or {}),
            "status": plan_status_val,
            "approved_project_id": str(approved_project_id),
            "project_name": project_name,
            "task_count": task_count,
        }
        now_iso = now_utc.isoformat()
        row.stage_history_json = [
            *(row.stage_history_json or []),
            {
                "stage": "HUMAN_APPROVAL",
                "status": "APPROVED",
                "message": f"Approved plan '{plan_title}' ({task_count} tasks) with cryptographic override binding.",
                "timestamp": now_iso,
            },
        ]
        row.messages_json = [
            *(row.messages_json or []),
            {
                "stage": "HUMAN_APPROVAL",
                "role": "approval",
                "content": f"User approved workflow '{plan_title}'. Ready to resume execution.",
                "timestamp": now_iso,
            },
        ]

        db.commit()
    except (ConflictError, ForbiddenError, WorkflowIntegrityError):
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to record workflow approval %s: %s", workflow_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to approve workflow.") from exc
    except Exception:
        db.rollback()
        raise

    if payload and payload.resume_immediately:
        return resume_workflow(db, workflow_id, owner_id=owner_id, services=services)

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))


def reject_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowRejectRequest | None = None,
    services: Any | None = None,
) -> WorkflowRunRead:
    """Reject a paused workflow and its DRAFT plan, preventing any execution."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    if row.workflow_status not in (WorkflowStatus.AWAITING_APPROVAL, WorkflowStatus.APPROVED):
        raise ConflictError(
            f"Workflow '{workflow_id}' cannot be rejected in status '{row.workflow_status.value}'."
        )
    if row.execution_session_id is not None:
        raise ConflictError("Cannot reject a workflow after execution has started.")

    reason = payload.reason.strip() if payload and payload.reason else None
    orchestrator = _build_orchestrator(db, services=services)
    try:
        # Advance LangGraph interrupt BEFORE opening uncommitted DB writes on SQLite so
        # SQLAlchemyCheckpointSaver's independent session never hits a write lock.
        final_state = orchestrator.resume_from_approval(
            str(workflow_id),
            decision="rejected",
            reason=reason,
        )
        if row.planning_session_id is not None:
            plan_row = db.get(PlanningSession, row.planning_session_id)
            if plan_row is not None and plan_row.status.value == "DRAFT":
                planner_service.reject_planning_session(
                    db,
                    row.planning_session_id,
                    owner_id=owner_id,
                    payload=PlanRejectRequest(reason=reason),
                    commit=False,
                )

        for ent_type in (ApprovalEntityType.WORKFLOW_TOOL, ApprovalEntityType.WORKFLOW_PLAN):
            active_req = ApprovalService.find_latest_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ent_type,
                entity_id=row.id,
            )
            if active_req is not None and active_req.status == ApprovalStatus.PENDING:
                ApprovalService.reject_request(
                    db,
                    request_id=active_req.id,
                    owner_id=owner_id,
                    comment=reason or "Rejected by user during workflow approval.",
                    commit=False,
                )
            elif active_req is not None and active_req.status == ApprovalStatus.APPROVED and active_req.consumed_at is None:
                ApprovalService.invalidate_approvals_for_entity(
                    db,
                    owner_id=owner_id,
                    entity_type=ent_type,
                    entity_id=row.id,
                    reason=reason or "Workflow rejected by user prior to execution.",
                    commit=False,
                )

        row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
        _sync_workflow_from_state(row, final_state)
        row.workflow_status = WorkflowStatus.REJECTED
        row.approval_decision = "REJECTED"
        row.rejection_reason = reason
        row.completed_at = _now_utc()
        db.commit()
    except ConflictError:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to reject workflow %s: %s", workflow_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to reject workflow.") from exc

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))


def resume_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: WorkflowResumeRequest | None = None,
    services: Any | None = None,
) -> WorkflowRunRead:
    """Resume an APPROVED workflow (from LangGraph interrupt) or retry a FAILED execution."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)

    if row.cancel_requested or row.workflow_status == WorkflowStatus.CANCELLED:
        raise ConflictError("Cancelled workflows cannot be resumed.")
    if row.workflow_status == WorkflowStatus.REJECTED or row.approval_decision == "REJECTED":
        raise ConflictError("Rejected workflows cannot be executed or resumed.")
    if row.workflow_status == WorkflowStatus.COMPLETED:
        raise ConflictError("Workflow is already completed.")
    if row.workflow_status == WorkflowStatus.AWAITING_APPROVAL:
        raise ConflictError(
            "Workflow is still awaiting human approval. Approve the draft plan before resuming."
        )

    # Extra defense-in-depth check on underlying persisted PlanningSession
    if row.planning_session_id is not None:
        plan_row = db.get(PlanningSession, row.planning_session_id)
        if plan_row is None or plan_row.status.value != "APPROVED":
            raise ConflictError(
                "Linked planning session is not APPROVED; execution is forbidden."
            )

    stored_overrides = _decrypt_task_overrides(row)
    incoming_overrides = (
        [ov.model_dump(mode="json") for ov in payload.task_overrides]
        if payload and payload.task_overrides is not None
        else None
    )
    effective_overrides = (
        incoming_overrides if incoming_overrides is not None else stored_overrides
    )

    orchestrator = _build_orchestrator(db, services=services)

    if row.workflow_status == WorkflowStatus.RUNNING:
        return _recover_stale_running_workflow(
            db,
            row=row,
            owner_id=owner_id,
            orchestrator=orchestrator,
        )

    if row.workflow_status == WorkflowStatus.APPROVED:
        if row.approval_decision != "APPROVED" or not row.approved_spec_hash:
            raise ConflictError(
                "Workflow is missing a valid human approval binding and must be re-approved."
            )
        expected_hash = _compute_workflow_spec_hash(
            workflow_id=row.id,
            owner_id=owner_id,
            planning_session_id=row.planning_session_id,
            granted_permissions=list(row.granted_permissions_json or []),
            task_overrides=effective_overrides,
        )
        if not hmac.compare_digest(row.approved_spec_hash, expected_hash):
            # Overrides changed tool, permission level, or arguments after approval -> invalidate!
            now_utc = _now_utc()
            now_iso = now_utc.isoformat()
            ApprovalService.invalidate_approvals_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.WORKFLOW_PLAN,
                entity_id=row.id,
                reason="Workflow task overrides changed after approval; re-approval required.",
                now=now_utc,
                commit=False,
            )
            row.workflow_status = WorkflowStatus.AWAITING_APPROVAL
            row.human_approval_required = True
            row.approval_decision = None
            row.approved_spec_hash = None
            row.current_stage = "HUMAN_APPROVAL"
            row.encrypted_task_overrides = _encrypt_task_overrides(row.id, effective_overrides)
            row.task_overrides_json = _redact_task_overrides_list(effective_overrides)
            row.stage_history_json = [
                *(row.stage_history_json or []),
                {
                    "stage": "HUMAN_APPROVAL",
                    "status": "REAPPROVAL_REQUIRED",
                    "message": "Workflow overrides changed after approval; fresh owner approval is required.",
                    "timestamp": now_iso,
                },
            ]
            row.messages_json = [
                *(row.messages_json or []),
                {
                    "stage": "HUMAN_APPROVAL",
                    "role": "approval",
                    "content": "Previous approval invalidated due to changed task overrides. Re-approve before resuming.",
                    "timestamp": now_iso,
                },
            ]
            _sync_workflow_gate_approval_request(
                db,
                row=row,
                orchestrator=orchestrator,
                commit=False,
            )
            try:
                db.commit()
            except SQLAlchemyError as exc:
                db.rollback()
                logger.warning("Failed invalidating workflow approval %s: %s", workflow_id, type(exc).__name__)
                raise ServiceDatabaseError("Unable to update workflow approval state.") from exc
            return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))

        wf_plan_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_PLAN,
            entity_id=row.id,
        )
        if wf_plan_req is None:
            raise ConflictError(
                f"Workflow '{workflow_id}' is missing a canonical approval request and cannot execute."
            )

        now_utc = _now_utc()
        claim_id = uuid.uuid4().hex
        claim_expires_at = now_utc + timedelta(seconds=DEFAULT_WORKFLOW_CLAIM_LEASE_SECONDS)
        try:
            ApprovalService.consume_approved_request(
                db,
                request_id=wf_plan_req.id,
                owner_id=owner_id,
                expected_action_spec_hash=expected_hash,
                now=now_utc,
                commit=False,
            )
            claim_result = db.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == row.id,
                    WorkflowRun.owner_id == owner_id,
                    WorkflowRun.workflow_status == WorkflowStatus.APPROVED,
                    WorkflowRun.claim_id.is_(None),
                )
                .values(
                    workflow_status=WorkflowStatus.RUNNING,
                    claim_id=claim_id,
                    claim_acquired_at=now_utc,
                    claim_expires_at=claim_expires_at,
                    updated_at=now_utc,
                )
                .execution_options(synchronize_session=False)
            )
            if claim_result.rowcount != 1:
                db.rollback()
                raise ConflictError(
                    f"Workflow '{workflow_id}' was already claimed or modified concurrently."
                )
            db.commit()
        except (ConflictError, ForbiddenError):
            db.rollback()
            raise
        except SQLAlchemyError as exc:
            db.rollback()
            logger.warning("Failed claiming workflow %s: %s", workflow_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to claim workflow approval before execution.") from exc
        except Exception:
            db.rollback()
            raise

        try:
            if row.execution_session_id is not None:
                final_state = orchestrator.retry_execution(
                    str(workflow_id),
                    task_overrides=effective_overrides,
                )
            else:
                final_state = orchestrator.resume_from_approval(
                    str(workflow_id),
                    decision="approved",
                    task_overrides=effective_overrides,
                )
            row = _fence_and_release_workflow_claim(
                db,
                workflow_id=workflow_id,
                owner_id=owner_id,
                claim_id=claim_id,
            )
            _sync_workflow_from_state(row, final_state)
            _sync_workflow_gate_approval_request(
                db,
                row=row,
                orchestrator=orchestrator,
                commit=False,
            )
            db.commit()
            _record_workflow_completion_memory(db, owner_id=owner_id, row=row, state=final_state)
        except Exception as exc:
            _handle_post_claim_execution_exception(
                db,
                workflow_id=workflow_id,
                owner_id=owner_id,
                active_claim_id=claim_id,
                orchestrator=orchestrator,
                failure_prefix="Workflow resume failed after approval consumption",
                exc=exc,
            )
        return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))

    if row.workflow_status == WorkflowStatus.FAILED and row.execution_session_id is not None:
        if row.retry_count >= row.max_retries:
            raise ConflictError(
                f"Maximum workflow execution retries exceeded ({row.retry_count}/{row.max_retries})."
            )
        override_hash = _compute_workflow_spec_hash(
            workflow_id=row.id,
            owner_id=owner_id,
            planning_session_id=row.planning_session_id,
            granted_permissions=list(row.granted_permissions_json or []),
            task_overrides=effective_overrides,
        )
        hash_matches = bool(
            row.approved_spec_hash and hmac.compare_digest(row.approved_spec_hash, override_hash)
        )
        requires_restricted = _workflow_overrides_require_restricted_approval(
            effective_overrides, owner_id=owner_id
        )
        latest_wf_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.WORKFLOW_PLAN,
            entity_id=row.id,
        )
        approval_consumed_or_missing = (
            latest_wf_req is None
            or latest_wf_req.status != ApprovalStatus.APPROVED
            or latest_wf_req.consumed_at is not None
        )
        if requires_restricted and (not hash_matches or approval_consumed_or_missing):
            # Escalating, altering, or retrying restricted WRITE/DESTRUCTIVE overrides after failure
            # requires fresh human approval so a consumed approval is never replayed.
            now_utc = _now_utc()
            now_iso = now_utc.isoformat()
            ApprovalService.invalidate_approvals_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.WORKFLOW_PLAN,
                entity_id=row.id,
                reason="Restricted workflow retry requires fresh human approval.",
                now=now_utc,
                commit=False,
            )
            row.workflow_status = WorkflowStatus.AWAITING_APPROVAL
            row.human_approval_required = True
            row.approval_decision = None
            row.approved_spec_hash = None
            row.current_stage = "HUMAN_APPROVAL"
            row.encrypted_task_overrides = _encrypt_task_overrides(row.id, effective_overrides)
            row.task_overrides_json = _redact_task_overrides_list(effective_overrides)
            row.stage_history_json = [
                *(row.stage_history_json or []),
                {
                    "stage": "HUMAN_APPROVAL",
                    "status": "REAPPROVAL_REQUIRED",
                    "message": "Restricted overrides during workflow retry require fresh human approval.",
                    "timestamp": now_iso,
                },
            ]
            _sync_workflow_gate_approval_request(
                db,
                row=row,
                orchestrator=orchestrator,
                commit=False,
            )
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=ReliabilityComponent.WORKFLOW,
                operation="retry_workflow",
                entity_id=row.id,
                status="AWAITING_APPROVAL",
                error_code="APPROVAL_REPLAY_BLOCKED" if hash_matches else "REAPPROVAL_REQUIRED",
                failure_category=FailureCategory.APPROVAL,
                commit=False,
            )
            try:
                db.commit()
            except SQLAlchemyError as exc:
                db.rollback()
                logger.warning("Failed requiring workflow reapproval %s: %s", workflow_id, type(exc).__name__)
                raise ServiceDatabaseError("Unable to persist workflow re-approval state.") from exc
            return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))

        if incoming_overrides is not None:
            row.encrypted_task_overrides = _encrypt_task_overrides(row.id, effective_overrides)
            row.task_overrides_json = _redact_task_overrides_list(effective_overrides)

        now_utc = _now_utc()
        retry_claim_id = uuid.uuid4().hex
        retry_expires_at = now_utc + timedelta(seconds=DEFAULT_WORKFLOW_CLAIM_LEASE_SECONDS)
        claim_values: dict[str, Any] = {
            "workflow_status": WorkflowStatus.RUNNING,
            "claim_id": retry_claim_id,
            "claim_acquired_at": now_utc,
            "claim_expires_at": retry_expires_at,
            "updated_at": now_utc,
        }
        if not hash_matches and not requires_restricted:
            claim_values["approved_spec_hash"] = None
        try:
            claim_result = db.execute(
                update(WorkflowRun)
                .where(
                    WorkflowRun.id == row.id,
                    WorkflowRun.owner_id == owner_id,
                    WorkflowRun.workflow_status == WorkflowStatus.FAILED,
                    or_(
                        WorkflowRun.claim_id.is_(None),
                        WorkflowRun.claim_expires_at <= now_utc,
                    ),
                )
                .values(**claim_values)
                .execution_options(synchronize_session=False)
            )
            if claim_result.rowcount != 1:
                db.rollback()
                record_event_with_factory(
                    get_session_factory(),
                    owner_id=owner_id,
                    component=ReliabilityComponent.WORKFLOW,
                    operation="retry_workflow",
                    entity_id=row.id,
                    status="CONFLICT",
                    error_code="WORKFLOW_RETRY_CONFLICT",
                    failure_category=FailureCategory.INTERNAL,
                    metadata={"workflow_status": row.workflow_status.value},
                )
                raise ConflictError(
                    f"Workflow '{workflow_id}' failed retry was already claimed concurrently."
                )
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=ReliabilityComponent.WORKFLOW,
                operation="retry_workflow",
                entity_id=row.id,
                status="CLAIMED",
                retry_attempt=int(row.retry_count or 0) + 1,
                metadata={"claim_id": retry_claim_id},
                commit=False,
            )
            db.commit()
        except ConflictError:
            raise
        except SQLAlchemyError as exc:
            db.rollback()
            logger.warning("Failed claiming workflow retry %s: %s", workflow_id, type(exc).__name__)
            raise ServiceDatabaseError("Unable to claim workflow retry lease.") from exc

        retry_started_at = _now_utc()
        try:
            final_state = orchestrator.retry_execution(
                str(workflow_id),
                task_overrides=effective_overrides,
            )
            row = _fence_and_release_workflow_claim(
                db,
                workflow_id=workflow_id,
                owner_id=owner_id,
                claim_id=retry_claim_id,
            )
            _sync_workflow_from_state(row, final_state)
            _sync_workflow_gate_approval_request(
                db,
                row=row,
                orchestrator=orchestrator,
                commit=False,
            )
            retry_duration_ms = round(
                max(0.0, (_now_utc() - retry_started_at).total_seconds() * 1000.0),
                3,
            )
            record_reliability_event(
                db,
                owner_id=owner_id,
                component=ReliabilityComponent.WORKFLOW,
                operation="retry_workflow",
                entity_id=row.id,
                status=row.workflow_status.value,
                retry_attempt=int(row.retry_count or 0),
                duration_ms=retry_duration_ms,
                error_code=None
                if row.workflow_status == WorkflowStatus.COMPLETED
                else row.workflow_status.value,
                failure_category=FailureCategory.NONE
                if row.workflow_status == WorkflowStatus.COMPLETED
                else None,
                commit=False,
            )
            db.commit()
            _record_workflow_completion_memory(db, owner_id=owner_id, row=row, state=final_state)
        except Exception as exc:
            _handle_post_claim_execution_exception(
                db,
                workflow_id=workflow_id,
                owner_id=owner_id,
                active_claim_id=retry_claim_id,
                orchestrator=orchestrator,
                failure_prefix="Workflow retry failed",
                exc=exc,
            )
        return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))

    raise ConflictError(
        f"Workflow '{workflow_id}' in status '{row.workflow_status.value}' cannot be resumed."
    )


def cancel_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> WorkflowRunRead:
    """Safely cancel an active, awaiting-approval, or approved pre-completion workflow."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    if row.workflow_status in _TERMINAL_WORKFLOW_STATUSES:
        raise ConflictError(
            f"Workflow '{workflow_id}' cannot be cancelled in '{row.workflow_status.value}' status."
        )

    if row.execution_session_id is not None:
        exec_row = db.get(ExecutionSession, row.execution_session_id)
        if exec_row is not None and exec_row.status.value in (
            "QUEUED",
            "RUNNING",
            "AWAITING_APPROVAL",
        ):
            execution_service.cancel_execution(
                db,
                row.execution_session_id,
                owner_id=owner_id,
            )
            row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)

    now_iso = _now_utc().isoformat()
    row.cancel_requested = True
    row.workflow_status = WorkflowStatus.CANCELLED
    row.claim_id = None
    row.claim_acquired_at = None
    row.claim_expires_at = None
    row.human_approval_required = False
    row.completed_at = _now_utc()
    row.stage_history_json = [
        *(row.stage_history_json or []),
        {
            "stage": row.current_stage,
            "status": "CANCELLED",
            "message": "Workflow cancelled safely by authenticated owner.",
            "timestamp": now_iso,
        },
    ]
    row.messages_json = [
        *(row.messages_json or []),
        {
            "stage": row.current_stage,
            "role": "system",
            "content": "Workflow cancelled by owner.",
            "timestamp": now_iso,
        },
    ]
    row.final_result_json = {
        "workflow_id": str(row.id),
        "status": "CANCELLED",
        "research_report_id": str(row.research_report_id) if row.research_report_id else None,
        "planning_session_id": str(row.planning_session_id) if row.planning_session_id else None,
        "approved_project_id": str(row.approved_project_id) if row.approved_project_id else None,
        "execution_session_id": (
            str(row.execution_session_id) if row.execution_session_id else None
        ),
        "errors": list(row.errors_json or []),
    }

    try:
        for ent_type in (ApprovalEntityType.WORKFLOW_TOOL, ApprovalEntityType.WORKFLOW_PLAN):
            ApprovalService.invalidate_approvals_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ent_type,
                entity_id=row.id,
                reason="Workflow cancelled safely by authenticated owner.",
                commit=False,
            )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to cancel workflow %s: %s", workflow_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to cancel workflow.") from exc

    return _serialize_workflow(_get_owned_workflow_or_raise(db, workflow_id, owner_id))


def _ensure_workflow_deletable(row: WorkflowRun) -> None:
    """Block deletion while a workflow is active, awaiting approval, or still cancelling."""
    if row.workflow_status == WorkflowStatus.AWAITING_APPROVAL:
        raise ConflictError(
            "Cannot delete workflow while it is awaiting human approval."
        )
    if row.cancel_requested and row.workflow_status != WorkflowStatus.CANCELLED:
        raise ConflictError(
            "Cannot delete workflow while cancellation is still being processed."
        )
    if row.workflow_status not in _DELETABLE_WORKFLOW_STATUSES:
        raise ConflictError(
            f"Only terminal workflows (COMPLETED, FAILED, REJECTED, CANCELLED) can be deleted (current status: {row.workflow_status.value})."
        )


def _delete_workflows_in_transaction(
    db: Session,
    workflow_ids: list[uuid.UUID],
    *,
    error_message: str,
) -> int:
    """Delete WorkflowCheckpoint rows (checkpoints + pending writes) and WorkflowRun rows atomically.

    Never deletes Projects, Tasks, ResearchReports, PlanningSessions, ExecutionSessions, or Users.
    """
    if not workflow_ids:
        return 0

    thread_ids = [str(wid) for wid in workflow_ids]
    try:
        db.execute(
            delete(WorkflowCheckpoint).where(
                or_(
                    WorkflowCheckpoint.workflow_id.in_(workflow_ids),
                    WorkflowCheckpoint.thread_id.in_(thread_ids),
                )
            )
        )
        result = db.execute(
            delete(WorkflowRun).where(WorkflowRun.id.in_(workflow_ids))
        )
        db.commit()
        return int(result.rowcount or len(workflow_ids))
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete workflows: %s", type(exc).__name__)
        raise ServiceDatabaseError(error_message) from exc


def delete_workflow(
    db: Session,
    workflow_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete one owned terminal WorkflowRun and its LangGraph checkpoints/pending writes."""
    row = _get_owned_workflow_or_raise(db, workflow_id, owner_id)
    _ensure_workflow_deletable(row)
    _delete_workflows_in_transaction(
        db,
        [row.id],
        error_message="Unable to delete orchestration workflow.",
    )


def clear_workflow_history(
    db: Session,
    *,
    owner_id: uuid.UUID,
) -> WorkflowHistoryClearResponse:
    """Delete all eligible terminal workflows owned by `owner_id`, preserving active & awaiting ones."""
    eligible_ids = list(
        db.scalars(
            select(WorkflowRun.id).where(
                WorkflowRun.owner_id == owner_id,
                WorkflowRun.workflow_status.in_(_DELETABLE_WORKFLOW_STATUSES),
            )
        ).all()
    )
    skipped_active = int(
        db.scalar(
            select(func.count(WorkflowRun.id)).where(
                WorkflowRun.owner_id == owner_id,
                WorkflowRun.workflow_status.notin_(_DELETABLE_WORKFLOW_STATUSES),
            )
        )
        or 0
    )

    deleted_count = _delete_workflows_in_transaction(
        db,
        eligible_ids,
        error_message="Unable to clear workflow history.",
    )
    if deleted_count > 0:
        detail = f"Cleared {deleted_count} completed/terminal workflow record(s)."
        if skipped_active > 0:
            detail += f" Skipped {skipped_active} active or awaiting-approval workflow(s)."
    else:
        detail = (
            "No eligible terminal workflows to clear."
            if skipped_active > 0
            else "Workflow history is already empty."
        )

    return WorkflowHistoryClearResponse(
        deleted_count=deleted_count,
        skipped_active_count=skipped_active,
        detail=detail,
    )
