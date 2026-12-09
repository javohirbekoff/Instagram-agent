"""Image storage that Instagram can download from.

* ``S3Storage`` — S3-compatible (Cloudflare R2, AWS S3, ...): Meta downloads from
  ``S3_PUBLIC_BASE_URL/<key>``, so the bucket (or a custom domain) must be publicly readable.
* ``DbStorage`` — built-in, zero-setup: bytes live in PostgreSQL (``media_blobs``) and are served
  by this app at ``APP_BASE_URL/media/<key>``. Needs a public https APP_BASE_URL (e.g. Railway);
  on localhost Instagram cannot reach the file, so it refuses with a clear message.
"""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlsplit

from app.core.errors import ExternalServiceError, ProviderNotConnected

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession


class StorageError(ExternalServiceError):
    code = "STORAGE_UPLOAD_FAILED"


class S3Storage:
    def __init__(self, settings: Settings) -> None:
        if not (settings.s3_endpoint_url and settings.s3_bucket and settings.s3_access_key_id
                and settings.s3_secret_access_key.get_secret_value() and settings.s3_public_base_url):
            raise ProviderNotConnected("Rasm saqlash (S3/R2) sozlanmagan — Kalitlar sahifasida kiriting")
        import boto3
        from botocore.config import Config

        self._bucket = settings.s3_bucket
        self._public = settings.s3_public_base_url.rstrip("/")
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key_id,
            aws_secret_access_key=settings.s3_secret_access_key.get_secret_value(),
            region_name=settings.s3_region or "auto",
            config=Config(retries={"max_attempts": 3, "mode": "standard"},
                          connect_timeout=10, read_timeout=60),
        )

    def public_url(self, key: str) -> str:
        return f"{self._public}/{key}"

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        from botocore.exceptions import BotoCoreError, ClientError

        try:
            await run_in_threadpool(
                self._client.put_object, Bucket=self._bucket, Key=key, Body=data,
                ContentType=content_type, CacheControl="public, max-age=31536000, immutable",
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Rasmni saqlab bo'lmadi: {type(exc).__name__}") from exc
        return f"{self._public}/{key}"


class Storage(Protocol):
    def public_url(self, key: str) -> str: ...

    async def put(self, key: str, data: bytes, content_type: str) -> str: ...


def s3_configured(s: Settings) -> bool:
    return bool(s.s3_endpoint_url and s.s3_bucket and s.s3_access_key_id
                and s.s3_secret_access_key.get_secret_value() and s.s3_public_base_url)


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


def builtin_storage_usable(s: Settings) -> bool:
    """Instagram must be able to download from APP_BASE_URL: public https host only."""
    url = urlsplit(s.app_base_url)
    host = (url.hostname or "").lower()
    return url.scheme == "https" and host not in _LOCAL_HOSTS and not host.endswith(".local")


MEDIA_PREFIX = "/media/"


class DbStorage:
    def __init__(self, db: AsyncSession, settings: Settings) -> None:
        if not builtin_storage_usable(settings):
            raise ProviderNotConnected(
                "Ichki rasm saqlash faqat internetga ochiq https manzilda ishlaydi "
                f"(hozir APP_BASE_URL={settings.app_base_url}). Instagram localhost'dagi rasmni "
                "yuklab ololmaydi. Saytni Railway'ga joylang yoki R2/S3 kalitlarini kiriting.")
        self._db = db
        self._base = settings.app_base_url.rstrip("/")

    def public_url(self, key: str) -> str:
        return f"{self._base}{MEDIA_PREFIX}{key}"

    async def put(self, key: str, data: bytes, content_type: str) -> str:
        from sqlalchemy import select

        from app.models import MediaBlob

        existing = (await self._db.execute(
            select(MediaBlob).where(MediaBlob.key == key))).scalar_one_or_none()
        if existing is None:
            self._db.add(MediaBlob(key=key, content_type=content_type, size_bytes=len(data),
                                   data=data))
            await self._db.flush()
        return self.public_url(key)


def get_storage(settings: Settings, db: AsyncSession) -> Storage:
    """R2/S3 when configured, otherwise the built-in database storage."""
    if s3_configured(settings):
        return S3Storage(settings)
    return DbStorage(db, settings)
