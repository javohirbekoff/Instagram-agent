from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk, enum_check

PROVIDERS = ("anthropic", "meta", "google", "image", "video", "storage")


class ActivityLog(UUIDPk, Timestamps, Base):
    __tablename__ = "activity_logs"
    __table_args__ = (
        enum_check("actor_type", ("user", "agent", "system")),
        enum_check("level", ("debug", "info", "warning", "error", "critical")),
        Index("ix_activity_logs_created_at", "created_at"),
        Index("ix_activity_logs_entity", "entity_type", "entity_id"),
        Index("ix_activity_logs_level", "level"),
    )

    actor_type: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class Notification(UUIDPk, Timestamps, Base):
    __tablename__ = "notifications"
    __table_args__ = (
        enum_check("severity", ("info", "success", "warning", "error")),
        Index("ix_notifications_user_read", "user_id", "read_at"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="info")
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str | None] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(String(64))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class APIUsage(UUIDPk, Timestamps, Base):
    __tablename__ = "api_usages"
    __table_args__ = (
        enum_check("provider", PROVIDERS),
        Index("ix_api_usages_provider_created", "provider", "created_at"),
    )

    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    operation: Mapped[str] = mapped_column(String(128), nullable=False)
    status_code: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    provider_request_id: Mapped[str | None] = mapped_column(String(128))
    input_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_units: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    agent_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_executions.id", ondelete="SET NULL")
    )


class CostRecord(UUIDPk, Timestamps, Base):
    __tablename__ = "cost_records"
    __table_args__ = (
        enum_check("provider", PROVIDERS),
        Index("ix_cost_records_cost_date", "cost_date"),
    )

    api_usage_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("api_usages.id", ondelete="SET NULL"), unique=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    unit: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(20, 4), nullable=False)
    pricing_version: Mapped[str] = mapped_column(String(64), nullable=False)
    cost_date: Mapped[date] = mapped_column(Date, nullable=False)
    daily_plan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("daily_plans.id", ondelete="SET NULL")
    )


class SystemSetting(UUIDPk, Timestamps, Base):
    __tablename__ = "system_settings"
    __table_args__ = (
        CheckConstraint("NOT is_secret OR value IS NULL", name="secret_not_plain"),
    )

    key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    # none_as_null: Python None -> SQL NULL (not JSON 'null'); required by secret_not_plain.
    value: Mapped[Any | None] = mapped_column(JSONB(none_as_null=True))
    value_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    is_secret: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )


class AuditEvent(UUIDPk, Timestamps, Base):
    """Append-only (enforced by a trigger in the initial migration)."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_created_at", "created_at"),
        Index("ix_audit_events_type", "event_type"),
    )

    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL")
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    ip_hash: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)


class MediaBlob(UUIDPk, Timestamps, Base):
    """Built-in image storage: used when no S3/R2 is configured. Served publicly at
    ``APP_BASE_URL/media/<key>`` so Instagram can download it (keys contain random UUIDs)."""

    __tablename__ = "media_blobs"

    key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
