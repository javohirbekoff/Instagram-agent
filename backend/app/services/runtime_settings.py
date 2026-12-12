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

KNOWLEDGE_MAX = 30_000  # «Agent biladigan ma'lumotlar»: room for a full FAQ / price list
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
              r"^[A-Za-z][\w.\-:/\[\]]{1,99}$",
              help="Odatda bo'sh qoldiring (obunangizdagi standart model). Masalan: sonnet, opus. "
                   "Raqam (masalan 180) yozmang — bu model nomi emas"),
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
    FieldSpec("meta_login_scopes", "Meta ruxsatlari (ixtiyoriy)", False, "meta",
              r"^[a-z_]+(\s*,\s*[a-z_]+){0,30}$",
              help="Bo'sh = hammasi (statistika ham). Meta «Invalid Scopes: ...» desa, o'sha "
                   "ruxsatni ilovaga qo'shing yoki shu yerda ro'yxatdan olib tashlang"),
    FieldSpec("instagram_app_id", "Instagram App ID (Instagram orqali ulash)", False, "meta",
              r"^\d{5,30}$",
              help="App Dashboard → Instagram → API setup with Instagram login → Business login "
                   "settings → Instagram app ID"),
    FieldSpec("instagram_app_secret", "Instagram App Secret", True, "meta",
              help="O'sha joyda: Instagram app secret"),
    FieldSpec("meta_graph_api_version", "Graph API versiyasi", False, "meta", r"^v\d{1,3}\.\d$",
              help="masalan v26.0 (Meta changelog)"),
    FieldSpec("s3_endpoint_url", "S3 endpoint URL", False, "storage", r"^https://[^\s]{5,500}$",
              help="Cloudflare R2: https://<account_id>.r2.cloudflarestorage.com"),
    FieldSpec("s3_bucket", "Bucket nomi", False, "storage", r"^[a-z0-9.\-]{3,63}$"),
    FieldSpec("s3_access_key_id", "Access Key ID", False, "storage", r"^[\w\-]{8,200}$"),
    FieldSpec("s3_secret_access_key", "Secret Access Key", True, "storage"),
    FieldSpec("s3_public_base_url", "Public URL", False, "storage", r"^https://[^\s]{5,500}$",
              help="R2: bucket → Settings → Public access (r2.dev yoki o'z domeningiz)"),
    # ---- Autopilot (Avtopilot sahifasi) ----
    FieldSpec("autopilot_enabled", "Avtopilot", False, "autopilot", choices=("on", "off"),
              help="on = agent o'zi post, Reels va Story yaratib, joylab, natijani tahlil qiladi"),
    FieldSpec("autopilot_niche", "Akkaunt mavzusi (nisha)", False, "autopilot", r"^[^<>]{3,500}$",
              help="Masalan: ingliz tili kurslari Toshkentda. Bo'sh bo'lsa Instagram bio olinadi"),
    FieldSpec("autopilot_audience", "Auditoriya", False, "autopilot", r"^[^<>]{3,500}$",
              help="Masalan: 16–25 yoshli talabalar, IELTS ga tayyorlanayotganlar"),
    FieldSpec("autopilot_language", "Kontent tili", False, "autopilot", choices=("uz", "ru", "en")),
    FieldSpec("autopilot_brand_voice", "Uslub (brand voice)", False, "autopilot",
              r"^[^<>]{3,1000}$", help="Masalan: do'stona, qisqa, foydali, hazil bilan"),
    FieldSpec("autopilot_banned_topics", "Taqiqlangan mavzular", False, "autopilot",
              r"^[^<>]{2,1000}$", help="Vergul bilan: siyosat, din, raqobatchilar"),
    FieldSpec("autopilot_cta", "Chaqiriq (CTA)", False, "autopilot", r"^[^<>]{2,300}$",
              help="Masalan: Kursga yozilish uchun Direct'ga yozing"),
    FieldSpec("autopilot_posts_per_day", "Kuniga postlar", False, "autopilot", r"^[0-3]$",
              help="0–3 (xavfsiz chegara)"),
    FieldSpec("autopilot_reels_per_day", "Kuniga Reels", False, "autopilot", r"^[0-2]$",
              help="0–2 (xavfsiz chegara)"),
    FieldSpec("autopilot_stories_per_day", "Kuniga Story", False, "autopilot", r"^[0-5]$",
              help="0–5 (xavfsiz chegara)"),
    FieldSpec("autopilot_window", "Joylash vaqti (Toshkent)", False, "autopilot",
              r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$",
              help="Masalan 09:00-21:00 — tunda joylanmaydi"),
    FieldSpec("autopilot_min_gap_minutes", "Postlar orasidagi minimal vaqt (daqiqa)", False,
              "autopilot", r"^\d{2,4}$", help="60–1440. Feed post va Reels orasida"),
    FieldSpec("autopilot_min_quality", "Sifat chegarasi (40–95)", False, "autopilot",
              r"^\d{2}$", help="Bundan past baho olgan kontent joylanmaydi"),
    # ---- AI media (API kalitlar → AI rasm va video) ----
    FieldSpec("ai_media", "AI rasm va video", False, "media", choices=("on", "off"),
              help="on = agent rasm va videoni o'zi yaratadi. Kalit kerak emas: Claude obunangiz "
                   "illyustratsiya chizadi. Xato bo'lsa, matnli dizayn ishlatiladi"),
    FieldSpec("ai_image_provider", "Rasm va video kim yaratadi", False, "media",
              choices=("auto", "claude", "openai", "gemini"),
              help="claude = obunangiz chizadi (API kalitsiz, illyustratsiya). openai/gemini = "
                   "pullik API, fotosuratga o'xshash. auto = kalit bo'lsa API, bo'lmasa Claude"),
    FieldSpec("ai_image_model_openai", "OpenAI rasm modeli", False, "media", r"^[\w.\-:/]{2,100}$",
              help="developers.openai.com → Models → Image"),
    FieldSpec("ai_image_model_gemini", "Gemini rasm modeli", False, "media", r"^[\w.\-:/]{2,100}$",
              help="aistudio.google.com/docs/models (Nano Banana)"),
    FieldSpec("ai_video_model", "Gemini video modeli", False, "media", r"^[\w.\-:/]{2,100}$",
              help="gemini-omni-… yoki veo-… (aistudio.google.com/docs/models)"),
    FieldSpec("reels_voice", "Reels diktori (o'zbekcha ovoz)", False, "media",
              choices=("madina", "sardor", "gemini", "mine", "off"),
              help="madina = ayol ovozi, sardor = erkak ovozi (bepul, kalitsiz ishlaydi), "
                   "gemini = Gemini ovozi (AI bo'limidagi Gemini API key bilan), "
                   "mine = o'zingizning ovozingiz (ElevenLabs, pullik), off = faqat musiqa"),
    FieldSpec("gemini_tts_voice", "Gemini diktor ovozi", False, "media", r"^[A-Za-z]{2,30}$",
              help="Bo'sh = Kore (ayol). Boshqalar: Puck, Charon, Aoede, Fenrir"),
    FieldSpec("gemini_tts_model", "Gemini ovoz modeli", False, "media", r"^[\w.\-]{2,80}$",
              help="Bo'sh = gemini-3.8-flash-tts"),
    FieldSpec("azure_speech_key", "Azure Speech kaliti (ixtiyoriy)", True, "media",
              help="Shart emas: diktor kalitsiz ham ishlaydi. Kalit bo'lsa, rasmiy Azure orqali "
                   "barqarorroq. portal.azure.com → Speech (Free F0) → Keys and Endpoint → KEY 1"),
    FieldSpec("azure_speech_region", "Azure Speech region", False, "media", r"^[a-z0-9]{3,30}$",
              help="O'sha sahifadagi Location/Region, masalan: eastus, westeurope"),
    FieldSpec("elevenlabs_api_key", "ElevenLabs API kaliti (o'z ovozingiz uchun)", True, "media",
              help="elevenlabs.io → Profile → API Keys. Ovoz klonlash uchun Starter yoki undan "
                   "yuqori tarif kerak"),
    FieldSpec("elevenlabs_voice_id", "ElevenLabs ovoz ID", False, "media", r"^[A-Za-z0-9]{10,40}$",
              help="«Ovozimni yuklash» o'zi to'ldiradi"),
    FieldSpec("elevenlabs_model", "ElevenLabs modeli", False, "media", r"^[\w.\-]{2,60}$",
              help="Bo'sh = eleven_v3 (o'zbek tilida gapiradi)"),
    FieldSpec("ai_images_per_day", "Kuniga AI rasm (0–20)", False, "media", r"^\d{1,2}$",
              help="Xarajatni cheklash uchun"),
    FieldSpec("ai_videos_per_day", "Kuniga AI video (0–5)", False, "media", r"^\d$",
              help="Har bir video pullik (taxminan $0.5–1). 0 = Reels matnli video bo'ladi"),
    # ---- Auto-replies (Javoblar sahifasi) ----
    FieldSpec("replies_comments", "Izohlarga avtomatik javob", False, "replies",
              choices=("on", "off"), help="on = agent postlaringizdagi yangi izohlarga javob yozadi"),
    FieldSpec("replies_dms", "Direct xabarlarga avtomatik javob", False, "replies",
              choices=("on", "off"), help="on = agent Direct'ga yozganlarga javob beradi (24 soat ichida)"),
    FieldSpec("replies_knowledge", "Agent biladigan ma'lumotlar", False, "replies",
              r"^[^<>]{3,%d}$" % KNOWLEDGE_MAX,
              help="Narxlar, manzil, ish vaqti, telefon, savol-javoblar (30 000 belgigacha). Agent "
                   "faqat shularga tayanadi, bilmagan narsasini o'ylab topmaydi"),
    FieldSpec("replies_per_hour", "Soatiga ko'pi bilan javob", False, "replies", r"^\d{1,2}$",
              help="0–60. Spam deb hisoblanmaslik uchun chegara"),
)
FIELDS_BY_KEY = {f.key: f for f in FIELDS}
_INT_RANGES = {"autopilot_posts_per_day": (0, 3), "autopilot_reels_per_day": (0, 2),
               "autopilot_stories_per_day": (0, 5), "autopilot_min_gap_minutes": (60, 1440),
               "autopilot_min_quality": (40, 95), "replies_per_hour": (0, 60),
               "ai_images_per_day": (0, 20), "ai_videos_per_day": (0, 5)}
_PREFIX = "rt."


def _cipher(base: Settings) -> TokenCipher:
    try:
        return TokenCipher(base.token_encryption_keys.get_secret_value())
    except CryptoError as exc:
        raise ValidationFailed("TOKEN_ENCRYPTION_KEYS is not configured on the server") from exc


def validate_value(spec: FieldSpec, value: str) -> str:
    value = value.strip()
    if len(value) > (KNOWLEDGE_MAX if spec.key == "replies_knowledge" else 4000):
        raise ValidationFailed(f"{spec.label}: too long")
    if spec.choices and value not in spec.choices:
        raise ValidationFailed(f"{spec.label}: must be one of {', '.join(spec.choices)}")
    if spec.pattern and not re.fullmatch(spec.pattern, value):
        raise ValidationFailed(f"{spec.label}: invalid format")
    if spec.key in _INT_RANGES:
        lo, hi = _INT_RANGES[spec.key]
        if not lo <= int(value) <= hi:
            raise ValidationFailed(f"{spec.label}: {lo}–{hi} oralig'ida bo'lishi kerak")
        value = str(int(value))
    if spec.key == "autopilot_window":
        start, end = value.split("-")
        if start >= end:
            raise ValidationFailed(f"{spec.label}: boshlanish tugashdan oldin bo'lishi kerak")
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
        if key in _INT_RANGES:  # model_copy does not validate: convert + clamp ourselves
            lo, hi = _INT_RANGES[key]
            try:
                update[key] = min(max(int(value), lo), hi)
            except ValueError:
                continue
            continue
        if key == "meta_graph_api_version" and not value.strip():
            continue  # keep the built-in default version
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
        is_default = f.key not in overrides and f.group in ("autopilot", "replies", "media") \
            and env_val == str(Settings.model_fields[f.key].default)
        source = "site" if f.key in overrides else (
            "default" if is_default else ("env" if env_val else None))
        current = overrides.get(f.key, env_val)
        out.append({
            "key": f.key, "label": f.label, "group": f.group, "secret": f.secret,
            "choices": list(f.choices) if f.choices else None, "help": f.help,
            "is_set": bool(current), "source": source,
            "value": None if f.secret else (current or None),
        })
    return out
