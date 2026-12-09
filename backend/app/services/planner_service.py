"""Persistence, validation, history, and transactional approval services for Planner."""

from datetime import datetime, timezone
import logging
from pathlib import Path
import sys
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, selectinload

# Ensure repository root (`ai_engine/`) is importable regardless of working directory.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from ai_engine.memory import format_rag_context_prompt  # noqa: E402
from ai_engine.planner import (  # noqa: E402
    GoalAnalysis,
    PlanValidationReport,
    PlanValidator,
    PlannerAgent,
    PlannerMilestone,
    PlannerSubtask,
    build_llm_provider,
)
from ai_engine.planner.effort_estimator import APPROXIMATION_NOTE  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.models.enums import (  # noqa: E402
    ApprovalEntityType,
    ApprovalStatus,
    PlanStatus,
    PlanValidationStatus,
    TaskPriority,
    TaskStatus,
)
from app.models.planner import (  # noqa: E402
    PlanningMilestone,
    PlanningSession,
    PlanningTask,
    PlanningTaskDependency,
)
from app.models.project import Project  # noqa: E402
from app.models.task import Task  # noqa: E402
from app.schemas.memory import RAGRetrieveRequest  # noqa: E402
from app.schemas.planner import (  # noqa: E402
    PlanApproveRequest,
    PlanApproveResponse,
    PlanRejectRequest,
    PlannerGenerateRequest,
    PlannerTaskRead,
    PlannerValidateRequest,
    PlanningHistoryResponse,
    PlanningSessionRead,
    PlanningSessionSummary,
)
from app.services.approval_service import ApprovalService  # noqa: E402
from app.services.exceptions import (  # noqa: E402
    ConflictError,
    ForbiddenError,
    ResourceNotFoundError,
    ServiceDatabaseError,
    WorkflowIntegrityError,
)
from app.services import memory_service, research_service, tool_service  # noqa: E402

logger = logging.getLogger(__name__)


def _build_default_planner_agent() -> PlannerAgent:
    """Build PlannerAgent configured from runtime environment settings."""
    settings = get_settings()
    provider = build_llm_provider(
        provider=settings.llm_provider,
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        model_name=settings.llm_model,
    )
    return PlannerAgent(llm_provider=provider)


def _get_owned_session_or_raise(
    db: Session,
    plan_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> PlanningSession:
    """Load a planning session with relations and verify ownership."""
    stmt = (
        select(PlanningSession)
        .options(
            selectinload(PlanningSession.milestones),
            selectinload(PlanningSession.tasks),
            selectinload(PlanningSession.dependencies),
        )
        .where(PlanningSession.id == plan_id)
    )
    session = db.scalar(stmt)
    if session is None:
        raise ResourceNotFoundError(f"Planning session '{plan_id}' was not found.")
    if session.owner_id != owner_id:
        raise ForbiddenError("You do not have permission to access this planning session.")
    return session


def _compute_plan_spec_hash(session: PlanningSession) -> str:
    """Compute canonical SHA-256 digest of a PlanningSession's plan, milestones, tasks & DAG."""
    milestone_key_by_id = {m.id: m.milestone_key for m in session.milestones}
    temp_id_by_task_id = {t.id: t.temp_id for t in session.tasks}

    ordered_milestones = [
        {
            "milestone_key": m.milestone_key,
            "title": m.title,
            "description": m.description,
            "sequence_order": int(m.sequence_order),
        }
        for m in sorted(session.milestones, key=lambda item: item.sequence_order)
    ]
    ordered_tasks = [
        {
            "temp_id": t.temp_id,
            "title": t.title,
            "description": t.description,
            "priority": t.priority.value,
            "estimated_hours": float(t.estimated_hours),
            "milestone_key": milestone_key_by_id.get(t.milestone_id) if t.milestone_id else None,
            "execution_order": int(t.execution_order),
            "requires_human_approval": bool(t.requires_human_approval),
            "subtasks_json": list(t.subtasks_json or []),
        }
        for t in sorted(session.tasks, key=lambda item: item.execution_order)
    ]
    ordered_deps = sorted(
        (
            temp_id_by_task_id.get(edge.task_id, ""),
            temp_id_by_task_id.get(edge.depends_on_task_id, ""),
        )
        for edge in session.dependencies
    )
    return ApprovalService.compute_canonical_action_hash(
        {
            "plan_id": str(session.id),
            "plan_title": session.plan_title,
            "plan_summary": session.plan_summary,
            "objective": session.objective,
            "total_estimated_hours": float(session.total_estimated_hours),
            "milestones": ordered_milestones,
            "tasks": ordered_tasks,
            "dependencies": ordered_deps,
        }
    )


def _plan_classifier_specs(session: PlanningSession) -> list[dict[str, object]]:
    return [
        {
            "temp_id": t.temp_id,
            "title": t.title,
            "requires_human_approval": bool(t.requires_human_approval),
        }
        for t in sorted(session.tasks, key=lambda item: item.execution_order)
    ]


def invalidate_plan_approval_if_modified(
    db: Session,
    *,
    plan_id: uuid.UUID,
    owner_id: uuid.UUID,
    reason: str = "Plan specification modified; prior approval invalidated.",
    commit: bool = True,
) -> int:
    """Invalidate active/unconsumed approvals and re-stage a fresh PENDING request if DRAFT."""
    session = _get_owned_session_or_raise(db, plan_id, owner_id)
    count = ApprovalService.invalidate_approvals_for_entity(
        db,
        owner_id=owner_id,
        entity_type=ApprovalEntityType.PLANNING_SESSION,
        entity_id=session.id,
        reason=reason,
        commit=False,
    )
    if session.status == PlanStatus.DRAFT:
        ApprovalService.ensure_pending_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=session.id,
            requested_by_agent="planner_agent",
            action_spec_hash=_compute_plan_spec_hash(session),
            redacted_payload={
                "plan_title": session.plan_title,
                "task_count": len(session.tasks),
            },
            task_specs=_plan_classifier_specs(session),
            task_count=len(session.tasks),
            requires_approval_hint=True,
            commit=False,
        )
    if commit:
        db.commit()
    else:
        db.flush()
    return count


def _serialize_planning_session(session: PlanningSession) -> PlanningSessionRead:
    """Convert a PlanningSession ORM graph into PlanningSessionRead."""
    milestone_key_by_id = {m.id: m.milestone_key for m in session.milestones}
    temp_id_by_task_id = {t.id: t.temp_id for t in session.tasks}

    deps_by_task_id: dict[uuid.UUID, list[str]] = {t.id: [] for t in session.tasks}
    for edge in session.dependencies:
        dep_temp_id = temp_id_by_task_id.get(edge.depends_on_task_id)
        if dep_temp_id is not None and edge.task_id in deps_by_task_id:
            deps_by_task_id[edge.task_id].append(dep_temp_id)

    sorted_tasks = sorted(session.tasks, key=lambda t: t.execution_order)
    task_reads = [
        PlannerTaskRead(
            id=t.id,
            temp_id=t.temp_id,
            title=t.title,
            description=t.description,
            priority=t.priority.value,  # type: ignore[arg-type]
            estimated_hours=t.estimated_hours,
            milestone_key=milestone_key_by_id.get(t.milestone_id) if t.milestone_id else None,
            dependencies=deps_by_task_id.get(t.id, []),
            execution_order=t.execution_order,
            requires_human_approval=t.requires_human_approval,
            approved_task_id=t.approved_task_id,
            subtasks=[PlannerSubtask.model_validate(st) for st in (t.subtasks_json or [])],
        )
        for t in sorted_tasks
    ]

    sorted_milestones = sorted(session.milestones, key=lambda m: m.sequence_order)
    milestone_reads = [
        PlannerMilestone(
            milestone_key=m.milestone_key,
            title=m.title,
            description=m.description,
            sequence_order=m.sequence_order,
        )
        for m in sorted_milestones
    ]

    return PlanningSessionRead(
        id=session.id,
        owner_id=session.owner_id,
        approved_project_id=session.approved_project_id,
        research_report_id=session.research_report_id,
        goal=session.goal,
        constraints=session.constraints,
        preferred_tech_stack=session.preferred_tech_stack,
        max_tasks=session.max_tasks,
        plan_title=session.plan_title,
        plan_summary=session.plan_summary,
        objective=session.objective,
        goal_analysis=GoalAnalysis.model_validate(session.goal_analysis_json),
        milestones=milestone_reads,
        tasks=task_reads,
        execution_sequence=[t.temp_id for t in task_reads],
        risks=list(session.risks_json or []),
        assumptions=list(session.assumptions_json or []),
        validation_warnings=list(session.validation_warnings_json or []),
        effort_note=APPROXIMATION_NOTE,
        generation_provider=session.generation_provider,
        model_name=session.model_name,
        is_fallback=session.is_fallback,
        fallback_reason=session.fallback_reason,
        status=session.status,
        validation_status=session.validation_status,
        total_estimated_hours=session.total_estimated_hours,
        created_at=session.created_at,
        updated_at=session.updated_at,
    )


def generate_and_save_plan(
    db: Session,
    *,
    owner_id: uuid.UUID,
    payload: PlannerGenerateRequest,
    agent: PlannerAgent | None = None,
) -> PlanningSessionRead:
    """Generate a validated execution plan and persist it as a DRAFT session."""
    settings = get_settings()
    if payload.max_tasks > settings.planner_max_tasks_limit:
        raise HTTPException(
            status_code=422,
            detail=f"max_tasks cannot exceed {settings.planner_max_tasks_limit}.",
        )

    planner_agent = agent or _build_default_planner_agent()
    research_context = payload.research_context
    if payload.research_report_id is not None:
        owned_report = research_service.get_owned_report_or_raise(
            db,
            payload.research_report_id,
            owner_id,
        )
        if research_context is None:
            research_context = research_service.build_planner_context_from_report(
                owned_report
            )

    rag_context_text: str | None = None
    if payload.use_rag:
        packet = memory_service.retrieve_rag_context(
            db,
            owner_id=owner_id,
            payload=RAGRetrieveRequest(
                query=payload.goal,
                project_id=payload.project_id,
                top_k=settings.rag_default_top_k,
                include_memories=True,
                strict_project_scope=(payload.project_id is not None),
            ),
        )
        formatted = format_rag_context_prompt(packet)
        rag_context_text = formatted or None

    tool_context_lines: list[str] = []
    if getattr(payload, "include_tool_catalog", True):
        catalog = tool_service.list_tools(db, owner_id=owner_id)
        enabled_tools = [f"{t.tool_id} ({t.permission_level})" for t in catalog.items if t.enabled]
        if enabled_tools:
            tool_context_lines.append("Enabled tools: " + ", ".join(enabled_tools))
    for exec_id in getattr(payload, "tool_execution_ids", []) or []:
        try:
            exec_rec = tool_service.get_tool_execution_detail(
                db, execution_id=exec_id, owner_id=owner_id
            )
            if exec_rec.status.value == "SUCCEEDED":
                tool_context_lines.append(
                    f"Tool result [{exec_rec.tool_id}]: {str(exec_rec.output)[:300]}"
                )
        except Exception:
            pass
    tool_context_text = "\n".join(tool_context_lines) or None

    result = planner_agent.generate_plan(
        payload.goal,
        constraints=payload.constraints,
        preferred_tech_stack=payload.preferred_tech_stack,
        max_tasks=payload.max_tasks,
        max_tasks_limit=settings.planner_max_tasks_limit,
        timeout_seconds=settings.llm_timeout_seconds,
        research_context=research_context,
        rag_context=rag_context_text,
        tool_context=tool_context_text,
    )
    plan = result.plan

    session = PlanningSession(
        owner_id=owner_id,
        research_report_id=payload.research_report_id,
        goal=payload.goal,
        constraints=payload.constraints,
        preferred_tech_stack=payload.preferred_tech_stack,
        max_tasks=payload.max_tasks,
        plan_title=plan.plan_title[:200],
        plan_summary=plan.plan_summary,
        objective=plan.objective,
        goal_analysis_json=plan.goal_analysis.model_dump(),
        risks_json=plan.risks,
        assumptions_json=plan.assumptions,
        validation_warnings_json=result.validation.warnings,
        generation_provider=result.provider,
        model_name=result.model_name,
        is_fallback=result.is_fallback,
        fallback_reason=result.fallback_reason,
        status=PlanStatus.DRAFT,
        validation_status=PlanValidationStatus(result.validation.status),
        total_estimated_hours=plan.total_estimated_hours,
    )

    try:
        db.add(session)
        db.flush()

        milestone_id_by_key: dict[str, uuid.UUID] = {}
        for m in plan.milestones:
            m_row = PlanningMilestone(
                session_id=session.id,
                milestone_key=m.milestone_key,
                title=m.title,
                description=m.description,
                sequence_order=m.sequence_order,
            )
            db.add(m_row)
            db.flush()
            milestone_id_by_key[m.milestone_key] = m_row.id

        task_id_by_temp_id: dict[str, uuid.UUID] = {}
        for t in plan.tasks:
            t_row = PlanningTask(
                session_id=session.id,
                milestone_id=milestone_id_by_key.get(t.milestone_key),
                temp_id=t.temp_id,
                title=t.title,
                description=t.description,
                priority=TaskPriority(t.priority),
                estimated_hours=t.estimated_hours,
                execution_order=t.execution_order,
                requires_human_approval=t.requires_human_approval,
                subtasks_json=[st.model_dump() for st in t.subtasks],
            )
            db.add(t_row)
            db.flush()
            task_id_by_temp_id[t.temp_id] = t_row.id

        for t in plan.tasks:
            task_uuid = task_id_by_temp_id[t.temp_id]
            for dep_temp_id in t.dependencies:
                dep_uuid = task_id_by_temp_id[dep_temp_id]
                db.add(
                    PlanningTaskDependency(
                        session_id=session.id,
                        task_id=task_uuid,
                        depends_on_task_id=dep_uuid,
                    )
                )

        db.flush()
        db.expire(session, ["milestones", "tasks", "dependencies"])
        staged_session = _get_owned_session_or_raise(db, session.id, owner_id)
        ApprovalService.ensure_pending_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=staged_session.id,
            requested_by_agent="planner_agent",
            action_spec_hash=_compute_plan_spec_hash(staged_session),
            redacted_payload={
                "plan_title": staged_session.plan_title,
                "task_count": len(staged_session.tasks),
            },
            task_specs=_plan_classifier_specs(staged_session),
            task_count=len(staged_session.tasks),
            requires_approval_hint=True,
            commit=False,
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to persist planning session: %s", type(exc).__name__)
        raise ServiceDatabaseError("Unable to save generated plan.") from exc

    saved = _get_owned_session_or_raise(db, session.id, owner_id)
    return _serialize_planning_session(saved)


def validate_proposed_plan(payload: PlannerValidateRequest) -> PlanValidationReport:
    """Strictly validate a proposed plan payload without persisting it."""
    settings = get_settings()
    effective_limit = min(payload.max_tasks, settings.planner_max_tasks_limit)
    validator = PlanValidator()
    _, report = validator.validate_plan(
        payload.model_dump(exclude={"max_tasks"}),
        max_tasks_limit=effective_limit,
        repair=False,
    )
    return report


def list_planning_history(
    db: Session,
    *,
    owner_id: uuid.UUID,
    status_filter: PlanStatus | None = None,
    limit: int = 20,
    offset: int = 0,
) -> PlanningHistoryResponse:
    """List planning sessions owned by `owner_id` with task counts and pagination."""
    filters = [PlanningSession.owner_id == owner_id]
    if status_filter is not None:
        filters.append(PlanningSession.status == status_filter)

    total = db.scalar(select(func.count(PlanningSession.id)).where(*filters)) or 0

    stmt = (
        select(PlanningSession, func.count(PlanningTask.id).label("task_count"))
        .outerjoin(PlanningTask, PlanningTask.session_id == PlanningSession.id)
        .where(*filters)
        .group_by(PlanningSession.id)
        .order_by(PlanningSession.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    rows = db.execute(stmt).all()
    items = [
        PlanningSessionSummary(
            id=ps.id,
            owner_id=ps.owner_id,
            approved_project_id=ps.approved_project_id,
            research_report_id=ps.research_report_id,
            goal=ps.goal,
            max_tasks=ps.max_tasks,
            plan_title=ps.plan_title,
            plan_summary=ps.plan_summary,
            generation_provider=ps.generation_provider,
            model_name=ps.model_name,
            is_fallback=ps.is_fallback,
            status=ps.status,
            validation_status=ps.validation_status,
            total_estimated_hours=ps.total_estimated_hours,
            task_count=int(task_count),
            created_at=ps.created_at,
            updated_at=ps.updated_at,
        )
        for ps, task_count in rows
    ]
    return PlanningHistoryResponse(items=items, total=int(total), limit=limit, offset=offset)


def get_planning_session(
    db: Session,
    plan_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> PlanningSessionRead:
    """Return full details of an owned planning session."""
    session = _get_owned_session_or_raise(db, plan_id, owner_id)
    return _serialize_planning_session(session)


def approve_planning_session(
    db: Session,
    plan_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: PlanApproveRequest | None = None,
    commit: bool = True,
    decision_comment: str | None = None,
) -> PlanApproveResponse:
    """Atomically approve a DRAFT plan and create its Project and Task records."""
    session = _get_owned_session_or_raise(db, plan_id, owner_id)

    if session.status == PlanStatus.APPROVED:
        raise ConflictError("This planning session has already been approved.")
    if session.status == PlanStatus.REJECTED:
        raise ConflictError("Rejected planning sessions cannot be approved.")

    now_utc = datetime.now(timezone.utc)
    pre_edit_hash = _compute_plan_spec_hash(session)
    latest_req = ApprovalService.find_latest_request_for_entity(
        db,
        owner_id=owner_id,
        entity_type=ApprovalEntityType.PLANNING_SESSION,
        entity_id=session.id,
    )
    if latest_req is not None:
        if latest_req.status == ApprovalStatus.PENDING and latest_req.expires_at is not None:
            exp = (
                latest_req.expires_at.replace(tzinfo=timezone.utc)
                if latest_req.expires_at.tzinfo is None
                else latest_req.expires_at.astimezone(timezone.utc)
            )
            if now_utc >= exp:
                ApprovalService.expire_overdue_requests(
                    db, owner_id=owner_id, now=now_utc, commit=commit
                )
                raise ConflictError("Plan approval request has expired and must be regenerated.")
        elif latest_req.status in (ApprovalStatus.EXPIRED, ApprovalStatus.REJECTED):
            raise ConflictError(
                f"Plan approval request is '{latest_req.status.value}' and cannot approve this plan."
            )
        elif latest_req.status == ApprovalStatus.APPROVED and latest_req.consumed_at is not None:
            raise ConflictError("Plan approval request has already been consumed.")
        elif (
            latest_req.status == ApprovalStatus.APPROVED
            and latest_req.action_spec_hash
            and latest_req.action_spec_hash != pre_edit_hash
        ):
            ApprovalService.invalidate_approvals_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.PLANNING_SESSION,
                entity_id=session.id,
                reason="Plan specification changed after prior approval.",
                now=now_utc,
                commit=commit,
            )
            raise WorkflowIntegrityError(
                "Plan was modified after approval; previous approval invalidated."
            )

    # Apply and strictly validate any user task edits before creating Project/Task records.
    if payload and payload.tasks is not None:
        validator = PlanValidator()
        validated_plan, report = validator.validate_plan(
            {
                "plan_title": payload.project_name or session.plan_title,
                "plan_summary": payload.project_description or session.plan_summary,
                "objective": session.objective,
                "goal_analysis": session.goal_analysis_json,
                "milestones": [
                    {
                        "milestone_key": m.milestone_key,
                        "title": m.title,
                        "description": m.description,
                        "sequence_order": m.sequence_order,
                    }
                    for m in session.milestones
                ],
                "tasks": [t.model_dump() for t in payload.tasks],
                "risks": session.risks_json,
                "assumptions": session.assumptions_json,
            },
            max_tasks_limit=get_settings().planner_max_tasks_limit,
            repair=False,
        )
        if not report.is_valid or validated_plan is None:
            raise HTTPException(
                status_code=422,
                detail="; ".join(report.errors) or "Edited plan failed validation.",
            )
    else:
        validated_plan = None

    project_name = (
        (payload.project_name.strip() if payload and payload.project_name else session.plan_title)
        [:150]
    )
    project_description = (
        payload.project_description
        if payload and payload.project_description is not None
        else session.plan_summary
    )

    try:
        if validated_plan is not None:
            milestone_id_by_key = {m.milestone_key: m.id for m in session.milestones}
            existing_by_temp_id = {t.temp_id: t for t in session.tasks}

            db.execute(
                delete(PlanningTaskDependency).where(
                    PlanningTaskDependency.session_id == session.id
                )
            )
            db.flush()

            new_temp_ids = {t.temp_id for t in validated_plan.tasks}
            for old_temp_id, old_task in list(existing_by_temp_id.items()):
                if old_temp_id not in new_temp_ids:
                    db.delete(old_task)
            db.flush()

            task_id_by_temp_id: dict[str, uuid.UUID] = {}
            for pt in validated_plan.tasks:
                existing_task = existing_by_temp_id.get(pt.temp_id)
                if existing_task is not None:
                    existing_task.title = pt.title
                    existing_task.description = pt.description
                    existing_task.priority = TaskPriority(pt.priority)
                    existing_task.estimated_hours = pt.estimated_hours
                    existing_task.execution_order = pt.execution_order
                    existing_task.requires_human_approval = pt.requires_human_approval
                    existing_task.milestone_id = milestone_id_by_key.get(pt.milestone_key)
                    existing_task.subtasks_json = [st.model_dump() for st in pt.subtasks]
                    task_id_by_temp_id[pt.temp_id] = existing_task.id
                else:
                    created_pt = PlanningTask(
                        session_id=session.id,
                        milestone_id=milestone_id_by_key.get(pt.milestone_key),
                        temp_id=pt.temp_id,
                        title=pt.title,
                        description=pt.description,
                        priority=TaskPriority(pt.priority),
                        estimated_hours=pt.estimated_hours,
                        execution_order=pt.execution_order,
                        requires_human_approval=pt.requires_human_approval,
                        subtasks_json=[st.model_dump() for st in pt.subtasks],
                    )
                    db.add(created_pt)
                    db.flush()
                    task_id_by_temp_id[pt.temp_id] = created_pt.id

            for pt in validated_plan.tasks:
                for dep_temp_id in pt.dependencies:
                    db.add(
                        PlanningTaskDependency(
                            session_id=session.id,
                            task_id=task_id_by_temp_id[pt.temp_id],
                            depends_on_task_id=task_id_by_temp_id[dep_temp_id],
                        )
                    )
            session.total_estimated_hours = validated_plan.total_estimated_hours
            db.flush()
            db.expire(session, ["tasks", "dependencies"])
            session = _get_owned_session_or_raise(db, plan_id, owner_id)

        post_edit_hash = _compute_plan_spec_hash(session)
        if post_edit_hash != pre_edit_hash:
            if latest_req is not None and latest_req.status == ApprovalStatus.APPROVED:
                raise WorkflowIntegrityError(
                    "Approved plan cannot be modified during execution without re-approval."
                )
            ApprovalService.invalidate_approvals_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.PLANNING_SESSION,
                entity_id=session.id,
                reason="Draft plan edited prior to approval; staging updated request.",
                now=now_utc,
                commit=False,
            )
            req_to_approve = ApprovalService.create_approval_request(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.PLANNING_SESSION,
                entity_id=session.id,
                requested_by_agent="planner_agent",
                action_spec_hash=post_edit_hash,
                redacted_payload={"plan_title": session.plan_title, "task_count": len(session.tasks)},
                task_specs=_plan_classifier_specs(session),
                task_count=len(session.tasks),
                requires_approval_hint=True,
                now=now_utc,
                commit=False,
            )
            ApprovalService.approve_request(
                db,
                request_id=req_to_approve.id,
                owner_id=owner_id,
                comment=decision_comment or "Plan edited and approved by authenticated owner.",
                expected_action_spec_hash=post_edit_hash,
                mark_consumed=True,
                now=now_utc,
                commit=False,
            )
        elif latest_req is not None and latest_req.status == ApprovalStatus.APPROVED:
            ApprovalService.consume_approved_request(
                db,
                request_id=latest_req.id,
                owner_id=owner_id,
                expected_action_spec_hash=post_edit_hash,
                now=now_utc,
                commit=False,
            )
        else:
            req_to_approve = ApprovalService.ensure_pending_request_for_entity(
                db,
                owner_id=owner_id,
                entity_type=ApprovalEntityType.PLANNING_SESSION,
                entity_id=session.id,
                requested_by_agent="planner_agent",
                action_spec_hash=post_edit_hash,
                redacted_payload={"plan_title": session.plan_title, "task_count": len(session.tasks)},
                task_specs=_plan_classifier_specs(session),
                task_count=len(session.tasks),
                requires_approval_hint=True,
                now=now_utc,
                commit=False,
            )
            ApprovalService.approve_request(
                db,
                request_id=req_to_approve.id,
                owner_id=owner_id,
                comment=decision_comment or "Plan approved by authenticated owner.",
                expected_action_spec_hash=post_edit_hash,
                mark_consumed=True,
                now=now_utc,
                commit=False,
            )

        project = Project(
            owner_id=owner_id,
            name=project_name,
            description=project_description,
            is_archived=False,
        )
        db.add(project)
        db.flush()

        temp_id_by_pt_id = {pt.id: pt.temp_id for pt in session.tasks}
        dep_temp_ids_by_pt_id: dict[uuid.UUID, list[str]] = {pt.id: [] for pt in session.tasks}
        for edge in session.dependencies:
            dep_tid = temp_id_by_pt_id.get(edge.depends_on_task_id)
            if dep_tid and edge.task_id in dep_temp_ids_by_pt_id:
                dep_temp_ids_by_pt_id[edge.task_id].append(dep_tid)

        ordered_pts = sorted(session.tasks, key=lambda pt: pt.execution_order)
        created_task_ids: list[uuid.UUID] = []

        for pt in ordered_pts:
            deps = dep_temp_ids_by_pt_id.get(pt.id, [])
            dep_suffix = (
                f"\n\n[Plan Step #{pt.execution_order} ({pt.temp_id}) | "
                f"~{pt.estimated_hours}h | Dependencies: {', '.join(deps) if deps else 'None'}]"
            )
            task = Task(
                project_id=project.id,
                created_by_id=owner_id,
                title=pt.title,
                description=f"{pt.description}{dep_suffix}",
                status=TaskStatus.TODO,
                priority=pt.priority,
                requires_human_approval=pt.requires_human_approval,
            )
            db.add(task)
            db.flush()
            pt.approved_task_id = task.id
            created_task_ids.append(task.id)

        session.approved_project_id = project.id
        session.status = PlanStatus.APPROVED
        session.approved_at = now_utc
        session.approved_by_user_id = owner_id
        if commit:
            db.commit()
        else:
            db.flush()
    except (ConflictError, WorkflowIntegrityError):
        if commit:
            db.rollback()
        raise
    except HTTPException:
        if commit:
            db.rollback()
        raise
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        logger.warning("Failed to approve planning session %s: %s", plan_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to approve plan; transaction rolled back.") from exc
    except Exception:
        if commit:
            db.rollback()
        raise

    refreshed = _get_owned_session_or_raise(db, session.id, owner_id)
    return PlanApproveResponse(
        plan=_serialize_planning_session(refreshed),
        project_id=project.id,
        project_name=project.name,
        created_task_ids=created_task_ids,
        created_task_count=len(created_task_ids),
    )


def reject_planning_session(
    db: Session,
    plan_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
    payload: PlanRejectRequest | None = None,
    commit: bool = True,
) -> PlanningSessionRead:
    """Mark a DRAFT planning session as REJECTED without creating project/tasks."""
    session = _get_owned_session_or_raise(db, plan_id, owner_id)

    if session.status == PlanStatus.APPROVED:
        raise ConflictError("Approved planning sessions cannot be rejected.")

    reason = payload.reason.strip() if payload and payload.reason and payload.reason.strip() else None
    if reason:
        warnings = list(session.validation_warnings_json or [])
        warnings.append(f"Rejected by user: {reason}")
        session.validation_warnings_json = warnings

    session.status = PlanStatus.REJECTED
    session.rejection_reason = reason
    try:
        pending_req = ApprovalService.find_latest_request_for_entity(
            db,
            owner_id=owner_id,
            entity_type=ApprovalEntityType.PLANNING_SESSION,
            entity_id=session.id,
            statuses=(ApprovalStatus.PENDING,),
        )
        if pending_req is not None:
            ApprovalService.reject_request(
                db,
                request_id=pending_req.id,
                owner_id=owner_id,
                comment=reason or "Rejected by user during plan review.",
                commit=False,
            )
        if commit:
            db.commit()
        else:
            db.flush()
    except ConflictError:
        if commit:
            db.rollback()
        raise
    except SQLAlchemyError as exc:
        if commit:
            db.rollback()
        logger.warning("Failed to reject planning session %s: %s", plan_id, type(exc).__name__)
        raise ServiceDatabaseError("Unable to reject planning session.") from exc

    refreshed = _get_owned_session_or_raise(db, session.id, owner_id)
    return _serialize_planning_session(refreshed)


def _delete_sessions_in_transaction(
    db: Session,
    session_ids: list[uuid.UUID],
    *,
    error_message: str,
) -> int:
    """Delete planner sessions and child records in one transaction without touching projects/tasks."""
    if not session_ids:
        return 0

    try:
        db.execute(
            delete(PlanningTaskDependency).where(
                PlanningTaskDependency.session_id.in_(session_ids)
            )
        )
        db.execute(delete(PlanningTask).where(PlanningTask.session_id.in_(session_ids)))
        db.execute(
            delete(PlanningMilestone).where(PlanningMilestone.session_id.in_(session_ids))
        )
        result = db.execute(
            delete(PlanningSession).where(PlanningSession.id.in_(session_ids))
        )
        db.commit()
        return int(result.rowcount or len(session_ids))
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Failed to delete planning sessions: %s", type(exc).__name__)
        raise ServiceDatabaseError(error_message) from exc


def delete_planning_session(
    db: Session,
    plan_id: uuid.UUID,
    *,
    owner_id: uuid.UUID,
) -> None:
    """Delete one owned planning session while preserving any approved projects and tasks."""
    session = _get_owned_session_or_raise(db, plan_id, owner_id)
    _delete_sessions_in_transaction(
        db,
        [session.id],
        error_message="Unable to delete planning session.",
    )


def clear_planning_history(
    db: Session,
    *,
    owner_id: uuid.UUID,
) -> int:
    """Delete all planning sessions owned by the current user, preserving approved projects/tasks."""
    session_ids = list(
        db.scalars(
            select(PlanningSession.id).where(PlanningSession.owner_id == owner_id)
        ).all()
    )
    return _delete_sessions_in_transaction(
        db,
        session_ids,
        error_message="Unable to clear planner history.",
    )
