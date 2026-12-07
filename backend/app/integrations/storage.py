"""S3-compatible object storage (Cloudflare R2, AWS S3, ...). Meta downloads media from
``S3_PUBLIC_BASE_URL/<key>``, so the bucket (or a custom domain) must be publicly readable."""

from __future__ import annotations

from starlette.concurrency import run_in_threadpool

from app.core.config import Settings
from app.core.errors import ExternalServiceError, ProviderNotConnected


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
