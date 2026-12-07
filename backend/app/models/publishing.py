from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk, enum_check

SCHEDULED_POST_STATUS = (
    "scheduled",
    "queued",
    "container_created",
    "publishing",
    "published",
    "failed",
    "cancelled",
    "manual_action_required",
)


class ScheduledPost(UUIDPk, Timestamps, Base):
    __tablename__ = "scheduled_posts"
    __table_args__ = (
        enum_check("status", SCHEDULED_POST_STATUS),
        Index("ix_scheduled_posts_status_scheduled_at", "status", "scheduled_at"),
        Index(
            "uq_scheduled_posts_one_active_per_item",
            "content_item_id",
            unique=True,
            postgresql_where=text("status NOT IN ('cancelled', 'failed')"),
        ),
    )

    content_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False
    )
    variant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_variants.id", ondelete="RESTRICT"), nullable=False
    )
    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="Asia/Tashkent")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="scheduled")
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    ig_container_id: Mapped[str | None] = mapped_column(String(64))
    child_container_ids: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class PublishedPost(UUIDPk, Timestamps, Base):
    __tablename__ = "published_posts"

    scheduled_post_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("scheduled_posts.id", ondelete="RESTRICT"),
        unique=True,
        nullable=False,
    )
    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="RESTRICT"), nullable=False
    )
    ig_media_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    media_product_type: Mapped[str | None] = mapped_column(String(32))
    permalink: Mapped[str | None] = mapped_column(String(2048))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class InstagramInsight(UUIDPk, Timestamps, Base):
    """Metrics stored exactly as the API returns them; missing metrics are never estimated."""

    __tablename__ = "instagram_insights"
    __table_args__ = (
        Index(
            "uq_instagram_insights_point",
            "instagram_account_id",
            text("COALESCE(published_post_id, '00000000-0000-0000-0000-000000000000'::uuid)"),
            "metric",
            "period",
            "end_time",
            unique=True,
        ),
        Index("ix_instagram_insights_post", "published_post_id"),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    published_post_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("published_posts.id", ondelete="CASCADE")
    )
    metric: Mapped[str] = mapped_column(String(64), nullable=False)
    period: Mapped[str] = mapped_column(String(32), nullable=False)
    value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    breakdown: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    collected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class Competitor(UUIDPk, Timestamps, Base):
    __tablename__ = "competitors"
    __table_args__ = (
        enum_check("status", ("active", "not_found", "not_business", "requires_facebook_login")),
        Index(
            "uq_competitors_account_username",
            "instagram_account_id",
            text("lower(username)"),
            unique=True,
        ),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    username: Mapped[str] = mapped_column(String(64), nullable=False)
    ig_user_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="requires_facebook_login"
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)


class CompetitorSnapshot(UUIDPk, Timestamps, Base):
    __tablename__ = "competitor_snapshots"
    __table_args__ = (Index("ix_competitor_snapshots_competitor_time", "competitor_id", "captured_at"),)

    competitor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("competitors.id", ondelete="CASCADE"), nullable=False
    )
    followers_count: Mapped[int | None] = mapped_column(Integer)
    media_count: Mapped[int | None] = mapped_column(Integer)
    recent_media: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
