"""Re-export domain exceptions for service layer callers."""

from app.core.exceptions import (
    AuthConfigurationError,
    AuthenticationError,
    ConflictError,
    ForbiddenError,
    RateLimitExceededError,
    ResourceNotFoundError,
    ServiceDatabaseError,
)

__all__ = [
    "AuthConfigurationError",
    "AuthenticationError",
    "ConflictError",
    "ForbiddenError",
    "RateLimitExceededError",
    "ResourceNotFoundError",
    "ServiceDatabaseError",
]
