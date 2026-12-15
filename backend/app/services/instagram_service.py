"""Connect Instagram accounts and publish image posts (with idempotency + full history)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.crypto import TokenCipher
from app.core.errors import AppError, Conflict, NotFound, ValidationFailed
from app.core.timeutil import now_utc
from app.integrations.meta.graph import (
    Host,
    MetaError,
    MetaGraph,
    MetaTokenInvalid,
    refresh_instagram_token,
)
from app.integrations.instagram_session import (
    CookieFormatError,
    SessionGraph,
    login_with_cookies,
    parse_cookies,
)
from app.integrations.storage import Storage, get_storage
from app.models import (
    ActivityLog,
    AdminAccount,
    ContentItem,
    ContentVariant,
    InstagramAccount,
    MediaAsset,
    OAuthCredential,
    PublishedPost,
    ScheduledPost,
    User,
)
from app.services.media_validation import prepare_instagram_image

log = logging.getLogger("app.instagram")

_HOST_TO_PROVIDER: dict[Host, str] = {"facebook": "facebook", "instagram": "instagram"}
SESSION_PROVIDER = "instagram_session"
_PROVIDER_TO_HOST: dict[str, Host] = {"facebook": "facebook", "instagram": "instagram"}


def _storage(settings: Settings, db: AsyncSession) -> Storage:
    """Indirection so tests can swap storage without touching S3 or the media table."""
    return get_storage(settings, db)


def _hosts_for_token(token: str) -> tuple[Host, ...]:
    """Instagram Login tokens start with "IG"; everything else (EAA...) is tried on Facebook first."""
    if token.startswith("IG"):
        return ("instagram",)
    return ("facebook", "instagram")


def _cipher(settings: Settings) -> TokenCipher:
    return TokenCipher(settings.token_encryption_keys.get_secret_value())


async def _workspace(db: AsyncSession) -> AdminAccount:
    ws = (await db.execute(select(AdminAccount).order_by(AdminAccount.created_at))).scalars().first()
    if ws is None:
        raise ValidationFailed("Avval Super Admin sifatida Google orqali kiring")
    return ws


async def connect_with_token(db: AsyncSession, settings: Settings, token: str,
                             *, expires_in: int | None = None) -> list[InstagramAccount]:
    """Detect which kind of token this is, discover IG accounts, store them encrypted."""
    if len(token.strip()) < 20:
        raise ValidationFailed("Token juda qisqa")
    token = "".join(token.split())  # copy/paste often adds spaces or line breaks
    hosts = _hosts_for_token(token)
    discovered = None
    first_error: MetaError | None = None
    facebook_ok_but_empty = False
    for host in hosts:
        try:
            graph = MetaGraph(version=settings.meta_graph_api_version, token=token, host=host)
            discovered = await graph.discover_accounts()
            if discovered:
                break
            facebook_ok_but_empty = facebook_ok_but_empty or host == "facebook"
        except MetaError as exc:
            # Keep the most likely host's error: a later host's "Cannot parse access token"
            # would hide the real reason.
            first_error = first_error or exc
    if not discovered:
        if facebook_ok_but_empty:
            raise ValidationFailed(
                "Token yaroqli, lekin unga birorta ham Instagram akkaunt biriktirilmagan. "
                "Business Settings → Users → System users → (system user) → Assign assets → "
                "Instagram accounts → akkauntingizni tanlab Full control bering, so'ng tokenni "
                "qaytadan yarating (instagram_basic, instagram_content_publish, "
                "business_management)."
            )
        if first_error:
            raise first_error
        raise ValidationFailed("Bu token bilan birorta ham Instagram professional akkaunt topilmadi")

    ws = await _workspace(db)
    cipher = _cipher(settings)
    saved: list[InstagramAccount] = []
    for acc in discovered:
        row = (await db.execute(
            select(InstagramAccount).where(InstagramAccount.ig_user_id == acc.ig_user_id)
        )).scalar_one_or_none()
        if row is None:
            row = InstagramAccount(admin_account_id=ws.id, ig_user_id=acc.ig_user_id,
                                   username=acc.username or acc.ig_user_id,
                                   login_type="facebook_login" if acc.host == "facebook"
                                   else "instagram_login")
            db.add(row)
        row.username = acc.username or row.username
        row.name = acc.name
        row.profile_picture_url = acc.profile_picture_url
        row.status = "connected"
        row.connected_at = now_utc()
        await db.flush()

        provider = _HOST_TO_PROVIDER[acc.host]
        cred = (await db.execute(select(OAuthCredential).where(
            OAuthCredential.instagram_account_id == row.id))).scalars().all()
        for c in cred:  # one active credential per account
            await db.delete(c)
        await db.flush()
        db.add(OAuthCredential(
            instagram_account_id=row.id, provider=provider,
            access_token_encrypted=cipher.encrypt(token), token_type="bearer",
            expires_at=(now_utc() + timedelta(seconds=expires_in)) if expires_in else None,
            last_refreshed_at=now_utc(), key_version=cipher.active_key_version, status="valid",
        ))
        db.add(ActivityLog(actor_type="system", action="instagram_connected",
                           entity_type="instagram_account", entity_id=str(row.id), level="info",
                           message=f"@{row.username} ulandi", data={"host": acc.host}))
        saved.append(row)
    await db.commit()
    return saved


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


COOKIES_EXPIRED = (
    "Instagram cookies eskirdi — Instagram bu sessiyani yopdi. Avtopilot, avtojavoblar va "
    "statistika to'xtatildi. Brauzerda instagram.com ga qayta kiring (tekshiruv so'rasa, "
    "telefoningizdan tasdiqlang), yangi cookies'ni eksport qiling va «Cookies orqali ulash» "
    "orqali qayta ulang.")


async def mark_session_expired(db: AsyncSession, account: InstagramAccount,
                               exc: MetaTokenInvalid) -> None:
    """Instagram rejected the cookies: stop every job that uses this account until reconnect."""
    if account.status == "reauth_required":
        return
    account.status = "reauth_required"
    db.add(ActivityLog(actor_type="system", actor_id="instagram", action="session_expired",
                       entity_type="instagram_account", entity_id=str(account.id),
                       level="error", message=COOKIES_EXPIRED,
                       data={"code": exc.code, "cause": exc.message[:300]}))
    await db.commit()
    log.warning("instagram cookies session for @%s rejected: %s", account.username,
                exc.message[:200])


async def graph_for_account(db: AsyncSession, settings: Settings,
                            account_id: uuid.UUID) -> tuple[InstagramAccount, MetaGraph]:
    account = await db.get(InstagramAccount, account_id)
    if account is None or account.status == "disconnected":
        raise NotFound("Instagram akkaunt topilmadi yoki uzilgan")
    cred = (await db.execute(select(OAuthCredential).where(
        OAuthCredential.instagram_account_id == account.id))).scalars().first()
    if cred is None:
        raise ValidationFailed("Bu akkaunt uchun token yo'q — qayta ulang")
    token = _cipher(settings).decrypt(cred.access_token_encrypted)
    if cred.provider == SESSION_PROVIDER:
        try:
            state = json.loads(token)
        except json.JSONDecodeError as exc:
            raise ValidationFailed("Cookies ma'lumoti buzilgan — cookies'ni qayta yuklang") from exc
        if account.status == "reauth_required":  # never retry a dead session: it looks like a bot
            raise MetaTokenInvalid(COOKIES_EXPIRED)

        async def on_invalid(exc: MetaTokenInvalid) -> None:
            await mark_session_expired(db, account, exc)

        return account, SessionGraph(state, on_invalid=on_invalid)  # type: ignore[return-value]
    return account, MetaGraph(version=settings.meta_graph_api_version, token=token,
                              host=_PROVIDER_TO_HOST[cred.provider])


async def connect_with_cookies(db: AsyncSession, settings: Settings, cookies_text: str,
                               *, client_factory: Any = None) -> list[InstagramAccount]:
    """Unofficial: sign in with the owner's Instagram browser cookies (sessionid)."""
    try:
        cookies = parse_cookies(cookies_text)
    except CookieFormatError as exc:
        raise ValidationFailed(str(exc)) from exc
    state, acc = await asyncio.to_thread(login_with_cookies, cookies,
                                         client_factory=client_factory)
    ws = await _workspace(db)
    cipher = _cipher(settings)
    row = (await db.execute(
        select(InstagramAccount).where(InstagramAccount.ig_user_id == acc.ig_user_id)
    )).scalar_one_or_none()
    if row is None:
        row = InstagramAccount(admin_account_id=ws.id, ig_user_id=acc.ig_user_id,
                               username=acc.username or acc.ig_user_id, login_type="session")
        db.add(row)
    row.username = acc.username or row.username
    row.name = acc.name
    row.profile_picture_url = acc.profile_picture_url
    row.login_type = "session"
    row.status = "connected"
    row.connected_at = now_utc()
    await db.flush()
    for c in (await db.execute(select(OAuthCredential).where(
            OAuthCredential.instagram_account_id == row.id))).scalars().all():
        await db.delete(c)  # one active connection per account
    await db.flush()
    db.add(OAuthCredential(
        instagram_account_id=row.id, provider=SESSION_PROVIDER,
        access_token_encrypted=cipher.encrypt(json.dumps(state)), token_type="cookies",
        last_refreshed_at=now_utc(), key_version=cipher.active_key_version, status="valid"))
    db.add(ActivityLog(actor_type="system", action="instagram_connected",
                       entity_type="instagram_account", entity_id=str(row.id), level="warning",
                       message=f"@{row.username} cookies orqali ulandi (norasmiy usul)",
                       data={"host": "session"}))
    await db.commit()
    return [row]


async def disconnect(db: AsyncSession, account_id: uuid.UUID) -> None:
    account = await db.get(InstagramAccount, account_id)
    if account is None:
        raise NotFound("Instagram akkaunt topilmadi")
    for c in (await db.execute(select(OAuthCredential).where(
            OAuthCredential.instagram_account_id == account.id))).scalars().all():
        await db.delete(c)
    account.status = "disconnected"
    await db.commit()


@dataclass(slots=True)
class PublishResult:
    ig_media_id: str
    permalink: str | None
    image_url: str
    cropped: bool


def publish_idempotency_key(account_id: uuid.UUID, caption: str, image_sha: str) -> str:
    return hashlib.sha256(f"{account_id}|{image_sha}|{caption.strip()}".encode()).hexdigest()


def _validate_caption(caption: str) -> str:
    caption = caption.strip()
    if not caption or len(caption) > 2200:
        raise ValidationFailed("Caption 1–2200 belgi bo'lishi kerak")
    if caption.count("#") > 30:
        raise ValidationFailed("Instagram 30 tadan ortiq hashtagga ruxsat bermaydi")
    return caption


@dataclass(slots=True)
class _Staged:
    sp: ScheduledPost
    item: ContentItem
    image_url: str
    cropped: bool


async def _stage_post(db: AsyncSession, settings: Settings, *, account: InstagramAccount,
                      user: User, raw_image: bytes, caption: str, alt_text: str | None,
                      ai_generated_media: bool, topic: str | None, scheduled_at: datetime,
                      status: str) -> _Staged:
    """Validate + upload the image + write the full content history; returns the new row."""
    prepared = prepare_instagram_image(raw_image)
    image_sha = hashlib.sha256(prepared.data).hexdigest()
    idem = publish_idempotency_key(account.id, caption, image_sha)

    existing = (await db.execute(
        select(ScheduledPost).where(ScheduledPost.idempotency_key == idem))).scalar_one_or_none()
    if existing is not None and existing.status not in ("failed", "cancelled"):
        raise Conflict("Bu post allaqachon joylangan, rejada yoki joylanmoqda (dublikat himoyasi)")
    if existing is not None:  # previous failed/cancelled attempt: free the key for a clean retry
        existing.idempotency_key = f"{idem}:{existing.status}:{uuid.uuid4().hex[:8]}"
        await db.flush()

    storage = _storage(settings, db)
    key = f"instagram/{account.id}/{now_utc():%Y/%m}/{image_sha[:32]}.jpg"
    image_url = await storage.put(key, prepared.data, "image/jpeg")

    hashtags = [w for w in caption.split() if w.startswith("#")][:30]
    item = ContentItem(instagram_account_id=account.id, format="image_post", subtype="manual",
                       topic=(topic or caption[:120]), status=status,
                       auto_publish_allowed=status == "scheduled", planned_publish_at=scheduled_at)
    db.add(item)
    await db.flush()
    variant = ContentVariant(content_item_id=item.id, version=1, caption=caption,
                             hashtags=hashtags, cta=None)
    db.add(variant)
    await db.flush()
    item.selected_variant_id = variant.id
    db.add(MediaAsset(instagram_account_id=account.id, content_item_id=item.id, kind="image",
                      source="upload", storage_key=key, mime_type="image/jpeg",
                      size_bytes=len(prepared.data), width=prepared.width, height=prepared.height,
                      sha256=image_sha, status="ready", uploaded_by_user_id=user.id,
                      meta={"alt_text": alt_text or None, "ai_generated": ai_generated_media}))
    sp = ScheduledPost(content_item_id=item.id, variant_id=variant.id,
                       instagram_account_id=account.id, scheduled_at=scheduled_at,
                       status=status, idempotency_key=idem,
                       attempts=1 if status == "publishing" else 0)
    db.add(sp)
    await db.commit()
    return _Staged(sp=sp, item=item, image_url=image_url, cropped=prepared.cropped)


def _error_payload(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, MetaError):
        return {"code": exc.code, "message": exc.message, **exc.details}
    if isinstance(exc, AppError):
        return {"code": exc.code, "message": exc.message}
    return {"code": "PUBLISH_FAILED", "message": type(exc).__name__}


PRODUCT_TYPE = {"image_post": "FEED", "carousel": "FEED", "reel": "REELS", "story": "STORY"}
FORMAT_LABEL = {"image_post": "post", "carousel": "karusel", "reel": "Reels", "story": "Story"}


async def _create_container(graph: MetaGraph, account: InstagramAccount, *, media_format: str,
                            media_url: str, caption: str, alt_text: str | None,
                            ai_generated: bool) -> str:
    if media_format == "reel":
        return await graph.create_reel_container(account.ig_user_id, video_url=media_url,
                                                 caption=caption)
    if media_format == "story":
        return await graph.create_story_container(account.ig_user_id, image_url=media_url)
    return await graph.create_image_container(
        account.ig_user_id, image_url=media_url, caption=caption, alt_text=alt_text,
        ai_generated=ai_generated)


async def _run_publish(db: AsyncSession, *, sp: ScheduledPost, item: ContentItem,
                       account: InstagramAccount, graph: MetaGraph, image_url: str,
                       caption: str, alt_text: str | None, ai_generated: bool,
                       actor_type: str, actor_id: str | None, allow_retry: bool,
                       media_format: str = "image_post") -> PublishedPost:
    """Container -> wait -> publish. On failure records the error (or a retry) and re-raises.

    ``image_url`` is the public media URL (a video URL for Reels)."""
    is_video = media_format == "reel"
    try:
        container: str | None = None
        if sp.ig_container_id:  # a previous attempt created a container: never publish twice
            state = await graph.container_status(sp.ig_container_id)
            if state == "PUBLISHED":
                sp.status, item.status = "manual_action_required", "failed"
                sp.last_error = {"code": "MAYBE_PUBLISHED", "message":
                                 "Oldingi urinishda post joylangan bo'lishi mumkin — Instagram'da "
                                 "tekshiring. Dublikat bo'lmasligi uchun qayta joylanmadi."}
                await db.commit()
                raise Conflict(sp.last_error["message"])
            if state in ("FINISHED", "IN_PROGRESS"):  # videos keep processing between ticks
                container = sp.ig_container_id
        used, total = await graph.publishing_quota(account.ig_user_id)
        if used is not None and total is not None and used >= total:
            raise MetaError(f"Instagram kunlik nashr limiti tugagan ({used}/{total})",
                            retryable=True)
        if container is None:
            container = await _create_container(
                graph, account, media_format=media_format, media_url=image_url, caption=caption,
                alt_text=alt_text, ai_generated=ai_generated)
            sp.ig_container_id, sp.status = container, "container_created"
            await db.commit()
        if is_video:  # Instagram transcodes the video first (usually < 1 min)
            await graph.wait_container_ready(container, attempts=24, delay=5.0)
        else:
            await graph.wait_container_ready(container, attempts=10, delay=2.0)
        media_id = await graph.publish_container(account.ig_user_id, container)
    except Exception as exc:
        if sp.status == "manual_action_required":
            raise
        sp.last_error = _error_payload(exc)
        session_dead = isinstance(exc, MetaTokenInvalid) and account.login_type == "session"
        retry = (allow_retry and isinstance(exc, MetaError)
                 and (exc.retryable or session_dead) and sp.attempts < sp.max_attempts)
        if retry:
            delay_min = min(2 ** sp.attempts, 60)
            sp.status, item.status = "scheduled", "scheduled"
            sp.next_attempt_at = now_utc() + timedelta(minutes=delay_min)
            level, action = "warning", "publish_retry_scheduled"
        else:
            sp.status, item.status = "failed", "failed"
            level, action = "error", "publish_failed"
        if isinstance(exc, MetaTokenInvalid):
            account.status = "reauth_required"
        db.add(ActivityLog(actor_type=actor_type, actor_id=actor_id, action=action,
                           entity_type="scheduled_post", entity_id=str(sp.id), level=level,
                           message=str(sp.last_error.get("message"))[:500], data=sp.last_error))
        await db.commit()
        raise

    permalink = await graph.permalink(media_id)
    sp.status, item.status, sp.last_error = "published", "published", None
    published = PublishedPost(scheduled_post_id=sp.id, instagram_account_id=account.id,
                              ig_media_id=media_id,
                              media_product_type=PRODUCT_TYPE.get(media_format, "FEED"),
                              permalink=permalink, published_at=now_utc())
    db.add(published)
    db.add(ActivityLog(actor_type=actor_type, actor_id=actor_id, action="published",
                       entity_type="published_post", entity_id=media_id, level="info",
                       message=f"@{account.username} ga {FORMAT_LABEL.get(media_format, 'post')}"
                               " joylandi",
                       data={"permalink": permalink, "format": media_format}))
    await db.commit()
    return published


async def publish_image_now(db: AsyncSession, settings: Settings, *, account_id: uuid.UUID,
                            user: User, raw_image: bytes, caption: str,
                            alt_text: str | None, ai_generated_media: bool,
                            topic: str | None = None) -> PublishResult:
    caption = _validate_caption(caption)
    account, graph = await graph_for_account(db, settings, account_id)
    staged = await _stage_post(db, settings, account=account, user=user, raw_image=raw_image,
                               caption=caption, alt_text=alt_text,
                               ai_generated_media=ai_generated_media, topic=topic,
                               scheduled_at=now_utc(), status="publishing")
    published = await _run_publish(db, sp=staged.sp, item=staged.item, account=account,
                                   graph=graph, image_url=staged.image_url, caption=caption,
                                   alt_text=alt_text, ai_generated=ai_generated_media,
                                   actor_type="user", actor_id=str(user.id), allow_retry=False)
    return PublishResult(ig_media_id=published.ig_media_id, permalink=published.permalink,
                         image_url=staged.image_url, cropped=staged.cropped)


MAX_SCHEDULE_AHEAD = timedelta(days=90)


async def schedule_image(db: AsyncSession, settings: Settings, *, account_id: uuid.UUID,
                         user: User, raw_image: bytes, caption: str, alt_text: str | None,
                         ai_generated_media: bool, scheduled_at: datetime,
                         topic: str | None = None) -> ScheduledPost:
    """Store a reviewed post for publishing at ``scheduled_at`` (UTC-aware)."""
    caption = _validate_caption(caption)
    now = now_utc()
    if scheduled_at < now + timedelta(minutes=2):
        raise ValidationFailed("Vaqt kamida 2 daqiqa keyin bo'lishi kerak")
    if scheduled_at > now + MAX_SCHEDULE_AHEAD:
        raise ValidationFailed("Ko'pi bilan 90 kun oldinga rejalashtirish mumkin")
    account, _graph = await graph_for_account(db, settings, account_id)  # token must exist now
    staged = await _stage_post(db, settings, account=account, user=user, raw_image=raw_image,
                               caption=caption, alt_text=alt_text,
                               ai_generated_media=ai_generated_media, topic=topic,
                               scheduled_at=scheduled_at, status="scheduled")
    db.add(ActivityLog(actor_type="user", actor_id=str(user.id), action="post_scheduled",
                       entity_type="scheduled_post", entity_id=str(staged.sp.id), level="info",
                       message=f"@{account.username} uchun post rejaga qo'shildi",
                       data={"scheduled_at": scheduled_at.isoformat()}))
    await db.commit()
    return staged.sp


async def cancel_scheduled(db: AsyncSession, post_id: uuid.UUID, user: User) -> None:
    sp = (await db.execute(select(ScheduledPost).where(ScheduledPost.id == post_id)
                           .with_for_update())).scalar_one_or_none()
    if sp is None:
        raise NotFound("Rejadagi post topilmadi")
    if sp.status != "scheduled":
        raise Conflict("Faqat hali joylanmagan (rejadagi) postni bekor qilish mumkin")
    sp.status = "cancelled"
    item = await db.get(ContentItem, sp.content_item_id)
    if item is not None:
        item.status = "cancelled"
    db.add(ActivityLog(actor_type="user", actor_id=str(user.id), action="post_cancelled",
                       entity_type="scheduled_post", entity_id=str(sp.id), level="info",
                       message="Rejadagi post bekor qilindi", data={}))
    await db.commit()


async def publish_scheduled(db: AsyncSession, settings: Settings, sp: ScheduledPost) -> None:
    """Called by the scheduler for a row it has already claimed (status='publishing')."""
    item = await db.get(ContentItem, sp.content_item_id)
    variant = await db.get(ContentVariant, sp.variant_id)
    media_format = item.format if item is not None else "image_post"
    kind = "video" if media_format == "reel" else "image"
    asset = (await db.execute(select(MediaAsset).where(
        MediaAsset.content_item_id == sp.content_item_id, MediaAsset.kind == kind)
        .order_by(MediaAsset.created_at))).scalars().first()
    needs_caption = media_format != "story"  # Stories have no caption
    if item is None or variant is None or asset is None or (needs_caption and not variant.caption):
        sp.status, sp.last_error = "failed", {"code": "DATA_MISSING",
                                              "message": "Post ma'lumotlari to'liq emas"}
        if item is not None:
            item.status = "failed"
        await db.commit()
        return
    try:
        account, graph = await graph_for_account(db, settings, sp.instagram_account_id)
    except MetaTokenInvalid as exc:
        # The account must be reconnected: keep the post and try again later (up to a day late)
        if now_utc() - _aware(sp.scheduled_at) < timedelta(hours=24):
            sp.status, sp.last_error = "scheduled", _error_payload(exc)
            sp.next_attempt_at = now_utc() + timedelta(minutes=30)
        else:
            sp.status, item.status, sp.last_error = "failed", "failed", _error_payload(exc)
        await db.commit()
        return
    except AppError as exc:
        sp.status, item.status, sp.last_error = "failed", "failed", _error_payload(exc)
        await db.commit()
        return
    try:
        image_url = _storage(settings, db).public_url(asset.storage_key)
    except AppError as exc:
        sp.status, item.status, sp.last_error = "failed", "failed", _error_payload(exc)
        await db.commit()
        return
    meta = asset.meta or {}
    with contextlib.suppress(Exception):  # outcome is already recorded on the row
        await _run_publish(db, sp=sp, item=item, account=account, graph=graph,
                           image_url=image_url, caption=variant.caption or "",
                           alt_text=meta.get("alt_text"),
                           ai_generated=bool(meta.get("ai_generated")),
                           actor_type="system",
                           actor_id="autopilot" if item.subtype == "autopilot" else "scheduler",
                           allow_retry=True, media_format=media_format)


async def upcoming_posts(db: AsyncSession, limit: int = 100) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(ScheduledPost, ContentVariant, InstagramAccount, ContentItem)
        .join(ContentVariant, ContentVariant.id == ScheduledPost.variant_id)
        .join(InstagramAccount, InstagramAccount.id == ScheduledPost.instagram_account_id)
        .join(ContentItem, ContentItem.id == ScheduledPost.content_item_id)
        .where(ScheduledPost.status.in_(("scheduled", "publishing", "container_created",
                                         "manual_action_required")))
        .order_by(ScheduledPost.scheduled_at).limit(limit)
    )).all()
    return [{
        "id": str(sp.id), "status": sp.status, "username": acc.username,
        "caption": _display_caption(v, item), "scheduled_at": sp.scheduled_at.isoformat(),
        "format": item.format, "autopilot": item.subtype in ("autopilot", "plan"),
        "attempts": sp.attempts,
        "next_attempt_at": sp.next_attempt_at.isoformat() if sp.next_attempt_at else None,
        "error": (sp.last_error or {}).get("message"),
    } for sp, v, acc, item in rows]


def _display_caption(v: ContentVariant, item: ContentItem) -> str:
    if v.caption:
        return v.caption[:200]
    return f"[{FORMAT_LABEL.get(item.format, item.format)}] {item.topic}"[:200]


TOKEN_REFRESH_AFTER = timedelta(days=7)


async def refresh_instagram_tokens(db: AsyncSession, settings: Settings) -> int:
    """Refresh Instagram-Login tokens older than 7 days. Returns the number refreshed."""
    cutoff = now_utc() - TOKEN_REFRESH_AFTER
    creds = (await db.execute(select(OAuthCredential).where(
        OAuthCredential.provider == "instagram", OAuthCredential.status == "valid",
        (OAuthCredential.last_refreshed_at.is_(None)) | (OAuthCredential.last_refreshed_at < cutoff),
    ))).scalars().all()
    cipher = _cipher(settings)
    done = 0
    for cred in creds:
        account = await db.get(InstagramAccount, cred.instagram_account_id)
        try:
            data = await refresh_instagram_token(cipher.decrypt(cred.access_token_encrypted))
        except MetaTokenInvalid as exc:
            cred.status = "invalid"
            if account is not None:
                account.status = "reauth_required"
            db.add(ActivityLog(actor_type="system", actor_id="scheduler",
                               action="token_refresh_failed", entity_type="instagram_account",
                               entity_id=str(cred.instagram_account_id), level="error",
                               message="Instagram tokeni yaroqsiz — akkauntni qayta ulang",
                               data={"code": exc.code}))
            await db.commit()
            continue
        except MetaError as exc:  # transient: try again on the next run
            log.warning("token refresh deferred: %s", exc.code)
            continue
        cred.access_token_encrypted = cipher.encrypt(str(data["access_token"]))
        cred.key_version = cipher.active_key_version
        cred.last_refreshed_at = now_utc()
        expires_in = data.get("expires_in")
        cred.expires_at = (now_utc() + timedelta(seconds=int(expires_in))) if expires_in else None
        db.add(ActivityLog(actor_type="system", actor_id="scheduler", action="token_refreshed",
                           entity_type="instagram_account",
                           entity_id=str(cred.instagram_account_id), level="info",
                           message="Instagram tokeni yangilandi", data={}))
        await db.commit()
        done += 1
    return done


async def recent_posts(db: AsyncSession, limit: int = 30) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(ScheduledPost, ContentVariant, InstagramAccount, PublishedPost, ContentItem)
        .join(ContentVariant, ContentVariant.id == ScheduledPost.variant_id)
        .join(InstagramAccount, InstagramAccount.id == ScheduledPost.instagram_account_id)
        .join(ContentItem, ContentItem.id == ScheduledPost.content_item_id)
        .outerjoin(PublishedPost, PublishedPost.scheduled_post_id == ScheduledPost.id)
        .order_by(ScheduledPost.created_at.desc()).limit(limit)
    )).all()
    return [{
        "id": str(sp.id), "status": sp.status, "username": acc.username,
        "caption": _display_caption(v, item), "created_at": sp.created_at.isoformat(),
        "format": item.format, "autopilot": item.subtype in ("autopilot", "plan"),
        "scheduled_at": sp.scheduled_at.isoformat(),
        "permalink": pp.permalink if pp else None, "ig_media_id": pp.ig_media_id if pp else None,
        "error": (sp.last_error or {}).get("message"),
    } for sp, v, acc, pp, item in rows]
