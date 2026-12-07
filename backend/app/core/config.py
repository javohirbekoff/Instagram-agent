"""Application settings loaded from environment variables (Railway Variables / .env)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_database_url(url: str) -> str:
    """Railway gives ``postgresql://`` / ``postgres://``; we always use the psycopg 3 driver."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_env: Literal["development", "production", "test"] = "development"
    app_base_url: str = "http://localhost:3000"
    frontend_origin: str = "http://localhost:3000"
    timezone: str = "Asia/Tashkent"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/xasan"
    redis_url: str = "redis://localhost:6379/0"
    db_pool_size: int = Field(default=5, ge=1, le=50)
    db_max_overflow: int = Field(default=5, ge=0, le=50)

    session_secret: SecretStr = SecretStr("")
    session_idle_minutes: int = Field(default=30, ge=5, le=24 * 60)
    session_absolute_hours: int = Field(default=12, ge=1, le=24 * 30)
    token_encryption_keys: SecretStr = SecretStr("")

    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_redirect_uri: str = "http://localhost:3000/api/v1/auth/google/callback"
    google_admin_email: str = ""

    auth_rate_limit_per_minute: int = 10

    @field_validator("database_url")
    @classmethod
    def _normalize_db(cls, v: str) -> str:
        return normalize_database_url(v)

    @field_validator("google_admin_email")
    @classmethod
    def _normalize_email(cls, v: str) -> str:
        return v.strip().lower()

    @model_validator(mode="after")
    def _production_requirements(self) -> Settings:
        if self.app_env != "production":
            return self
        missing: list[str] = []
        if len(self.session_secret.get_secret_value()) < 32:
            missing.append("SESSION_SECRET (>=32 chars)")
        if not self.token_encryption_keys.get_secret_value():
            missing.append("TOKEN_ENCRYPTION_KEYS")
        if not self.google_client_id or not self.google_client_secret.get_secret_value():
            missing.append("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET")
        if not self.google_admin_email:
            missing.append("GOOGLE_ADMIN_EMAIL")
        if not self.google_redirect_uri.startswith("https://"):
            missing.append("GOOGLE_REDIRECT_URI must be https in production")
        if missing:
            raise ValueError("Invalid production configuration: " + ", ".join(missing))
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def cookie_secure(self) -> bool:
        return self.app_base_url.startswith("https://")

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    return Settings()
