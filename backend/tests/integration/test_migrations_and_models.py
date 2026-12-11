from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.pool import NullPool

from app.db.base import Base
from app.models import (
    AdminAccount,
    AuditEvent,
    ContentItem,
    ContentVariant,
    HookType,
    HookUsage,
    InstagramAccount,
    ScheduledPost,
    User,
)
from tests.integration.conftest import DB_URL, alembic_config

pytestmark = pytest.mark.db


def test_upgrade_creates_all_tables_and_downgrade_is_clean(migrated_db: str) -> None:
    engine = create_engine(migrated_db, poolclass=NullPool)
    tables = set(inspect(engine).get_table_names())
    assert set(Base.metadata.tables) <= tables
    assert len(Base.metadata.tables) == 30  # 29 + media_blobs (built-in image storage)

    command.downgrade(alembic_config(), "base")
    assert set(inspect(engine).get_table_names()) <= {"alembic_version"}
    command.upgrade(alembic_config(), "head")
    assert set(Base.metadata.tables) <= set(inspect(engine).get_table_names())
    engine.dispose()


async def test_several_super_admins_allowed(db: AsyncSession) -> None:
    """The owner may sign in with more than one Google account (GOOGLE_ADMIN_EMAIL list)."""
    db.add(User(email="a@example.com", role="super_admin"))
    await db.commit()
    db.add(User(email="b@example.com", role="super_admin"))
    await db.commit()


def test_0003_drops_old_single_admin_index(migrated_db: str) -> None:
    """A database created before 0003 still has the old index; upgrading removes it."""
    engine = create_engine(migrated_db, poolclass=NullPool)
    command.downgrade(alembic_config(), "0002")
    with engine.begin() as conn:
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_users_single_super_admin "
                          "ON users (role) WHERE role = 'super_admin'"))
    command.upgrade(alembic_config(), "head")
    names = {i["name"] for i in inspect(engine).get_indexes("users")}
    assert "uq_users_single_super_admin" not in names
    engine.dispose()


async def test_audit_events_are_append_only(db: AsyncSession) -> None:
    db.add(AuditEvent(event_type="x", data={}))
    await db.commit()
    with pytest.raises(DBAPIError):
        await db.execute(text("UPDATE audit_events SET event_type='y'"))
    await db.rollback()
    with pytest.raises(DBAPIError):
        await db.execute(text("DELETE FROM audit_events"))


async def _content(db: AsyncSession) -> tuple[ContentItem, ContentVariant, InstagramAccount]:
    owner = User(email="o@example.com", role="super_admin")
    db.add(owner)
    await db.flush()
    ws = AdminAccount(owner_user_id=owner.id, name="ws")
    db.add(ws)
    await db.flush()
    ig = InstagramAccount(admin_account_id=ws.id, ig_user_id="1784", username="x", login_type="instagram_login")
    db.add(ig)
    await db.flush()
    item = ContentItem(instagram_account_id=ig.id, format="reel", topic="t")
    db.add(item)
    await db.flush()
    variant = ContentVariant(content_item_id=item.id, version=1, caption="c", hashtags=["a"])
    db.add(variant)
    await db.flush()
    return item, variant, ig


async def test_hook_score_range_enforced(db: AsyncSession) -> None:
    item, _, _ = await _content(db)
    hook = HookType(number=1, key="curiosity", name="Curiosity Hook", description="d")
    db.add(hook)
    await db.flush()
    db.add(HookUsage(content_item_id=item.id, hook_type_id=hook.id, rank=1, score=101, hook_text="h", criteria={}))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_hashtag_limit_enforced(db: AsyncSession) -> None:
    item, _, _ = await _content(db)
    db.add(ContentVariant(content_item_id=item.id, version=2, hashtags=[f"h{i}" for i in range(31)]))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_duplicate_active_schedule_rejected(db: AsyncSession) -> None:
    item, variant, ig = await _content(db)
    at = datetime(2026, 12, 8, 13, tzinfo=UTC)

    def sp(key: str, status: str = "scheduled") -> ScheduledPost:
        return ScheduledPost(
            content_item_id=item.id, variant_id=variant.id, instagram_account_id=ig.id,
            scheduled_at=at, idempotency_key=key, status=status,
        )

    db.add(sp("k1"))
    await db.flush()
    db.add(sp("k2"))
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_duplicate_idempotency_key_rejected(db: AsyncSession) -> None:
    item, variant, ig = await _content(db)
    at = datetime(2026, 12, 8, 13, tzinfo=UTC)
    db.add(ScheduledPost(content_item_id=item.id, variant_id=variant.id, instagram_account_id=ig.id,
                         scheduled_at=at, idempotency_key="same", status="cancelled"))
    await db.flush()
    db.add(ScheduledPost(content_item_id=item.id, variant_id=variant.id, instagram_account_id=ig.id,
                         scheduled_at=at, idempotency_key="same", status="scheduled"))
    with pytest.raises(IntegrityError):
        await db.flush()


def test_db_url_is_test_database() -> None:
    assert "test" in DB_URL, "Refusing to run destructive tests against a non-test database"
    assert uuid.uuid4()  # keep import used
