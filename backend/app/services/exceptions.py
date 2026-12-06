"""Domain exceptions raised by service layer modules."""


class ResourceNotFoundError(LookupError):
    """Raised when a requested database entity does not exist."""


class ServiceDatabaseError(RuntimeError):
    """Raised when a persistence operation fails without exposing DB internals."""
