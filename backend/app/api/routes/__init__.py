"""API route modules."""

from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.health import router as health_router
from app.api.routes.projects import router as projects_router
from app.api.routes.tasks import router as tasks_router

__all__ = [
    "dashboard_router",
    "health_router",
    "projects_router",
    "tasks_router",
]
