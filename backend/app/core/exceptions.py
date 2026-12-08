"""Shared domain exceptions for core security and service layers."""


class ResourceNotFoundError(LookupError):
    """Raised when a requested database entity does not exist."""


class ServiceDatabaseError(RuntimeError):
    """Raised when a persistence operation fails without exposing DB internals."""


class AuthenticationError(PermissionError):
    """Raised when credentials or authentication tokens are missing or invalid."""


class ForbiddenError(PermissionError):
    """Raised when an authenticated user lacks ownership or permission."""


class ConflictError(ValueError):
    """Raised when a uniqueness constraint or resource state conflicts."""


class AuthConfigurationError(RuntimeError):
    """Raised when required authentication configuration (e.g. JWT secret) is missing."""


class WorkflowSecurityConfigurationError(RuntimeError):
    """Raised when workflow encryption key configuration is missing or invalid."""


class WorkflowIntegrityError(RuntimeError):
    """Raised when encrypted workflow/checkpoint data fails integrity or approval binding checks."""


class RateLimitExceededError(RuntimeError):
    """Raised when too many failed login attempts occur within the limit window."""

    def __init__(self, retry_after: int) -> None:
        self.retry_after = max(1, int(retry_after))
        super().__init__(
            f"Too many login attempts. Please try again in {self.retry_after} seconds."
        )
