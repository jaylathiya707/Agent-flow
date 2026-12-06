"""In-memory sliding-window rate limiter for authentication endpoints."""

from collections import defaultdict, deque
import math
import threading
import time

from app.core.config import get_settings
from app.core.exceptions import RateLimitExceededError


class LoginRateLimiter:
    """Thread-safe sliding-window tracker for failed login attempts."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    @staticmethod
    def _make_key(client_ip: str, email: str) -> str:
        return f"{client_ip.strip()}|{email.strip().lower()}"

    def _prune(self, bucket: deque[float], now: float, window_seconds: int) -> None:
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check_allowed(self, client_ip: str, email: str) -> None:
        """Raise RateLimitExceededError if failed attempts exceed threshold."""
        settings = get_settings()
        max_attempts = settings.login_rate_limit_max_attempts
        window = settings.login_rate_limit_window_seconds
        key = self._make_key(client_ip, email)
        now = time.monotonic()

        with self._lock:
            bucket = self._failures[key]
            self._prune(bucket, now, window)
            if len(bucket) >= max_attempts:
                retry_after = math.ceil(window - (now - bucket[0]))
                raise RateLimitExceededError(retry_after=max(1, retry_after))

    def record_failure(self, client_ip: str, email: str) -> None:
        """Record a failed login timestamp for (client_ip, email)."""
        settings = get_settings()
        window = settings.login_rate_limit_window_seconds
        key = self._make_key(client_ip, email)
        now = time.monotonic()

        with self._lock:
            bucket = self._failures[key]
            self._prune(bucket, now, window)
            bucket.append(now)

    def reset_key(self, client_ip: str, email: str) -> None:
        """Clear failure history after a successful authentication."""
        key = self._make_key(client_ip, email)
        with self._lock:
            self._failures.pop(key, None)

    def clear_all(self) -> None:
        """Reset all tracked rate-limit buckets (used by tests)."""
        with self._lock:
            self._failures.clear()


login_rate_limiter = LoginRateLimiter()
