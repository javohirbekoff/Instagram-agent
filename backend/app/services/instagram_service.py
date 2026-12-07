"""Connect Instagram accounts and publish image posts (with idempotency + full history)."""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.crypto import TokenCipher
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.core.timeutil import now_utc
from app.integrations.meta.graph import Host, MetaError, MetaGraph, MetaTokenInvalid
from app.integrations.storage import S3Storage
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

_HOST_TO_PROVIDER: dict[Host, str] = {"facebook": "facebook", "instagram": "instagram"}
_PROVIDER_TO_HOST: dict[str, Host] = {"facebook": "facebook", "instagram": "instagram"}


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
    token = token.strip()
    if len(token) < 20:
        raise ValidationFailed("Token juda qisqa")
    discovered = None
    last_error: MetaError | None = None
    for host in ("facebook", "instagram"):
        try:
            graph = MetaGraph(version=settings.meta_graph_api_version, token=token, host=host)  # type: ignore[arg-type]
            discovered = await graph.discover_accounts()
            if discovered:
                break
        except MetaError as exc:
            last_error = exc
    if not discovered:
        if last_error:
            raise last_error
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
    return account, MetaGraph(version=settings.meta_graph_api_version, token=token,
                              host=_PROVIDER_TO_HOST[cred.provider])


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


async def publish_image_now(db: AsyncSession, settings: Settings, *, account_id: uuid.UUID,
                            user: User, raw_image: bytes, caption: str,
                            alt_text: str | None, ai_generated_media: bool,
                            topic: str | None = None) -> PublishResult:
    caption = caption.strip()
    if not caption or len(caption) > 2200:
        raise ValidationFailed("Caption 1–2200 belgi bo'lishi kerak")
    if caption.count("#") > 30:
        raise ValidationFailed("Instagram 30 tadan ortiq hashtagga ruxsat bermaydi")

    account, graph = await graph_for_account(db, settings, account_id)
    prepared = prepare_instagram_image(raw_image)
    image_sha = hashlib.sha256(prepared.data).hexdigest()
    idem = publish_idempotency_key(account.id, caption, image_sha)

    existing = (await db.execute(
        select(ScheduledPost).where(ScheduledPost.idempotency_key == idem))).scalar_one_or_none()
    if existing is not None and existing.status in ("published", "publishing", "container_created"):
        raise Conflict("Bu post allaqachon joylangan yoki joylanmoqda (dublikat himoyasi)")
    if existing is not None:  # previous failed attempt: free the key for a clean retry
        existing.idempotency_key = f"{idem}:failed:{uuid.uuid4().hex[:8]}"
        await db.flush()

    used, total = await graph.publishing_quota(account.ig_user_id)
    if used is not None and total is not None and used >= total:
        raise Conflict(f"Instagram kunlik nashr limiti tugagan ({used}/{total})")

    storage = S3Storage(settings)
    key = f"instagram/{account.id}/{now_utc():%Y/%m}/{image_sha[:32]}.jpg"
    image_url = await storage.put(key, prepared.data, "image/jpeg")

    hashtags = [w for w in caption.split() if w.startswith("#")][:30]
    item = ContentItem(instagram_account_id=account.id, format="image_post", subtype="manual",
                       topic=(topic or caption[:120]), status="publishing",
                       auto_publish_allowed=False, planned_publish_at=now_utc())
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
                      sha256=image_sha, status="ready", uploaded_by_user_id=user.id))
    sp = ScheduledPost(content_item_id=item.id, variant_id=variant.id,
                       instagram_account_id=account.id, scheduled_at=now_utc(),
                       status="publishing", idempotency_key=idem, attempts=1)
    db.add(sp)
    await db.commit()

    try:
        container = await graph.create_image_container(
            account.ig_user_id, image_url=image_url, caption=caption, alt_text=alt_text,
            ai_generated=ai_generated_media)
        sp.ig_container_id, sp.status = container, "container_created"
        await db.commit()
        await graph.wait_container_ready(container, attempts=10, delay=2.0)
        media_id = await graph.publish_container(account.ig_user_id, container)
    except Exception as exc:
        sp.status = "failed"
        if isinstance(exc, MetaError):
            sp.last_error = {"code": exc.code, "message": exc.message, **exc.details}
        else:
            sp.last_error = {"code": "PUBLISH_FAILED", "message": type(exc).__name__}
        item.status = "failed"
        if isinstance(exc, MetaTokenInvalid):
            account.status = "reauth_required"
        db.add(ActivityLog(actor_type="user", actor_id=str(user.id), action="publish_failed",
                           entity_type="scheduled_post", entity_id=str(sp.id), level="error",
                           message=str(sp.last_error.get("message"))[:500], data=sp.last_error))
        await db.commit()
        raise

    permalink = await graph.permalink(media_id)
    sp.status, item.status = "published", "published"
    db.add(PublishedPost(scheduled_post_id=sp.id, instagram_account_id=account.id,
                         ig_media_id=media_id, media_product_type="FEED", permalink=permalink,
                         published_at=now_utc()))
    db.add(ActivityLog(actor_type="user", actor_id=str(user.id), action="published",
                       entity_type="published_post", entity_id=media_id, level="info",
                       message=f"@{account.username} ga post joylandi",
                       data={"permalink": permalink}))
    await db.commit()
    return PublishResult(ig_media_id=media_id, permalink=permalink, image_url=image_url,
                         cropped=prepared.cropped)


async def recent_posts(db: AsyncSession, limit: int = 30) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(ScheduledPost, ContentVariant, InstagramAccount, PublishedPost)
        .join(ContentVariant, ContentVariant.id == ScheduledPost.variant_id)
        .join(InstagramAccount, InstagramAccount.id == ScheduledPost.instagram_account_id)
        .outerjoin(PublishedPost, PublishedPost.scheduled_post_id == ScheduledPost.id)
        .order_by(ScheduledPost.created_at.desc()).limit(limit)
    )).all()
    return [{
        "id": str(sp.id), "status": sp.status, "username": acc.username,
        "caption": (v.caption or "")[:200], "created_at": sp.created_at.isoformat(),
        "permalink": pp.permalink if pp else None, "ig_media_id": pp.ig_media_id if pp else None,
        "error": (sp.last_error or {}).get("message"),
    } for sp, v, acc, pp in rows]
