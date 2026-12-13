from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    ARRAY,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk, enum_check

IG_ACCOUNT_STATUS = ("connected", "token_expiring", "reauth_required", "disconnected")
LOGIN_TYPES = ("instagram_login", "facebook_login", "session")
CREDENTIAL_PROVIDERS = ("instagram", "facebook", "instagram_session")


class InstagramAccount(UUIDPk, Timestamps, Base):
    __tablename__ = "instagram_accounts"
    __table_args__ = (
        enum_check("status", IG_ACCOUNT_STATUS),
        enum_check("login_type", LOGIN_TYPES),
        Index("ix_instagram_accounts_admin_status", "admin_account_id", "status"),
    )

    admin_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("admin_accounts.id", ondelete="CASCADE"), nullable=False
    )
    ig_user_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    account_type: Mapped[str | None] = mapped_column(String(32))
    name: Mapped[str | None] = mapped_column(String(255))
    profile_picture_url: Mapped[str | None] = mapped_column(String(2048))
    login_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="connected")
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class OAuthCredential(UUIDPk, Timestamps, Base):
    """Meta tokens, encrypted with MultiFernet. Google tokens are never stored."""

    __tablename__ = "oauth_credentials"
    __table_args__ = (
        enum_check("provider", CREDENTIAL_PROVIDERS),
        enum_check("status", ("valid", "expiring", "expired", "revoked")),
        UniqueConstraint("instagram_account_id", "provider"),
        Index("ix_oauth_credentials_expires_at", "expires_at"),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    access_token_encrypted: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    token_type: Mapped[str | None] = mapped_column(String(32))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(128)), nullable=False, default=list)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_refreshed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    key_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="valid")
