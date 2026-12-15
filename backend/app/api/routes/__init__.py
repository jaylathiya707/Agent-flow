"""API route modules."""

from app.api.routes.auth import router as auth_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.executions import router as executions_router
from app.api.routes.governance import router as governance_router
from app.api.routes.health import router as health_router
from app.api.routes.memory import router as memory_router
from app.api.routes.orchestration import router as orchestration_router
from app.api.routes.planner import router as planner_router
from app.api.routes.projects import router as projects_router
from app.api.routes.reliability import router as reliability_router
from app.api.routes.research import router as research_router
from app.api.routes.tasks import router as tasks_router
from app.api.routes.tools import router as tools_router

__all__ = [
    "auth_router",
    "dashboard_router",
    "executions_router",
    "governance_router",
    "health_router",
    "memory_router",
    "orchestration_router",
    "planner_router",
    "projects_router",
    "reliability_router",
    "research_router",
    "tasks_router",
    "tools_router",
]
