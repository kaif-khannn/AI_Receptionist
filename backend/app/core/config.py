"""Application settings, loaded from environment variables and an optional .env file."""

from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "HVAC AI Receptionist"
    environment: Environment = Environment.LOCAL
    log_level: str = "INFO"

    # Comma-separated list of allowed dashboard origins, e.g. "http://a.com,http://b.com".
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:5173"]
    )

    # Runtime connection: a NON-owner role, so Postgres row-level security always applies.
    database_url: SecretStr | None = None
    # Owner role, direct connection. Used only by Alembic migrations.
    migrations_database_url: SecretStr | None = None
    # Name of the runtime role that migrations grant table privileges to.
    app_db_role: str = Field(default="app_user", pattern=r"^[a-z_][a-z0-9_]{0,62}$")

    # Signs session tokens. Required for auth; rotate to invalidate every session.
    secret_key: SecretStr | None = None
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 30
    allow_public_signup: bool = True
    max_failed_logins: int = 5
    lockout_minutes: int = 15

    sentry_dsn: SecretStr | None = None

    # ---- Voice (Vapi) ----
    # Shared secret Vapi sends with every webhook ("Authorization: Bearer <secret>").
    # Voice routes answer 503 until it is set.
    vapi_webhook_secret: SecretStr | None = None
    # Vapi PRIVATE API key. Only the setup scripts use it (to create/update assistants);
    # the running API never calls Vapi's REST API.
    vapi_api_key: SecretStr | None = None
    # Vapi PUBLIC key (made for browsers). Only the local /dev/voice-test page uses it.
    vapi_public_key: str | None = None
    # Public HTTPS base URL Vapi reaches us on (tunnel URL locally), no trailing slash.
    public_base_url: str | None = Field(default=None, pattern=r"^https?://[^/\s]+(/[^\s]*)?$")
    voice_model_provider: str = "openai"
    voice_model: str = "gpt-4o-mini"
    # Per-number call-setup cache. Edits invalidate it immediately on this instance;
    # the TTL bounds staleness when several instances run.
    voice_config_cache_ttl_s: int = Field(default=60, ge=0, le=3600)

    # ---- Email (owner notifications) ----
    # "console" writes emails to MAIL_DIR and logs them (no account needed);
    # "resend" sends through Resend's API (free tier: verify a sender domain first).
    email_backend: Literal["console", "resend"] = "console"
    resend_api_key: SecretStr | None = None
    email_from: str = "AI Receptionist <onboarding@resend.dev>"
    mail_dir: str = ".mail"

    # ---- Worker ----
    worker_poll_interval_s: float = Field(default=2.0, gt=0, le=60)
    worker_max_attempts: int = Field(default=8, ge=1, le=50)

    @field_validator("public_base_url")
    @classmethod
    def _strip_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @property
    def is_production(self) -> bool:
        return self.environment == Environment.PRODUCTION

    @property
    def docs_enabled(self) -> bool:
        return not self.is_production

    @property
    def secure_cookies(self) -> bool:
        """Local dev runs on http://localhost, everything else is HTTPS-only."""
        return self.environment not in (Environment.LOCAL, Environment.TEST)


@lru_cache
def get_settings() -> Settings:
    return Settings()
