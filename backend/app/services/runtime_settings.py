"""Keys and options the admin enters on the website (stored in ``system_settings``).

Secrets are encrypted with MultiFernet (TOKEN_ENCRYPTION_KEYS). Values saved on the website
override environment variables; deleting a value falls back to the environment again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, parse_email_list
from app.core.crypto import CryptoError, TokenCipher
from app.core.errors import ValidationFailed
from app.models import SystemSetting


@dataclass(frozen=True, slots=True)
class FieldSpec:
    key: str
    label: str
    secret: bool
    group: str
    pattern: str | None = None
    choices: tuple[str, ...] | None = None
    help: str = ""


FIELDS: tuple[FieldSpec, ...] = (
    FieldSpec("google_admin_emails", "Qo'shimcha admin Google akkauntlari", False, "access",
              help="Saytga Super Admin sifatida kira oladigan Gmail manzillar, vergul bilan: "
                   "a@gmail.com, b@gmail.com. Serverdagi GOOGLE_ADMIN_EMAIL har doim kira oladi"),
    FieldSpec("llm_provider", "Qaysi AI ishlatilsin", False, "ai",
              choices=("auto", "claude_code", "anthropic", "openai", "gemini"),
              help="auto = ulangan birinchi provider (Claude obunasi yoqilgan bo'lsa — u)"),
    FieldSpec("claude_code_enabled", "Claude obunasi (Pro/Max) orqali ishlash", False, "ai",
              choices=("off", "on"),
              help="Kompyuterda Claude Code o'rnatilgan va Pro akkaunt bilan kirilgan bo'lishi kerak"),
    FieldSpec("claude_code_model", "Claude obunasi modeli (ixtiyoriy)", False, "ai",
              r"^[\w.\-:/]{2,100}$", help="Bo'sh = obunangizdagi standart model; masalan: sonnet, opus"),
    FieldSpec("claude_code_oauth_token", "Claude Code token (faqat serverda)", True, "ai",
              help="Railway uchun: kompyuterda `claude setup-token` buyrug'i beradi. Lokal uchun shart emas"),
    FieldSpec("anthropic_api_key", "Claude API key", True, "ai", help="console.anthropic.com → API Keys"),
    FieldSpec("anthropic_model", "Claude model", False, "ai", r"^[\w.\-:/]{2,100}$",
              help="docs.claude.com → Models"),
    FieldSpec("openai_api_key", "ChatGPT (OpenAI) API key", True, "ai", help="platform.openai.com → API keys"),
    FieldSpec("openai_model", "ChatGPT model", False, "ai", r"^[\w.\-:/]{2,100}$",
              help="platform.openai.com/docs/models"),
    FieldSpec("gemini_api_key", "Gemini API key", True, "ai", help="aistudio.google.com → Get API key"),
    FieldSpec("gemini_model", "Gemini model", False, "ai", r"^[\w.\-:/]{2,100}$",
              help="ai.google.dev/gemini-api/docs/models"),
    FieldSpec("meta_app_id", "Meta App ID", False, "meta", r"^\d{5,30}$", help="App settings → Basic"),
    FieldSpec("meta_app_secret", "Meta App Secret", True, "meta", help="App settings → Basic"),
    FieldSpec("meta_login_url", "Unified Login URL", False, "meta", r"^https://[^\s]{10,2000}$",
              help="Use cases → Instagram → API setup with Unified login → configuration → Login URL"),
    FieldSpec("meta_graph_api_version", "Graph API versiyasi", False, "meta", r"^v\d{1,3}\.\d$",
              help="masalan v26.0 (Meta changelog)"),
    FieldSpec("s3_endpoint_url", "S3 endpoint URL", False, "storage", r"^https://[^\s]{5,500}$",
              help="Cloudflare R2: https://<account_id>.r2.cloudflarestorage.com"),
    FieldSpec("s3_bucket", "Bucket nomi", False, "storage", r"^[a-z0-9.\-]{3,63}$"),
    FieldSpec("s3_access_key_id", "Access Key ID", False, "storage", r"^[\w\-]{8,200}$"),
    FieldSpec("s3_secret_access_key", "Secret Access Key", True, "storage"),
    FieldSpec("s3_public_base_url", "Public URL", False, "storage", r"^https://[^\s]{5,500}$",
              help="R2: bucket → Settings → Public access (r2.dev yoki o'z domeningiz)"),
)
FIELDS_BY_KEY = {f.key: f for f in FIELDS}
_PREFIX = "rt."


def _cipher(base: Settings) -> TokenCipher:
    try:
        return TokenCipher(base.token_encryption_keys.get_secret_value())
    except CryptoError as exc:
        raise ValidationFailed("TOKEN_ENCRYPTION_KEYS is not configured on the server") from exc


def validate_value(spec: FieldSpec, value: str) -> str:
    value = value.strip()
    if len(value) > 4000:
        raise ValidationFailed(f"{spec.label}: too long")
    if spec.choices and value not in spec.choices:
        raise ValidationFailed(f"{spec.label}: must be one of {', '.join(spec.choices)}")
    if spec.pattern and not re.fullmatch(spec.pattern, value):
        raise ValidationFailed(f"{spec.label}: invalid format")
    if spec.key == "google_admin_emails":
        try:
            emails = parse_email_list(value)
        except ValueError as exc:
            raise ValidationFailed(f"{spec.label}: {exc}") from exc
        if len(emails) > 20:
            raise ValidationFailed(f"{spec.label}: ko'pi bilan 20 ta akkaunt")
        value = ", ".join(emails)
    return value


async def load_overrides(db: AsyncSession, base: Settings) -> dict[str, str]:
    rows = (await db.execute(
        select(SystemSetting).where(SystemSetting.key.startswith(_PREFIX))
    )).scalars().all()
    out: dict[str, str] = {}
    cipher: TokenCipher | None = None
    for row in rows:
        key = row.key[len(_PREFIX):]
        if key not in FIELDS_BY_KEY:
            continue
        if row.is_secret and row.value_encrypted is not None:
            cipher = cipher or _cipher(base)
            try:
                out[key] = cipher.decrypt(row.value_encrypted)
            except CryptoError:
                continue  # rotated-out key: treat as not set (admin re-enters it)
        elif isinstance(row.value, str):
            out[key] = row.value
    return out


def apply_overrides(base: Settings, overrides: dict[str, str]) -> Settings:
    update: dict[str, Any] = {}
    for key, value in overrides.items():
        update[key] = SecretStr(value) if FIELDS_BY_KEY[key].secret else value
    return base.model_copy(update=update)


async def effective_settings(db: AsyncSession, base: Settings) -> Settings:
    return apply_overrides(base, await load_overrides(db, base))


async def save_values(db: AsyncSession, base: Settings, values: dict[str, str | None],
                      user_id: Any) -> list[str]:
    """Upsert (value) or delete (None/empty). Returns the changed keys (never values)."""
    changed: list[str] = []
    for key, raw in values.items():
        spec = FIELDS_BY_KEY.get(key)
        if spec is None:
            raise ValidationFailed(f"Unknown setting: {key}")
        row = (await db.execute(
            select(SystemSetting).where(SystemSetting.key == _PREFIX + key)
        )).scalar_one_or_none()
        if raw is None or raw.strip() == "":
            if row is not None:
                await db.delete(row)
                changed.append(key)
            continue
        value = validate_value(spec, raw)
        if row is None:
            row = SystemSetting(key=_PREFIX + key, is_secret=spec.secret)
            db.add(row)
        row.is_secret = spec.secret
        row.updated_by_user_id = user_id
        if spec.secret:
            row.value = None
            row.value_encrypted = _cipher(base).encrypt(value)
        else:
            row.value = value
            row.value_encrypted = None
        changed.append(key)
    return changed


def describe(base: Settings, overrides: dict[str, str]) -> list[dict[str, Any]]:
    """Status for the UI. Secret values are NEVER returned."""
    out = []
    for f in FIELDS:
        env_val = getattr(base, f.key, "")
        env_val = env_val.get_secret_value() if isinstance(env_val, SecretStr) else str(env_val or "")
        if f.key in ("llm_provider", "claude_code_enabled") and env_val in ("auto", "off") \
                and f.key not in overrides:
            env_val = ""
        source = "site" if f.key in overrides else ("env" if env_val else None)
        current = overrides.get(f.key, env_val)
        out.append({
            "key": f.key, "label": f.label, "group": f.group, "secret": f.secret,
            "choices": list(f.choices) if f.choices else None, "help": f.help,
            "is_set": bool(current), "source": source,
            "value": None if f.secret else (current or None),
        })
    return out
