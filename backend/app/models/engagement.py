"""Comments and Direct messages the agent answered (or chose not to)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, Timestamps, UUIDPk, enum_check

REPLY_KINDS = ("comment", "dm")
REPLY_STATUSES = ("replied", "skipped", "failed", "needs_owner")


class EngagementReply(UUIDPk, Timestamps, Base):
    __tablename__ = "engagement_replies"
    __table_args__ = (
        enum_check("kind", REPLY_KINDS),
        enum_check("status", REPLY_STATUSES),
        UniqueConstraint("kind", "external_id"),
        Index("ix_engagement_replies_account_created", "instagram_account_id", "created_at"),
    )

    instagram_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("instagram_accounts.id", ondelete="CASCADE"),
        nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)  # comment / message id
    thread_id: Mapped[str | None] = mapped_column(String(512))  # media id / conversation id
    author_id: Mapped[str | None] = mapped_column(String(64))
    author_username: Mapped[str | None] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reply_text: Mapped[str | None] = mapped_column(Text)
    reply_external_id: Mapped[str | None] = mapped_column(String(512))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(300))
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
