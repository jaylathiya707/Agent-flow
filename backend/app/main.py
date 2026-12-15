"""FastAPI application factory and entrypoint for AgentFlow."""

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.routes import (
    auth_router,
    dashboard_router,
    executions_router,
    governance_router,
    health_router,
    memory_router,
    orchestration_router,
    planner_router,
    projects_router,
    reliability_router,
    research_router,
    tasks_router,
    tools_router,
)
from app.core.config import get_settings
from app.core.observability import (
    CorrelationIdASGIMiddleware,
    install_secret_redacting_filter,
)
from app.services.exceptions import (
    AuthConfigurationError,
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    RateLimitExceededError,
    ResourceNotFoundError,
    ServiceDatabaseError,
    WorkflowIntegrityError,
    WorkflowSecurityConfigurationError,
)


class _CorrelationFastAPI(FastAPI):
    """FastAPI subclass wrapping the full middleware stack (including ServerErrorMiddleware)."""

    def build_middleware_stack(self):  # type: ignore[override]
        return CorrelationIdASGIMiddleware(super().build_middleware_stack())


def create_app() -> FastAPI:
    """Create and configure the AgentFlow FastAPI application."""
    settings = get_settings()
    install_secret_redacting_filter()

    application = _CorrelationFastAPI(
        title=settings.app_name,
        version=settings.app_version,
        description=(
            "Reliability-Aware Multi-Agent AI Orchestration Platform "
            "backend service."
        ),
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.exception_handler(AuthenticationError)
    async def handle_authentication_error(
        _request: Request,
        exc: AuthenticationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": str(exc)},
            headers={"WWW-Authenticate": "Bearer"},
        )

    @application.exception_handler(ForbiddenError)
    async def handle_forbidden_error(
        _request: Request,
        exc: ForbiddenError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": str(exc)},
        )

    @application.exception_handler(ResourceNotFoundError)
    async def handle_not_found(
        _request: Request,
        exc: ResourceNotFoundError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": str(exc)},
        )

    @application.exception_handler(ConflictError)
    async def handle_conflict(
        _request: Request,
        exc: ConflictError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc)},
        )

    @application.exception_handler(RateLimitExceededError)
    async def handle_rate_limit(
        _request: Request,
        exc: RateLimitExceededError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": str(exc)},
            headers={"Retry-After": str(exc.retry_after)},
        )

    @application.exception_handler(AuthConfigurationError)
    async def handle_auth_config_error(
        _request: Request,
        exc: AuthConfigurationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    @application.exception_handler(WorkflowSecurityConfigurationError)
    async def handle_workflow_security_config_error(
        _request: Request,
        exc: WorkflowSecurityConfigurationError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    @application.exception_handler(WorkflowIntegrityError)
    async def handle_workflow_integrity_error(
        _request: Request,
        exc: WorkflowIntegrityError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": str(exc)},
        )

    @application.exception_handler(ServiceDatabaseError)
    async def handle_database_error(
        _request: Request,
        exc: ServiceDatabaseError,
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": str(exc)},
        )

    application.include_router(health_router, prefix=settings.api_prefix)
    application.include_router(auth_router, prefix=settings.api_prefix)
    application.include_router(projects_router, prefix=settings.api_prefix)
    application.include_router(tasks_router, prefix=settings.api_prefix)
    application.include_router(dashboard_router, prefix=settings.api_prefix)
    application.include_router(research_router, prefix=settings.api_prefix)
    application.include_router(planner_router, prefix=settings.api_prefix)
    application.include_router(executions_router, prefix=settings.api_prefix)
    application.include_router(orchestration_router, prefix=settings.api_prefix)
    application.include_router(memory_router, prefix=settings.api_prefix)
    application.include_router(tools_router, prefix=settings.api_prefix)
    application.include_router(governance_router, prefix=settings.api_prefix)
    application.include_router(reliability_router, prefix=settings.api_prefix)
    return application


app = create_app()
