"""Backend business logic and database service layer."""

from app.services.auth_service import (
    authenticate_user,
    logout_session,
    refresh_auth_session,
    register_user,
)
from app.services.dashboard_service import get_dashboard_stats
from app.services.exceptions import (
    AuthConfigurationError,
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    RateLimitExceededError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)
from app.services.project_service import (
    create_project,
    delete_project,
    get_project,
    list_projects,
    update_project,
)
from app.services.task_service import (
    create_task,
    delete_task,
    get_task,
    list_tasks,
    update_task,
)

__all__ = [
    "AuthConfigurationError",
    "AuthenticationError",
    "ConflictError",
    "ForbiddenError",
    "RateLimitExceededError",
    "ResourceNotFoundError",
    "ServiceDatabaseError",
    "authenticate_user",
    "create_project",
    "create_task",
    "delete_project",
    "delete_task",
    "get_dashboard_stats",
    "get_project",
    "get_task",
    "list_projects",
    "list_tasks",
    "logout_session",
    "refresh_auth_session",
    "register_user",
    "update_project",
    "update_task",
]
