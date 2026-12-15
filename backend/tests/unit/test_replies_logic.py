from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.services.replies import DM_MAX_BYTES, clean_reply, dm_items

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def _t(minutes: int) -> str:
    return (NOW - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S+0000")


def test_comment_reply_is_one_line_and_short() -> None:
    out = clean_reply("Rahmat!\n\n" + "juda " * 100, "comment")
    assert "\n" not in out and len(out) <= 300 and out.endswith("…")


def test_dm_reply_fits_meta_byte_limit_with_uzbek_letters() -> None:
    out = clean_reply("Oʻzbekiston gʻoyalari " * 80, "dm")
    assert len(out.encode()) <= DM_MAX_BYTES + 3 and out.endswith("…")
    assert clean_reply("  Salom   do'stim  ", "dm") == "Salom do'stim"


def test_dm_items_join_unanswered_messages_and_skip_ours() -> None:
    convs = [{"id": "T", "messages": {"data": [
        {"id": "3", "created_time": _t(1), "message": "Narxi?", "from": {"id": "u"}},
        {"id": "2", "created_time": _t(2), "message": "Salom", "from": {"id": "u"}},
        {"id": "1", "created_time": _t(3), "message": "Xush kelibsiz", "from": {"id": "me"}},
    ]}}, {"id": "T2", "messages": {"data": [
        {"id": "9", "created_time": _t(1), "message": "ok", "from": {"id": "me"}}]}}]
    items = dm_items(convs, ig_user_id="me", username="brand", now=NOW)
    assert len(items) == 1
    it = items[0]
    assert (it.external_id, it.author_id, it.text) == ("3", "u", "Salom\nNarxi?")
    assert "Biz: Xush kelibsiz" in it.context


async def test_reconnect_forgets_old_permission_pauses() -> None:
    import fakeredis

    from app.services import replies

    r = fakeredis.FakeAsyncRedis()
    await r.set("replies:perm:comment", "API access blocked")
    await r.set("replies:perm:dm", "API access blocked")
    await replies.forget_permission_problems(r)
    assert await r.get("replies:perm:comment") is None and await r.get("replies:perm:dm") is None
