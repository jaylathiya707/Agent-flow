"""Application settings loaded from environment variables and root .env."""

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import (
    BaseSettings,
    NoDecode,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

# Authoritative project root `.env` path regardless of working directory.
REPO_ROOT_ENV = Path(__file__).resolve().parents[3] / ".env"

_PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "<username>",
    "<password>",
    "<database>",
    "<host>",
    "<port>",
    "<jwt-secret>",
    "<secret>",
    "<llm-api-key>",
    "<workflow-encryption-key>",
    "<encryption-key>",
)


def _contains_placeholder(value: str) -> bool:
    """Return True if a configuration value still contains template placeholders."""
    lowered = value.lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


def _normalize_authority_at_signs(url: str) -> str:
    """Percent-encode unencoded `@` characters inside the password part of a DB URL.

    If a password contains a literal `@`, standard URL parsers split at the first
    `@` and misread the remainder as the hostname. Splitting the authority on the
    final `@` preserves the real hostname and safely encodes `@` as `%40`.
    """
    if "://" not in url:
        return url

    scheme, rest = url.split("://", 1)
    sep_index = len(rest)
    for sep in ("/", "?", "#"):
        idx = rest.find(sep)
        if idx != -1 and idx < sep_index:
            sep_index = idx

    authority = rest[:sep_index]
    suffix = rest[sep_index:]

    if authority.count("@") <= 1:
        return url

    userinfo, host_port = authority.rsplit("@", 1)
    if ":" in userinfo:
        username, password = userinfo.split(":", 1)
        userinfo = f"{username}:{password.replace('@', '%40')}"
    else:
        userinfo = userinfo.replace("@", "%40")

    return f"{scheme}://{userinfo}@{host_port}{suffix}"


class _FilteredEnvSettingsSource(PydanticBaseSettingsSource):
    """Wrap env source so blank/placeholder DATABASE_URL or JWT env vars do not shadow .env."""

    _PROTECTED_KEYS: tuple[tuple[str, ...], ...] = (
        ("database_url", "DATABASE_URL", "AGENTFLOW_DATABASE_URL"),
        ("jwt_secret_key", "JWT_SECRET_KEY", "AGENTFLOW_JWT_SECRET_KEY"),
        (
            "workflow_encryption_key",
            "WORKFLOW_ENCRYPTION_KEY",
            "AGENTFLOW_WORKFLOW_ENCRYPTION_KEY",
        ),
        ("web_search_api_key", "WEB_SEARCH_API_KEY", "AGENTFLOW_WEB_SEARCH_API_KEY"),
        ("web_search_provider", "AGENTFLOW_WEB_SEARCH_PROVIDER"),
    )

    def __init__(self, wrapped: PydanticBaseSettingsSource) -> None:
        super().__init__(wrapped.settings_cls)
        self._wrapped = wrapped

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        value, field_key, is_complex = self._wrapped.get_field_value(field, field_name)
        if (
            field_name
            in {
                "database_url",
                "jwt_secret_key",
                "workflow_encryption_key",
                "web_search_api_key",
                "web_search_provider",
            }
            and isinstance(value, str)
        ):
            if not value.strip() or _contains_placeholder(value):
                return None, field_key, False
        return value, field_key, is_complex

    def __call__(self) -> dict[str, Any]:
        data = dict(self._wrapped())
        for key_group in self._PROTECTED_KEYS:
            for key in key_group:
                val = data.get(key)
                if isinstance(val, str) and (not val.strip() or _contains_placeholder(val)):
                    data.pop(key, None)
        return data


class Settings(BaseSettings):
    """Typed runtime configuration for the AgentFlow backend."""

    app_name: str = "AgentFlow API"
    app_version: str = "0.1.0"
    environment: str = "development"
    api_prefix: str = "/api"
    cors_origins: Annotated[list[str], NoDecode] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]

    # Database settings (loaded from env / root .env; never hardcode credentials)
    database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices("AGENTFLOW_DATABASE_URL", "DATABASE_URL"),
    )
    db_echo: bool = False
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_pre_ping: bool = True
    db_connect_timeout: int = 5

    # Authentication & JWT settings (never hardcode JWT secrets)
    jwt_secret_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("AGENTFLOW_JWT_SECRET_KEY", "JWT_SECRET_KEY"),
    )
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 7
    refresh_cookie_name: str = "agentflow_refresh_token"
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    refresh_cookie_path: str = "/api/auth"
    login_rate_limit_max_attempts: int = 5
    login_rate_limit_window_seconds: int = 60

    # LLM & Planner settings (Phase 5; never hardcode API keys)
    llm_provider: str = "fallback"
    llm_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("AGENTFLOW_LLM_API_KEY", "LLM_API_KEY"),
    )
    llm_base_url: str = "https://api.openai.com/v1"
    llm_model: str = "gpt-4o-mini"
    llm_timeout_seconds: float = 20.0
    planner_max_tasks_limit: int = 30

    # Execution Agent settings (Phase 6B; sandboxed workspace + retry bounds)
    execution_workspace_root: str | None = None
    execution_max_file_bytes: int = 65536
    execution_default_max_retries: int = 3

    # RAG & Long-Term Memory settings (Phase 8; never hardcode paid API keys)
    embedding_provider: str = "none"
    embedding_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("AGENTFLOW_EMBEDDING_API_KEY", "EMBEDDING_API_KEY"),
    )
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    embedding_timeout_seconds: float = 20.0
    rag_storage_dir: str | None = None
    rag_max_file_bytes: int = 10 * 1024 * 1024
    rag_chunk_size: int = 1000
    rag_chunk_overlap: int = 150
    rag_default_top_k: int = 5

    # External Tool Integration settings (Phase 9; never hardcode search/API credentials)
    web_search_provider: str = "none"
    web_search_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("AGENTFLOW_WEB_SEARCH_API_KEY", "WEB_SEARCH_API_KEY"),
    )
    web_search_base_url: str | None = None
    http_tool_allowed_hosts: Annotated[list[str], NoDecode] = Field(default_factory=list)
    http_tool_allowed_ports: Annotated[tuple[int, ...], NoDecode] = (80, 443)
    http_tool_max_response_bytes: int = 262144
    external_tool_timeout_seconds: float = 10.0

    # Workflow secret encryption key (Phase 9 Security Remediation; AES-256-GCM at rest)
    workflow_encryption_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "AGENTFLOW_WORKFLOW_ENCRYPTION_KEY",
            "WORKFLOW_ENCRYPTION_KEY",
        ),
    )
    # Phase 11 operational authorization allowlist for system circuit-breaker controls
    reliability_admin_emails: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias=AliasChoices(
            "AGENTFLOW_RELIABILITY_ADMIN_EMAILS",
            "RELIABILITY_ADMIN_EMAILS",
        ),
    )

    model_config = SettingsConfigDict(
        env_file=REPO_ROOT_ENV,
        env_file_encoding="utf-8",
        env_prefix="AGENTFLOW_",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Prevent blank or placeholder OS env vars from overriding root .env."""
        return (
            init_settings,
            _FilteredEnvSettingsSource(env_settings),
            dotenv_settings,
            file_secret_settings,
        )

    @field_validator(
        "cors_origins",
        "http_tool_allowed_hosts",
        "reliability_admin_emails",
        mode="before",
    )
    @classmethod
    def parse_cors_origins(cls, value: str | list[str]) -> list[str]:
        """Support comma-separated origins/hosts/emails in environment variables."""
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value or []

    def is_reliability_admin(self, email: str | None) -> bool:
        """Return True only when the normalized email matches the configured admin allowlist."""
        if not email or not self.reliability_admin_emails:
            return False
        normalized = email.strip().lower()
        return any(item.strip().lower() == normalized for item in self.reliability_admin_emails if item.strip())

    @field_validator("http_tool_allowed_ports", mode="before")
    @classmethod
    def parse_allowed_ports(cls, value: str | tuple[int, ...] | list[int]) -> tuple[int, ...]:
        """Parse comma-separated allowed HTTP destination ports."""
        if isinstance(value, str):
            ports = [int(p.strip()) for p in value.split(",") if p.strip()]
            return tuple(ports) if ports else (80, 443)
        return tuple(int(p) for p in value) if value else (80, 443)

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str | None) -> str | None:
        """Normalize database URL, reject template placeholders, and handle `@` in passwords."""
        if not isinstance(value, str):
            return value

        stripped = value.strip()
        if not stripped:
            return None

        if _contains_placeholder(stripped):
            raise ValueError(
                "Database URL contains template placeholders (<username>, <password>, or "
                "<database>). Update your root .env file with valid PostgreSQL credentials."
            )

        return _normalize_authority_at_signs(stripped)

    @field_validator("jwt_secret_key", mode="before")
    @classmethod
    def normalize_jwt_secret_key(cls, value: str | None) -> str | None:
        """Normalize JWT secret key and reject template placeholders."""
        if not isinstance(value, str):
            return value

        stripped = value.strip()
        if not stripped:
            return None

        if _contains_placeholder(stripped):
            raise ValueError(
                "JWT secret key contains a template placeholder. Generate a strong secret "
                "and set AGENTFLOW_JWT_SECRET_KEY in your root .env file."
            )

        return stripped

    @field_validator("llm_api_key", "web_search_api_key", mode="before")
    @classmethod
    def normalize_llm_api_key(cls, value: str | None) -> str | None:
        """Treat blank or template-placeholder external API keys as unset."""
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if not stripped or _contains_placeholder(stripped):
            return None
        return stripped

    @field_validator("workflow_encryption_key", mode="before")
    @classmethod
    def normalize_workflow_encryption_key(cls, value: str | None) -> str | None:
        """Normalize workflow encryption key and reject template placeholders."""
        if not isinstance(value, str):
            return value
        stripped = value.strip()
        if not stripped:
            return None
        if _contains_placeholder(stripped):
            raise ValueError(
                "Workflow encryption key contains a template placeholder. "
                "Set AGENTFLOW_WORKFLOW_ENCRYPTION_KEY in your environment or .env file."
            )
        return stripped

    def require_database_url(self) -> str:
        """Return the configured database URL or raise a clear configuration error."""
        if not self.database_url:
            raise ValueError(
                "Database URL is not configured. Set DATABASE_URL or "
                "AGENTFLOW_DATABASE_URL in your environment or root .env file."
            )
        return self.database_url

    def require_jwt_secret_key(self) -> str:
        """Return the configured JWT secret key or raise a clear configuration error."""
        if not self.jwt_secret_key:
            raise ValueError(
                "JWT secret key is not configured. Set AGENTFLOW_JWT_SECRET_KEY or "
                "JWT_SECRET_KEY in your environment or root .env file."
            )
        return self.jwt_secret_key

    def require_workflow_encryption_key(self) -> str:
        """Validate and return the dedicated workflow AES-256-GCM encryption key (fail-closed)."""
        from ai_engine.orchestration.secret_crypto import (
            WorkflowEncryptionKeyError,
            derive_aes256_key,
        )

        try:
            derive_aes256_key(self.workflow_encryption_key)
        except WorkflowEncryptionKeyError as exc:
            raise ValueError(str(exc)) from exc
        assert self.workflow_encryption_key is not None
        return self.workflow_encryption_key


def _get_env_cache_key() -> tuple[str | None, int | None]:
    """Return (env_file_path, mtime_ns) so edits to .env invalidate cached settings."""
    env_file = Settings.model_config.get("env_file")
    if isinstance(env_file, (str, Path)):
        path = Path(env_file)
        if path.is_file():
            return str(path), path.stat().st_mtime_ns
        return str(path), None
    return None, None


@lru_cache(maxsize=4)
def _load_settings_cached(
    _env_path: str | None,
    _env_mtime_ns: int | None,
) -> Settings:
    """Load Settings cached per (.env path, modification timestamp)."""
    return Settings()


def get_settings() -> Settings:
    """Return a cached Settings instance that refreshes when .env changes."""
    env_path, env_mtime_ns = _get_env_cache_key()
    return _load_settings_cached(env_path, env_mtime_ns)


get_settings.cache_clear = _load_settings_cached.cache_clear  # type: ignore[attr-defined]
