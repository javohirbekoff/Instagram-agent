"""Instagram accounts: connect (Unified Login OAuth or pasted token), list, disconnect, publish."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Annotated, Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.deps import (
    Csrf,
    CurrentUser,
    DbDep,
    EffectiveSettingsDep,
    RedisDep,
    SettingsDep,
    SuperAdmin,
    rate_limit,
    require_roles,
)
from app.api.v1.settings import meta_configured
from app.core.errors import AppError, ValidationFailed
from app.core.oauth_utils import random_token
from app.core.timeutil import to_utc
from app.integrations.meta.graph import (
    exchange_instagram_login_code,
    exchange_unified_login_code,
    instagram_authorize_url,
    unified_login_url,
)
from app.models import InstagramAccount, User
from app.services import instagram_service as svc
from app.services.media_validation import MAX_UPLOAD_BYTES

log = logging.getLogger(__name__)
router = APIRouter(prefix="/instagram", tags=["instagram"])
Admin = Annotated[User, Depends(require_roles("super_admin", "admin"))]
Editor = Annotated[User, Depends(require_roles("super_admin", "admin", "editor"))]
_STATE = "oauth:meta:"


class AccountOut(BaseModel):
    id: uuid.UUID
    ig_user_id: str
    username: str
    name: str | None
    profile_picture_url: str | None
    status: str
    login_type: str


class TokenIn(BaseModel):
    access_token: str = Field(min_length=20, max_length=4000)


class CookiesIn(BaseModel):
    cookies: str = Field(min_length=20, max_length=200_000)
    accept_risk: bool = False


@router.get("/accounts", response_model=list[AccountOut])
async def list_accounts(_: CurrentUser, db: DbDep) -> list[AccountOut]:
    rows = (await db.execute(select(InstagramAccount).where(
        InstagramAccount.status != "disconnected").order_by(InstagramAccount.created_at))).scalars()
    return [AccountOut(id=a.id, ig_user_id=a.ig_user_id, username=a.username, name=a.name,
                       profile_picture_url=a.profile_picture_url, status=a.status,
                       login_type=a.login_type) for a in rows]


@router.get("/accounts/{account_id}/info")
async def account_info(account_id: uuid.UUID, _: CurrentUser, db: DbDep,
                       settings: EffectiveSettingsDep) -> dict[str, Any]:
    account, graph = await svc.graph_for_account(db, settings, account_id)
    return await graph.account_info(account.ig_user_id)  # real numbers from Instagram only


@router.post("/accounts/token", response_model=list[AccountOut], dependencies=[Csrf])
async def connect_token(body: TokenIn, _: Admin, db: DbDep, redis: RedisDep,
                        settings: EffectiveSettingsDep) -> list[AccountOut]:
    accounts = await svc.connect_with_token(db, settings, body.access_token)
    await _fresh_start(redis)
    return [AccountOut(id=a.id, ig_user_id=a.ig_user_id, username=a.username, name=a.name,
                       profile_picture_url=a.profile_picture_url, status=a.status,
                       login_type=a.login_type) for a in accounts]


@router.post("/accounts/cookies", response_model=list[AccountOut], dependencies=[Csrf])
async def connect_cookies(body: CookiesIn, _: Admin, db: DbDep, redis: RedisDep,
                          settings: EffectiveSettingsDep) -> list[AccountOut]:
    """Unofficial connection with the owner's Instagram browser cookies (see the warning)."""
    if not body.accept_risk:
        raise ValidationFailed("Avval xavfni tasdiqlang: cookies usuli Instagram qoidalariga "
                               "zid, akkaunt tekshiruvga tushishi yoki bloklanishi mumkin.")
    accounts = await svc.connect_with_cookies(db, settings, body.cookies)
    await _fresh_start(redis)
    return [AccountOut(id=a.id, ig_user_id=a.ig_user_id, username=a.username, name=a.name,
                       profile_picture_url=a.profile_picture_url, status=a.status,
                       login_type=a.login_type) for a in accounts]


@router.delete("/accounts/{account_id}", status_code=204, dependencies=[Csrf])
async def disconnect(account_id: uuid.UUID, _: SuperAdmin, db: DbDep) -> None:
    await svc.disconnect(db, account_id)


def instagram_login_ready(s: Any) -> bool:
    return bool(s.instagram_app_id and s.instagram_app_secret.get_secret_value())


@router.get("/oauth/start", status_code=302)
async def oauth_start(user: Admin, redis: RedisDep, settings: EffectiveSettingsDep) -> RedirectResponse:
    """«Instagram orqali ulash»: the Meta (Facebook) Unified Login when Meta App ID/secret are
    set; Instagram Login only when just the Instagram app id/secret are (new Meta apps can't
    use Instagram Login, so the Meta dialog wins when both are filled in)."""
    state = random_token(32)
    if instagram_login_ready(settings) and not meta_configured(settings):
        await redis.set(_STATE + state, json.dumps({"user_id": str(user.id), "via": "instagram"}),
                        ex=600)
        return RedirectResponse(instagram_authorize_url(
            app_id=settings.instagram_app_id, redirect_uri=settings.meta_redirect_uri,
            state=state), status_code=302)
    if not meta_configured(settings):
        missing = [label for label, ok in (
            ("Meta App ID", settings.meta_app_id),
            ("Meta App Secret", settings.meta_app_secret.get_secret_value())) if not ok]
        msg = ("API kalitlar → Meta bo'limida quyidagini to'ldiring: " + ", ".join(missing)
               + ". Ikkalasi ham Meta App Dashboard → App settings → Basic sahifasida turadi.")
        return RedirectResponse("/?view=keys&" + urlencode(
            {"error": "meta_not_configured", "msg": msg}), status_code=302)
    await redis.set(_STATE + state, json.dumps({"user_id": str(user.id), "via": "meta"}), ex=600)
    if not settings.meta_login_url:
        return RedirectResponse(unified_login_url(
            version=settings.meta_graph_api_version, app_id=settings.meta_app_id,
            redirect_uri=settings.meta_redirect_uri, state=state,
            scopes=settings.meta_login_scopes), status_code=302)
    return RedirectResponse(_dialog_url(settings, state), status_code=302)


def _dialog_url(settings: Any, state: str) -> str:
    """The saved Login URL, made to land on the plain Facebook dialog with our redirect/state.

    Meta often hands out ``business.facebook.com/dialog/oauth?...config_id=...``; that host
    first bounces through the Business login page, which can stay blank. The same
    config works on ``www.facebook.com/<version>/dialog/oauth``.
    """
    parts = urlsplit(settings.meta_login_url.strip())
    query = [(k, v) for k, v in parse_qsl(parts.query)
             if k not in ("state", "redirect_uri", "response_type", "display")]
    # display=page: Meta's Login URL says "popup", which renders blank in a full browser tab.
    query += [("redirect_uri", settings.meta_redirect_uri), ("response_type", "code"),
              ("display", "page"), ("state", state)]
    if parts.netloc.endswith("facebook.com") and parts.path.rstrip("/").endswith("/dialog/oauth"):
        parts = parts._replace(scheme="https", netloc="www.facebook.com",
                               path=f"/{settings.meta_graph_api_version}/dialog/oauth")
    return urlunsplit(parts._replace(query=urlencode(query)))


@router.get("/oauth/callback", status_code=302)
async def oauth_callback(
    db: DbDep, redis: RedisDep, settings: EffectiveSettingsDep,
    code: Annotated[str | None, Query(max_length=4096)] = None,
    state: Annotated[str | None, Query(max_length=256)] = None,
    error: Annotated[str | None, Query(max_length=256)] = None,
) -> RedirectResponse:
    if error or not code or not state:
        return RedirectResponse("/?view=accounts&error=instagram_denied", status_code=302)
    raw = await redis.getdel(_STATE + state)
    if raw is None:
        return RedirectResponse("/?view=accounts&error=state_expired", status_code=302)
    try:
        via = json.loads(raw).get("via", "meta")
    except ValueError:
        via = "meta"
    try:
        if via == "instagram":
            token = await exchange_instagram_login_code(
                app_id=settings.instagram_app_id,
                app_secret=settings.instagram_app_secret.get_secret_value(),
                redirect_uri=settings.meta_redirect_uri, code=code)
        else:
            token = await exchange_unified_login_code(
                version=settings.meta_graph_api_version, app_id=settings.meta_app_id,
                app_secret=settings.meta_app_secret.get_secret_value(),
                redirect_uri=settings.meta_redirect_uri, code=code)
        accounts = await svc.connect_with_token(db, settings, token["access_token"],
                                                expires_in=token.get("expires_in"))
    except AppError as exc:
        log.warning("Instagram OAuth failed: %s", exc.code)
        return RedirectResponse("/?view=accounts&" + urlencode(
            {"error": exc.code.lower(), "msg": exc.message[:400]}), status_code=302)
    await _fresh_start(redis)
    return RedirectResponse(f"/?view=accounts&connected={len(accounts)}", status_code=302)


async def _fresh_start(redis: Any) -> None:
    """A new token may carry new permissions: drop old permission pauses and cached stats."""
    from app.services import replies

    await replies.forget_permission_problems(redis)
    async for key in redis.scan_iter(match="analytics:overview:*"):
        await redis.delete(key)
    await redis.delete("autopilot:insights")


class PublishOut(BaseModel):
    ig_media_id: str
    permalink: str | None
    image_url: str
    cropped: bool


@router.post("/accounts/{account_id}/publish", response_model=PublishOut,
             dependencies=[Csrf, Depends(rate_limit("publish", 10, 60))])
async def publish(
    account_id: uuid.UUID, request: Request, user: Editor, db: DbDep, redis: RedisDep,
    settings: EffectiveSettingsDep,
    image: Annotated[UploadFile, File()],
    caption: Annotated[str, Form(max_length=2200)],
    alt_text: Annotated[str | None, Form(max_length=1000)] = None,
    ai_generated_media: Annotated[bool, Form()] = False,
    topic: Annotated[str | None, Form(max_length=500)] = None,
) -> PublishOut:
    raw = await image.read(MAX_UPLOAD_BYTES + 1)
    from app.core.locks import LockNotAcquired, redis_lock

    try:
        async with redis_lock(redis, f"publish:{account_id}", 180):
            r = await svc.publish_image_now(
                db, settings, account_id=account_id, user=user, raw_image=raw, caption=caption,
                alt_text=alt_text, ai_generated_media=ai_generated_media, topic=topic)
    except LockNotAcquired as exc:
        raise ValidationFailed("Bu akkauntga hozir boshqa post joylanmoqda, biroz kuting") from exc
    return PublishOut(ig_media_id=r.ig_media_id, permalink=r.permalink, image_url=r.image_url,
                      cropped=r.cropped)


class ScheduleOut(BaseModel):
    id: str
    scheduled_at: str


@router.post("/accounts/{account_id}/schedule", response_model=ScheduleOut, status_code=201,
             dependencies=[Csrf, Depends(rate_limit("schedule", 30, 60))])
async def schedule(
    account_id: uuid.UUID, user: Editor, db: DbDep, settings: EffectiveSettingsDep,
    image: Annotated[UploadFile, File()],
    caption: Annotated[str, Form(max_length=2200)],
    scheduled_at: Annotated[str, Form(max_length=40, description="ISO vaqt; zonasiz bo'lsa Asia/Tashkent")],
    alt_text: Annotated[str | None, Form(max_length=1000)] = None,
    ai_generated_media: Annotated[bool, Form()] = False,
    topic: Annotated[str | None, Form(max_length=500)] = None,
) -> ScheduleOut:
    try:
        when = to_utc(datetime.fromisoformat(scheduled_at))
    except ValueError as exc:
        raise ValidationFailed("Vaqt formati noto'g'ri") from exc
    raw = await image.read(MAX_UPLOAD_BYTES + 1)
    sp = await svc.schedule_image(db, settings, account_id=account_id, user=user, raw_image=raw,
                                  caption=caption, alt_text=alt_text,
                                  ai_generated_media=ai_generated_media, scheduled_at=when,
                                  topic=topic)
    return ScheduleOut(id=str(sp.id), scheduled_at=sp.scheduled_at.isoformat())


@router.get("/scheduled")
async def scheduled(_: CurrentUser, db: DbDep, settings: SettingsDep) -> dict[str, Any]:
    return {"scheduler_enabled": settings.scheduler_enabled,
            "items": await svc.upcoming_posts(db)}


@router.post("/scheduled/{post_id}/cancel", status_code=204, dependencies=[Csrf])
async def cancel(post_id: uuid.UUID, user: Editor, db: DbDep) -> None:
    await svc.cancel_scheduled(db, post_id, user)


@router.get("/posts")
async def posts(_: CurrentUser, db: DbDep,
                limit: Annotated[int, Query(ge=1, le=200)] = 30) -> list[dict[str, Any]]:
    return await svc.recent_posts(db, limit=limit)
