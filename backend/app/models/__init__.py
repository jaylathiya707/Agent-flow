"""SQLAlchemy ORM model registry for AgentFlow.

Implemented models:
- User (Phase 2, extended in Phase 4 with password_hash)
- Project (Phase 2)
- Task (Phase 2, extended in Phase 3 with due_date)
- RefreshSession (Phase 4)

Planned for subsequent phases (intentionally unimplemented):
- Subtask
- Agent
- Execution
- AgentMessage
- Tool
- Approval
- Memory
- Document
- ExecutionLog
- Evaluation
"""

from app.db.base import Base
from app.models.enums import TaskPriority, TaskStatus
from app.models.project import Project
from app.models.refresh_session import RefreshSession
from app.models.task import Task
from app.models.user import User

PLANNED_MODELS: tuple[str, ...] = (
    "Subtask",
    "Agent",
    "Execution",
    "AgentMessage",
    "Tool",
    "Approval",
    "Memory",
    "Document",
    "ExecutionLog",
    "Evaluation",
)

__all__ = [
    "Base",
    "PLANNED_MODELS",
    "Project",
    "RefreshSession",
    "Task",
    "TaskPriority",
    "TaskStatus",
    "User",
]
