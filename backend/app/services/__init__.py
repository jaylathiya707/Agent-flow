"""Backend business logic and database service layer."""

from app.services.auth_service import (
    authenticate_user,
    logout_session,
    refresh_auth_session,
    register_user,
)
from app.services.dashboard_service import get_dashboard_stats
from app.services.execution_service import (
    cancel_execution,
    clear_execution_history,
    delete_execution_session,
    get_execution_events,
    get_execution_session,
    list_executions,
    retry_execution,
    start_execution,
)
from app.services.exceptions import (
    AuthConfigurationError,
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    RateLimitExceededError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)
from app.services.planner_service import (
    approve_planning_session,
    clear_planning_history,
    delete_planning_session,
    generate_and_save_plan,
    get_planning_session,
    list_planning_history,
    reject_planning_session,
    validate_proposed_plan,
)
from app.services.project_service import (
    create_project,
    delete_project,
    get_project,
    list_projects,
    update_project,
)
from app.services.research_service import (
    delete_research_report,
    generate_and_save_research,
    get_research_report,
    list_research_history,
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
    "approve_planning_session",
    "authenticate_user",
    "cancel_execution",
    "clear_execution_history",
    "clear_planning_history",
    "create_project",
    "create_task",
    "delete_execution_session",
    "delete_planning_session",
    "delete_project",
    "delete_research_report",
    "delete_task",
    "generate_and_save_plan",
    "generate_and_save_research",
    "get_dashboard_stats",
    "get_execution_events",
    "get_execution_session",
    "get_planning_session",
    "get_project",
    "get_research_report",
    "get_task",
    "list_planning_history",
    "list_executions",
    "list_projects",
    "list_research_history",
    "list_tasks",
    "logout_session",
    "refresh_auth_session",
    "register_user",
    "reject_planning_session",
    "retry_execution",
    "start_execution",
    "update_project",
    "update_task",
    "validate_proposed_plan",
]
