"""Application settings loaded from environment variables (Railway Variables / .env)."""

from __future__ import annotations

import re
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


_EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")


def parse_email_list(raw: str | None) -> list[str]:
    """``"A@x.com, b@y.com;c@z.com"`` -> ``["a@x.com", "b@y.com", "c@z.com"]`` (deduplicated).

    Raises ValueError on anything that is not an e-mail, so a typo never silently locks
    the owner out.
    """
    out: list[str] = []
    for part in re.split(r"[\s,;]+", raw or ""):
        email = part.strip().lower()
        if not email:
            continue
        if not _EMAIL_RE.fullmatch(email):
            raise ValueError(f"Not an e-mail address: {email!r}")
        if email not in out:
            out.append(email)
    return out


# Used when no "Graph API versiyasi" is set (Meta supports each version for ~2 years).
DEFAULT_GRAPH_VERSION = "v26.0"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    app_env: Literal["development", "production", "test"] = "development"
    app_base_url: str = "http://localhost:3000"
    frontend_origin: str = ""  # empty = same as APP_BASE_URL (dashboard served by the API)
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
    google_redirect_uri: str = ""  # empty = APP_BASE_URL + /api/v1/auth/google/callback
    # One or more Google accounts that sign in as Super Admin, separated by commas:
    #   GOOGLE_ADMIN_EMAIL=me@gmail.com,another@gmail.com
    # More accounts can also be added on the website (API kalitlar -> Kirish).
    google_admin_email: str = ""
    # Extra Super Admin accounts saved on the website (also settable as GOOGLE_ADMIN_EMAILS).
    google_admin_emails: str = ""

    auth_rate_limit_per_minute: int = 10

    # ---- AI text providers (any one is enough; empty key = "not connected") ----
    llm_provider: Literal["auto", "claude_code", "anthropic", "openai", "gemini"] = "auto"
    # Claude subscription (Pro/Max) through the official Claude Code CLI (`claude -p`).
    claude_code_enabled: Literal["off", "on"] = "off"
    claude_code_path: str = "claude"
    claude_code_model: str = ""  # empty = the plan's default model; or an alias like "sonnet"
    claude_code_oauth_token: SecretStr = SecretStr("")  # from `claude setup-token` (servers)
    # The CLI starts a fresh process per call and writes a long JSON answer (29 hooks):
    # it needs more time than a plain HTTP API call.
    claude_code_timeout_seconds: float = Field(default=300, ge=30, le=1200)
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = ""
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = ""
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""
    ai_timeout_seconds: float = Field(default=120, ge=5, le=600)
    ai_max_retries: int = Field(default=3, ge=0, le=6)
    ai_max_output_tokens: int = Field(default=4000, ge=256, le=32000)

    # ---- Meta (Instagram API with Unified Login) ----
    meta_app_id: str = ""
    meta_app_secret: SecretStr = SecretStr("")
    meta_redirect_uri: str = ""  # empty = APP_BASE_URL + /api/v1/instagram/oauth/callback
    meta_login_url: str = ""  # "Login URL" copied from the Unified Login configuration
    meta_login_scopes: str = ""  # empty = UNIFIED_SCOPES; comma list of permissions to ask for
    # Instagram API with Instagram Login (Business Login for Instagram): its own app id/secret
    # from App Dashboard → Instagram → API setup with Instagram login → Business login settings.
    instagram_app_id: str = ""
    instagram_app_secret: SecretStr = SecretStr("")
    meta_graph_api_version: str = ""  # empty = DEFAULT_GRAPH_VERSION
    # Background scheduler inside the API process (publishes scheduled posts, refreshes tokens).
    scheduler_enabled: bool = True
    scheduler_interval_seconds: int = Field(default=30, ge=10, le=600)

    # ---- Autopilot: the agent plans, creates, publishes and analyses content by itself ----
    # Every value can also be changed on the website (Avtopilot page); see services/autopilot.py
    # for the hard safety limits that clamp whatever is entered.
    autopilot_enabled: Literal["off", "on"] = "on"
    autopilot_niche: str = ""  # what the account is about; empty = taken from the IG bio
    autopilot_audience: str = ""
    autopilot_language: Literal["uz", "ru", "en"] = "uz"
    autopilot_brand_voice: str = ""
    autopilot_banned_topics: str = ""  # comma separated
    autopilot_cta: str = ""
    autopilot_posts_per_day: int = Field(default=1, ge=0, le=3)
    autopilot_reels_per_day: int = Field(default=1, ge=0, le=2)
    autopilot_stories_per_day: int = Field(default=1, ge=0, le=5)
    autopilot_window: str = "09:00-21:00"  # local time (TIMEZONE) when publishing is allowed
    autopilot_min_gap_minutes: int = Field(default=180, ge=60, le=24 * 60)
    autopilot_min_quality: int = Field(default=70, ge=40, le=95)
    autopilot_interval_seconds: int = Field(default=60, ge=20, le=3600)

    # ---- Auto-replies: the agent answers comments and Direct messages (services/replies.py) ----
    replies_comments: Literal["off", "on"] = "on"
    replies_dms: Literal["off", "on"] = "on"
    replies_knowledge: str = ""  # facts the agent may use: prices, address, hours, links, FAQ
    replies_per_hour: int = Field(default=30, ge=0, le=60)
    replies_interval_seconds: int = Field(default=120, ge=30, le=3600)

    # ---- AI media: the agent generates photos and video clips itself (integrations/media_ai) ----
    ai_media: Literal["off", "on"] = "on"  # on = the agent makes its own pictures/clips
    # claude = the Claude subscription draws SVG illustrations (no API key); openai/gemini = paid
    ai_image_provider: Literal["auto", "claude", "openai", "gemini"] = "claude"
    ai_image_model_openai: str = "gpt-image-1.5"
    ai_image_model_gemini: str = "gemini-3.1-flash-image"
    ai_video_model: str = "gemini-omni-1.1-flash"
    ai_images_per_day: int = Field(default=6, ge=0, le=20)
    ai_videos_per_day: int = Field(default=1, ge=0, le=5)
    # Uzbek narrator for Reels (Azure AI Speech, uz-UZ neural voices). Empty key = music only.
    azure_speech_key: SecretStr = SecretStr("")
    azure_speech_region: str = ""  # e.g. eastus, westeurope (the Speech resource's region)
    reels_voice: Literal["madina", "sardor", "gemini", "mine", "off"] = "madina"
    gemini_tts_model: str = "gemini-3.8-flash-tts"  # "gemini": needs GEMINI_API_KEY
    gemini_tts_voice: str = "Kore"
    # "mine": the owner's own cloned voice (ElevenLabs Instant Voice Cloning)
    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_voice_id: str = ""  # set by «Ovozimni yuklash» on the keys page
    elevenlabs_model: str = "eleven_v3"  # speaks Uzbek

    # ---- S3-compatible storage ----
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: SecretStr = SecretStr("")
    s3_public_base_url: str = ""
    s3_region: str = "auto"

    @field_validator("database_url")
    @classmethod
    def _normalize_db(cls, v: str) -> str:
        return normalize_database_url(v)

    @field_validator("google_admin_email", "google_admin_emails")
    @classmethod
    def _normalize_email(cls, v: str) -> str:
        return ",".join(parse_email_list(v))

    @model_validator(mode="after")
    def _derive_urls(self) -> Settings:
        base = self.app_base_url.rstrip("/")
        if not self.frontend_origin:
            self.frontend_origin = base
        if not self.google_redirect_uri:
            self.google_redirect_uri = base + "/api/v1/auth/google/callback"
        if not self.meta_redirect_uri:
            self.meta_redirect_uri = base + "/api/v1/instagram/oauth/callback"
        if not self.meta_graph_api_version.strip():
            self.meta_graph_api_version = DEFAULT_GRAPH_VERSION
        return self

    @model_validator(mode="after")
    def _production_requirements(self) -> Settings:
        if self.app_env != "production":
            return self
        missing: list[str] = []
        if not self.token_encryption_keys.get_secret_value():
            missing.append("TOKEN_ENCRYPTION_KEYS")
        if not self.google_client_id or not self.google_client_secret.get_secret_value():
            missing.append("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET")
        if not self.admin_emails:
            missing.append("GOOGLE_ADMIN_EMAIL")
        if not self.google_redirect_uri.startswith("https://"):
            missing.append("APP_BASE_URL / GOOGLE_REDIRECT_URI must be https in production")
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
    def admin_emails(self) -> frozenset[str]:
        """All Google accounts allowed to sign in as Super Admin (env + website)."""
        return frozenset(parse_email_list(self.google_admin_email)
                         + parse_email_list(self.google_admin_emails))

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret.get_secret_value())


@lru_cache
def get_settings() -> Settings:
    return Settings()
