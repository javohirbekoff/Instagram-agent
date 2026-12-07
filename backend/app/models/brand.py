from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk, enum_check


class BrandProfile(UUIDPk, Timestamps, Base):
    __tablename__ = "brand_profiles"
    __table_args__ = (enum_check("story_sticker_policy", ("manual", "publish_without_sticker")),)

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("instagram_accounts.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    niche: Mapped[str | None] = mapped_column(String(255))
    description: Mapped[str | None] = mapped_column(Text)
    default_language: Mapped[str] = mapped_column(String(8), nullable=False, default="uz")
    target_locations: Mapped[list[str]] = mapped_column(ARRAY(String(128)), default=list)
    default_cta: Mapped[str | None] = mapped_column(String(500))
    default_hashtags: Mapped[list[str]] = mapped_column(ARRAY(String(128)), default=list)
    posting_windows: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    banned_topics: Mapped[list[str]] = mapped_column(ARRAY(String(255)), default=list)
    compliance_rules: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    story_sticker_policy: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    ai_label_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class BrandVoice(UUIDPk, Timestamps, Base):
    __tablename__ = "brand_voices"
    __table_args__ = (
        Index(
            "uq_brand_voices_one_active",
            "brand_profile_id",
            unique=True,
            postgresql_where=text("is_active"),
        ),
    )

    brand_profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("brand_profiles.id", ondelete="CASCADE"), nullable=False
    )
    tone: Mapped[str] = mapped_column(String(255), nullable=False)
    style_rules: Mapped[str | None] = mapped_column(Text)
    do_list: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    dont_list: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    examples: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class MarketingStrategy(UUIDPk, Timestamps, Base):
    __tablename__ = "marketing_strategies"
    __table_args__ = (
        enum_check("period_type", ("weekly", "monthly")),
        enum_check("status", ("draft", "active", "archived")),
        CheckConstraint("period_end >= period_start", name="period_order"),
        Index(
            "uq_marketing_strategies_one_active",
            "instagram_account_id",
            "period_type",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    period_type: Mapped[str] = mapped_column(String(16), nullable=False)
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    goal: Mapped[str] = mapped_column(Text, nullable=False)
    audience_summary: Mapped[str | None] = mapped_column(Text)
    topics: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    formats: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    frequency: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    cta: Mapped[str | None] = mapped_column(Text)
    kpis: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    measurement_method: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="draft")
    created_by_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )


class AudienceSegment(UUIDPk, Timestamps, Base):
    __tablename__ = "audience_segments"

    strategy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("marketing_strategies.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    pains: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    desires: Mapped[list[str]] = mapped_column(ARRAY(Text), default=list)
    demographics: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ContentPillar(UUIDPk, Timestamps, Base):
    __tablename__ = "content_pillars"
    __table_args__ = (UniqueConstraint("instagram_account_id", "name"),)

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"), nullable=False
    )
    strategy_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("marketing_strategies.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    weight: Mapped[Decimal] = mapped_column(Numeric(4, 2), nullable=False, default=Decimal("1.00"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
