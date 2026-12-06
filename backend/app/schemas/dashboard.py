"""Pydantic schemas for dashboard statistics."""

from pydantic import BaseModel


class DashboardStatsResponse(BaseModel):
    """Real-time aggregated PostgreSQL counts for the AgentFlow dashboard."""

    total_projects: int
    total_tasks: int
    pending_tasks: int
    in_progress_tasks: int
    completed_tasks: int
    high_priority_tasks: int
    overdue_tasks: int
