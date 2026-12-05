"""Safe configuration tests for .env resolution, placeholder protection, and URL parsing."""

from pathlib import Path

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy.engine import make_url

from app.core.config import REPO_ROOT_ENV, Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"


def test_repo_root_env_path_is_consistent_from_root_and_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Settings resolves the exact same project-root .env regardless of working directory."""
    expected_env = REPO_ROOT / ".env"
    assert REPO_ROOT_ENV == expected_env

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)

    monkeypatch.chdir(REPO_ROOT)
    get_settings.cache_clear()
    root_settings = get_settings()

    monkeypatch.chdir(BACKEND_DIR)
    get_settings.cache_clear()
    backend_settings = get_settings()

    assert root_settings.database_url == backend_settings.database_url

    if expected_env.exists():
        parsed = make_url(root_settings.require_database_url())
        assert parsed.username == "postgres"
        assert parsed.host == "localhost"
        assert parsed.port == 5432
        assert parsed.database == "agentflow"


def test_placeholder_env_var_does_not_override_dotenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A shell env var with template placeholders must not override valid .env settings."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        'DATABASE_URL="postgresql+psycopg://postgres:dummy_test_value@localhost:5432/agentflow"\n',
        encoding="utf-8",
    )

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://<username>:<password>@localhost:5432/agentflow",
    )
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    get_settings.cache_clear()

    parsed = make_url(get_settings().require_database_url())
    assert parsed.username == "postgres"
    assert parsed.host == "localhost"
    assert parsed.database == "agentflow"


def test_placeholder_in_dotenv_raises_clear_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Template placeholders inside .env produce a clear ValidationError."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        'DATABASE_URL="postgresql+psycopg://<username>:<password>@localhost:5432/agentflow"\n',
        encoding="utf-8",
    )

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="template placeholders"):
        get_settings()


def test_unencoded_at_sign_in_password_preserves_host_and_username(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unencoded `@` inside the DB password must not corrupt username or host."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        'DATABASE_URL="postgresql+psycopg://postgres:part1@part2@localhost:5432/agentflow"\n',
        encoding="utf-8",
    )

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    get_settings.cache_clear()

    parsed = make_url(get_settings().require_database_url())
    assert parsed.username == "postgres"
    assert parsed.host == "localhost"
    assert parsed.port == 5432
    assert parsed.database == "agentflow"


def test_alembic_uses_shared_settings_when_sqlalchemy_url_unset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Alembic offline SQL generation resolves Settings from .env and ignores placeholder env vars."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        'DATABASE_URL="postgresql+psycopg://postgres:part1@part2@localhost:5432/agentflow"\n',
        encoding="utf-8",
    )

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://<username>:<password>@localhost:5432/agentflow",
    )
    monkeypatch.delenv("AGENTFLOW_DATABASE_URL", raising=False)
    monkeypatch.setitem(Settings.model_config, "env_file", env_file)
    get_settings.cache_clear()

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", "")

    # Offline mode (`sql=True`) executes env.py without connecting or mutating any DB.
    command.upgrade(cfg, "head", sql=True)

    parsed = make_url(get_settings().require_database_url())
    assert parsed.username == "postgres"
    assert parsed.host == "localhost"
