"""Pytest configuration for monorepo test execution."""

from pathlib import Path
import sys

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.core.rate_limit import login_rate_limiter  # noqa: E402
from app.db.session import reset_db_state  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_backend_state() -> None:
    """Ensure cached settings, DB engines, and rate limiters do not leak across tests."""
    get_settings.cache_clear()
    reset_db_state()
    login_rate_limiter.clear_all()
    yield
    login_rate_limiter.clear_all()
    reset_db_state()
    get_settings.cache_clear()
