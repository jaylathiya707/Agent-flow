"""SQLAlchemy ORM model registry for AgentFlow.

Phase 2 implements the foundational identity/workspace/task entities:
- User
- Project
- Task

Planned for subsequent phases (intentionally unimplemented in Phase 2):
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
    "Task",
    "TaskPriority",
    "TaskStatus",
    "User",
]
