"""Dashboard aggregation queries backed by the relational database."""

from datetime import datetime, timezone

from sqlalchemy import and_, case, func, select
from sqlalchemy.orm import Session

from app.models.enums import TaskPriority, TaskStatus
from app.models.project import Project
from app.models.task import Task
from app.schemas.dashboard import DashboardStatsResponse


def get_dashboard_stats(db: Session) -> DashboardStatsResponse:
    """Compute real-time project and task metrics directly from the database."""
    now_utc = datetime.now(timezone.utc)

    total_projects = db.scalar(select(func.count(Project.id))) or 0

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
