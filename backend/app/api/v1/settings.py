"""Integration status + keys entered on the website. Secrets are write-only (never returned)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, File, Request, UploadFile
from pydantic import BaseModel, Field

from app.api.deps import (
    Csrf,
    CurrentUser,
    DbDep,
    EffectiveSettingsDep,
    SettingsDep,
    SuperAdmin,
    client_ip,
)
from app.core.config import Settings
from app.core.errors import ValidationFailed
from app.integrations.llm.registry import provider_statuses
from app.integrations.storage import builtin_storage_usable, s3_configured
from app.services.audit import record_audit
from app.services.runtime_settings import (
    apply_overrides,
    describe,
    load_overrides,
    save_values,
)

router = APIRouter(prefix="/settings", tags=["settings"])


class IntegrationStatus(BaseModel):
    key: str
    name: str
    connected: bool
    detail: str | None = None


class IntegrationsOut(BaseModel):
    active_llm: str | None
    items: list[IntegrationStatus]


def meta_configured(s: Settings) -> bool:
    return bool(s.meta_app_id and s.meta_app_secret.get_secret_value() and s.meta_graph_api_version)


def storage_configured(s: Settings) -> bool:
    return s3_configured(s)


def integration_statuses(settings: Settings) -> IntegrationsOut:
    names = {"claude_code": "Claude obunasi (Pro/Max)", "anthropic": "Claude API",
             "openai": "OpenAI (ChatGPT)", "gemini": "Google Gemini"}
    llms = provider_statuses(settings)
    items = [
        IntegrationStatus(key=s.name, name=names[s.name], connected=s.connected,
                          detail=(f"model: {s.model}" if s.connected else s.reason))
        for s in llms
    ]
    connected = [s.name for s in llms if s.connected]
    if settings.llm_provider == "auto":
        active = connected[0] if connected else None
    else:
        active = settings.llm_provider if settings.llm_provider in connected else None
    items.append(IntegrationStatus(
        key="meta", name="Meta / Instagram",
        connected=meta_configured(settings) or bool(
            settings.instagram_app_id and settings.instagram_app_secret.get_secret_value()),
        detail=None if meta_configured(settings) or settings.instagram_app_id
        else "Instagram App ID va App Secret (yoki Meta App ID, Secret, Graph API versiyasi) kerak",
    ))
    if storage_configured(settings):
        storage_ok, storage_detail = True, "Cloudflare R2 / S3"
    elif builtin_storage_usable(settings):
        storage_ok, storage_detail = True, "Ichki saqlash (server bazasi)"
    else:
        storage_ok, storage_detail = False, ("Lokal kompyuterda ishlamaydi: Instagram localhost'ga "
                                             "kira olmaydi. Railway'ga joylang yoki R2 ulang")
    items.append(IntegrationStatus(key="storage", name="Rasm saqlash", connected=storage_ok,
                                   detail=storage_detail))
    items.append(IntegrationStatus(key="google", name="Google login",
                                   connected=settings.google_configured))
    return IntegrationsOut(active_llm=active, items=items)


@router.get("/integrations", response_model=IntegrationsOut)
async def integrations(_: CurrentUser, settings: EffectiveSettingsDep) -> IntegrationsOut:
    return integration_statuses(settings)


class KeysOut(BaseModel):
    fields: list[dict[str, Any]]
    meta_redirect_uri: str
    env_admin_emails: list[str] = []  # GOOGLE_ADMIN_EMAIL on the server (always allowed)


def _keys_out(base: Settings, overrides: dict[str, str]) -> KeysOut:
    from app.core.config import parse_email_list

    return KeysOut(fields=describe(base, overrides), meta_redirect_uri=base.meta_redirect_uri,
                   env_admin_emails=parse_email_list(base.google_admin_email))


class KeysIn(BaseModel):
    values: dict[str, str | None] = Field(max_length=50)


@router.get("/keys", response_model=KeysOut)
async def get_keys(_: SuperAdmin, db: DbDep, base: SettingsDep) -> KeysOut:
    return _keys_out(base, await load_overrides(db, base))


@router.put("/keys", response_model=KeysOut, dependencies=[Csrf])
async def put_keys(body: KeysIn, actor: SuperAdmin, db: DbDep, base: SettingsDep,
                   request: Request) -> KeysOut:
    actor_id, actor_email = actor.id, actor.email  # read before a rollback expires `actor`
    changed = await save_values(db, base, body.values, actor_id)
    if "google_admin_emails" in changed:
        after = apply_overrides(base, await load_overrides(db, base))
        if actor_email not in after.admin_emails:
            await db.rollback()
            raise ValidationFailed(
                "O'zingizning akkauntingizni ro'yxatdan olib tashlay olmaysiz — aks holda saytga "
                f"kira olmay qolasiz. Avval boshqa akkaunt bilan kiring yoki {actor_email} ni "
                "ro'yxatda qoldiring."
            )
    record_audit(db, "setting_changed", actor_user_id=actor_id, ip=client_ip(request),
                 data={"keys": changed})  # names only, never values
    await db.commit()
    return _keys_out(base, await load_overrides(db, base))


@router.post("/claude-code/check", dependencies=[Csrf])
async def claude_code_check(_: SuperAdmin, settings: EffectiveSettingsDep) -> dict[str, Any]:
    """Is Claude Code installed here and signed in with a Claude subscription? No secrets returned."""
    import asyncio

    from app.integrations.llm.claude_code import auth_status, find_claude

    exe = find_claude(settings.claude_code_path)
    if exe is None:
        return {"installed": False, "logged_in": False, "subscription": False,
                "detail": "Claude Code topilmadi. O'rnating: https://code.claude.com/docs/en/setup"}
    token = settings.claude_code_oauth_token.get_secret_value() or None
    return await asyncio.to_thread(auth_status, exe, token)


MAX_VOICE_SAMPLE = 25 * 1024 * 1024


@router.post("/voice-sample", dependencies=[Csrf])
async def voice_sample(actor: SuperAdmin, db: DbDep, base: SettingsDep,
                       settings: EffectiveSettingsDep, request: Request,
                       file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    """«Ovozimni yuklash»: the owner's recording becomes the Reels narrator (ElevenLabs IVC).
    The recording goes straight to ElevenLabs and is not stored here."""
    from app.integrations.tts import clone_voice

    kind = (file.content_type or "").lower()
    if not (kind.startswith("audio/") or kind in ("video/mp4", "video/quicktime", "video/webm")):
        raise ValidationFailed("Audio fayl yuklang (mp3, m4a, wav, ogg).")
    sample = await file.read(MAX_VOICE_SAMPLE + 1)
    if len(sample) > MAX_VOICE_SAMPLE:
        raise ValidationFailed("Fayl juda katta (25 MB gacha). 1–3 daqiqalik yozuv yetarli.")
    if len(sample) < 20_000:
        raise ValidationFailed("Yozuv juda qisqa: kamida 1 daqiqa gapiring.")
    actor_id = actor.id
    voice_id = await clone_voice(settings, sample, file.filename or "voice", kind)
    await save_values(db, base, {"elevenlabs_voice_id": voice_id, "reels_voice": "mine"},
                      actor_id)
    record_audit(db, "setting_changed", actor_user_id=actor_id, ip=client_ip(request),
                 data={"keys": ["elevenlabs_voice_id", "reels_voice"]})
    await db.commit()
    return {"voice_id": voice_id, "reels_voice": "mine"}


@router.post("/knowledge-file", dependencies=[Csrf])
async def knowledge_file(actor: SuperAdmin, db: DbDep, base: SettingsDep,
                         settings: EffectiveSettingsDep, request: Request,
                         file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    """Add a file (.txt/.md/.csv/.docx/.pdf) to «Agent biladigan ma'lumotlar».
    The text is read here and appended; the file itself is not stored."""
    from app.services.knowledge import MAX_FILE, extract_text, merge
    from app.services.runtime_settings import KNOWLEDGE_MAX

    data = await file.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValidationFailed("Fayl juda katta (10 MB gacha).")
    added = extract_text(file.filename or "", data)
    combined = merge(settings.replies_knowledge, added, KNOWLEDGE_MAX)
    actor_id = actor.id
    await save_values(db, base, {"replies_knowledge": combined}, actor_id)
    record_audit(db, "setting_changed", actor_user_id=actor_id, ip=client_ip(request),
                 data={"keys": ["replies_knowledge"]})
    await db.commit()
    return {"added": len(added), "total": len(combined), "limit": KNOWLEDGE_MAX,
            "replies_knowledge": combined}
