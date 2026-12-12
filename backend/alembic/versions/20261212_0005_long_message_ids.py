"""Instagram Direct message ids are ~200 characters: widen engagement_replies id columns.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = ("external_id", "thread_id", "reply_external_id")


def upgrade() -> None:
    for col in _COLUMNS:
        op.alter_column("engagement_replies", col, type_=sa.String(512),
                        existing_type=sa.String(128))


def downgrade() -> None:
    for col in _COLUMNS:
        op.alter_column("engagement_replies", col, type_=sa.String(128),
                        existing_type=sa.String(512))
