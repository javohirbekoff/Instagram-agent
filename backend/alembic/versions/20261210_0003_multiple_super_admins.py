"""Allow several Super Admin accounts (switching the owner's Google account).

Drops the partial unique index that allowed only one ``super_admin`` row. A fresh database
built by revision 0001 from the current models never has it, hence ``IF EXISTS``.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_users_single_super_admin")


def downgrade() -> None:
    # Fails if more than one super admin exists — demote the extra ones first.
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_single_super_admin "
        "ON users (role) WHERE role = 'super_admin'"
    )
