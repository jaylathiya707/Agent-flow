"""Dashboard aggregation queries scoped to the authenticated user."""

from datetime import datetime, timezone
import uuid

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.models.enums import TaskPriority, TaskStatus
from app.models.project import Project
from app.models.task import Task
from app.schemas.dashboard import DashboardStatsResponse


def get_dashboard_stats(
    db: Session,
    *,
    owner_id: uuid.UUID,
) -> DashboardStatsResponse:
    """Compute real-time project and task metrics scoped to `owner_id`."""
    now_utc = datetime.now(timezone.utc)

    total_projects = (
        db.scalar(select(func.count(Project.id)).where(Project.owner_id == owner_id)) or 0
    )

    row = db.execute(
        select(
            func.count(Task.id).label("total_tasks"),
            func.coalesce(
                func.sum(case((Task.status == TaskStatus.TODO, 1), else_=0)),
                0,
            ).label("pending_tasks"),
            func.coalesce(
                func.sum(case((Task.status == TaskStatus.IN_PROGRESS, 1), else_=0)),
                0,
            ).label("in_progress_tasks"),
            func.coalesce(
                func.sum(case((Task.status == TaskStatus.COMPLETED, 1), else_=0)),
                0,
            ).label("completed_tasks"),
            func.coalesce(
                func.sum(
                    case(
                        (Task.priority.in_((TaskPriority.HIGH, TaskPriority.URGENT)), 1),
                        else_=0,
                    )
                ),
                0,
            ).label("high_priority_tasks"),
            func.coalesce(
                func.sum(
                    case(
                        (
                            and_(
                                Task.due_date.is_not(None),
                                Task.due_date < now_utc,
                                Task.status != TaskStatus.COMPLETED,
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                0,
            ).label("overdue_tasks"),
        )
        .select_from(Task)
        .join(Project, Task.project_id == Project.id)
        .where(Project.owner_id == owner_id)
    ).one()

    return DashboardStatsResponse(
        total_projects=int(total_projects),
        total_tasks=int(row.total_tasks),
        pending_tasks=int(row.pending_tasks),
        in_progress_tasks=int(row.in_progress_tasks),
        completed_tasks=int(row.completed_tasks),
        high_priority_tasks=int(row.high_priority_tasks),
        overdue_tasks=int(row.overdue_tasks),
    )
