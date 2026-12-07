from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk, enum_check

PLAN_STATUS = (
    "pending",
    "researching",
    "planning",
    "generating",
    "quality_checking",
    "scheduled",
    "publishing",
    "published",
    "failed",
    "cancelled",
)
CONTENT_STATUS = (*PLAN_STATUS, "manual_action_required")
CONTENT_FORMATS = ("image_post", "carousel", "reel", "story")


class DailyPlan(UUIDPk, Timestamps, Base):
    __tablename__ = "daily_plans"
    __table_args__ = (
        enum_check("status", PLAN_STATUS),
        Index("ix_daily_plans_account_date", "instagram_account_id", "plan_date"),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    plan_date: Mapped[date] = mapped_column(Date, nullable=False)
    raw_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    parsed: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    budget_usd: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    spent_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False, default=Decimal(0))
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class ContentItem(UUIDPk, Timestamps, Base):
    __tablename__ = "content_items"
    __table_args__ = (
        enum_check("format", CONTENT_FORMATS),
        enum_check("status", CONTENT_STATUS),
        CheckConstraint("qc_score IS NULL OR qc_score BETWEEN 0 AND 100", name="qc_score_range"),
        Index("ix_content_items_account_status", "instagram_account_id", "status"),
        Index("ix_content_items_planned_publish_at", "planned_publish_at"),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    daily_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("daily_plans.id", ondelete="SET NULL")
    )
    pillar_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_pillars.id", ondelete="SET NULL")
    )
    format: Mapped[str] = mapped_column(String(32), nullable=False)
    subtype: Mapped[str | None] = mapped_column(String(64))
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    goal: Mapped[str | None] = mapped_column(Text)
    language: Mapped[str] = mapped_column(String(8), nullable=False, default="uz")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    selected_variant_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "content_variants.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_content_items_selected_variant_id_content_variants",
        ),
    )
    qc_score: Mapped[int | None] = mapped_column(SmallInteger)
    qc_report: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    auto_publish_allowed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    planned_publish_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContentVariant(UUIDPk, Timestamps, Base):
    __tablename__ = "content_variants"
    __table_args__ = (
        UniqueConstraint("content_item_id", "version"),
        CheckConstraint(
            "caption IS NULL OR char_length(caption) <= 2200", name="caption_max_len"
        ),
        CheckConstraint(
            "hashtags IS NULL OR cardinality(hashtags) <= 30", name="hashtags_max_count"
        ),
    )

    content_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    caption: Mapped[str | None] = mapped_column(Text)
    hashtags: Mapped[list[str]] = mapped_column(ARRAY(String(128)), default=list)
    cta: Mapped[str | None] = mapped_column(Text)
    slides: Mapped[list[Any] | None] = mapped_column(JSONB)
    reel_script: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    story_spec: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_by_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )


class HookType(UUIDPk, Timestamps, Base):
    __tablename__ = "hook_types"
    __table_args__ = (CheckConstraint("number BETWEEN 1 AND 29", name="number_range"),)

    number: Mapped[int] = mapped_column(SmallInteger, unique=True, nullable=False)
    key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    best_for: Mapped[list[str]] = mapped_column(ARRAY(String(128)), default=list)
    patterns: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    risk_notes: Mapped[str | None] = mapped_column(Text)


class HookUsage(UUIDPk, Timestamps, Base):
    __tablename__ = "hook_usages"
    __table_args__ = (
        UniqueConstraint("content_item_id", "hook_type_id"),
        CheckConstraint("score BETWEEN 0 AND 100", name="score_range"),
        CheckConstraint("rank BETWEEN 1 AND 3", name="rank_range"),
        Index(
            "uq_hook_usages_one_selected",
            "content_item_id",
            unique=True,
            postgresql_where=text("is_selected"),
        ),
    )

    content_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_items.id", ondelete="CASCADE"), nullable=False
    )
    hook_type_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("hook_types.id", ondelete="RESTRICT"), nullable=False
    )
    rank: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    criteria: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    hook_text: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text)
    is_selected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class MediaAsset(UUIDPk, Timestamps, Base):
    __tablename__ = "media_assets"
    __table_args__ = (
        enum_check("kind", ("image", "video", "audio", "subtitle", "cover")),
        enum_check("source", ("upload", "generated_image", "generated_video", "rendered")),
        enum_check("status", ("processing", "ready", "failed")),
        Index("ix_media_assets_sha256", "sha256"),
        Index("ix_media_assets_content_item", "content_item_id"),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    content_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("content_items.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(1024), unique=True, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64))
    provider: Mapped[str | None] = mapped_column(String(64))
    position: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="processing")
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    uploaded_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
