"""Allow Instagram accounts connected with browser cookies (login_type 'session').

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-13
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_LOGIN = "ck_instagram_accounts_login_type_valid"
_PROVIDER = "ck_oauth_credentials_provider_valid"


def _replace(table: str, name: str, condition: str) -> None:
    op.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS "{name}"')
    op.execute(f'ALTER TABLE {table} ADD CONSTRAINT "{name}" CHECK ({condition})')


def upgrade() -> None:
    _replace("instagram_accounts", _LOGIN,
             "login_type IN ('instagram_login', 'facebook_login', 'session')")
    _replace("oauth_credentials", _PROVIDER,
             "provider IN ('instagram', 'facebook', 'instagram_session')")


def downgrade() -> None:
    op.execute("DELETE FROM oauth_credentials WHERE provider = 'instagram_session'")
    op.execute("UPDATE instagram_accounts SET status = 'disconnected', "
               "login_type = 'instagram_login' WHERE login_type = 'session'")
    _replace("instagram_accounts", _LOGIN,
             "login_type IN ('instagram_login', 'facebook_login')")
    _replace("oauth_credentials", _PROVIDER, "provider IN ('instagram', 'facebook')")
