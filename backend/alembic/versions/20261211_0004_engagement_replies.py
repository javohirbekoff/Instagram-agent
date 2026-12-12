"""Auto-replies to comments and Direct messages (engagement_replies).

Revision 0001 builds the schema from the current model snapshot, so a fresh database already
has this table after 0001; an existing database gets it here.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table("engagement_replies"):
        return
    op.create_table(
        "engagement_replies",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("instagram_account_id", UUID(as_uuid=True),
                  sa.ForeignKey("instagram_accounts.id", ondelete="CASCADE",
                                name="fk_engagement_replies_instagram_account_id_instagram_accounts"),
                  nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("external_id", sa.String(128), nullable=False),
        sa.Column("thread_id", sa.String(128)),
        sa.Column("author_id", sa.String(64)),
        sa.Column("author_username", sa.String(64)),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("reply_text", sa.Text()),
        sa.Column("reply_external_id", sa.String(128)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(300)),
        sa.Column("received_at", sa.DateTime(timezone=True)),
        sa.Column("replied_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('comment', 'dm')", name="kind_valid"),
        sa.CheckConstraint("status IN ('replied', 'skipped', 'failed', 'needs_owner')",
                           name="status_valid"),
        sa.UniqueConstraint("kind", "external_id",
                            name="uq_engagement_replies_kind_external_id"),
    )
    op.create_index("ix_engagement_replies_account_created", "engagement_replies",
                    ["instagram_account_id", "created_at"])


def downgrade() -> None:
    op.drop_table("engagement_replies")
