"""Integration status + keys entered on the website. Secrets are write-only (never returned)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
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
from app.integrations.llm.registry import provider_statuses
from app.services.audit import record_audit
from app.services.runtime_settings import describe, load_overrides, save_values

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
    return bool(s.s3_endpoint_url and s.s3_bucket and s.s3_access_key_id
                and s.s3_secret_access_key.get_secret_value() and s.s3_public_base_url)


def integration_statuses(settings: Settings) -> IntegrationsOut:
    names = {"anthropic": "Anthropic Claude", "openai": "OpenAI (ChatGPT)", "gemini": "Google Gemini"}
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
        key="meta", name="Meta / Instagram", connected=meta_configured(settings),
        detail=None if meta_configured(settings) else "Meta App ID, App Secret, Graph API versiyasi kerak",
    ))
    items.append(IntegrationStatus(
        key="storage", name="Rasm saqlash (S3 / R2)", connected=storage_configured(settings),
        detail=None if storage_configured(settings) else "S3 endpoint, bucket, kalitlar va Public URL kerak",
    ))
    items.append(IntegrationStatus(key="google", name="Google login",
                                   connected=settings.google_configured))
    return IntegrationsOut(active_llm=active, items=items)


@router.get("/integrations", response_model=IntegrationsOut)
async def integrations(_: CurrentUser, settings: EffectiveSettingsDep) -> IntegrationsOut:
    return integration_statuses(settings)


class KeysOut(BaseModel):
    fields: list[dict[str, Any]]
    meta_redirect_uri: str


class KeysIn(BaseModel):
    values: dict[str, str | None] = Field(max_length=50)


@router.get("/keys", response_model=KeysOut)
async def get_keys(_: SuperAdmin, db: DbDep, base: SettingsDep) -> KeysOut:
    overrides = await load_overrides(db, base)
    return KeysOut(fields=describe(base, overrides), meta_redirect_uri=base.meta_redirect_uri)


@router.put("/keys", response_model=KeysOut, dependencies=[Csrf])
async def put_keys(body: KeysIn, actor: SuperAdmin, db: DbDep, base: SettingsDep,
                   request: Request) -> KeysOut:
    changed = await save_values(db, base, body.values, actor.id)
    record_audit(db, "setting_changed", actor_user_id=actor.id, ip=client_ip(request),
                 data={"keys": changed})  # names only, never values
    await db.commit()
    overrides = await load_overrides(db, base)
    return KeysOut(fields=describe(base, overrides), meta_redirect_uri=base.meta_redirect_uri)
