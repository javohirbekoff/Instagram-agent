"""Auto-replies to comments and Direct messages, against a fake Meta Graph and a fake AI."""

from __future__ import annotations

import json
from datetime import timedelta

import fakeredis
import pytest
from sqlalchemy import select

from app.core.timeutil import now_utc
from app.integrations.llm.base import LLMResult
from app.integrations.meta.graph import MetaGraph, MetaPermissionError
from app.models import ActivityLog, EngagementReply
from tests.integration.test_autopilot import _maker, _rows
from tests.integration.test_scheduler import _setup

pytestmark = pytest.mark.db
ME = "xasan_test"  # username of the fake account, id 17841
# real Instagram Direct message ids are ~200 characters long
D2 = "aWdfZAG1faXRlbToxOklHTWVzc2FnZAUlEOjE3ODQx" + "NTIzNjE1NjYzNjk6MzQwMjgyMzY2ODQx" * 5



def _iso(delta: timedelta) -> str:
    return (now_utc() - delta).strftime("%Y-%m-%dT%H:%M:%S+0000")


class ReplyLLM:
    name, model = "fake", "fake-1"

    def __init__(self, actions: dict[str, str] | None = None) -> None:
        self.actions = actions or {}
        self.prompts: list[str] = []

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        assert '"title": "ReplyBatch"' in system
        self.prompts.append(user)
        ids = [line.split("]")[0][4:] for line in user.splitlines() if line.startswith("[id=")]
        items = []
        for i in ids:
            action = self.actions.get(i, "reply")
            items.append({"id": i, "action": action,
                          "text": "" if action == "skip" else f"Rahmat! Javob {i}",
                          "reason": "spam" if action == "skip" else (
                              "narx ma'lumoti yo'q" if action == "owner" else "")})
        return LLMResult(text=json.dumps({"items": items}), provider="fake", model="f")


class FakeIG:
    """Fake comments + DMs. Records everything the agent sends."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.dm_error: Exception | None = None
        self.media = [{"id": "M1", "caption": "Ertalabki odatlar", "comments_count": 4,
                       "timestamp": _iso(timedelta(days=1))},
                      {"id": "M_OLD", "caption": "Eski", "comments_count": 3,
                       "timestamp": _iso(timedelta(days=40))},
                      {"id": "M_NONE", "caption": "x", "comments_count": 0,
                       "timestamp": _iso(timedelta(hours=3))}]
        self.comments = {"M1": [
            {"id": "C1", "text": "Juda foydali, rahmat!", "username": "ali",
             "timestamp": _iso(timedelta(hours=2)), "from": {"id": "u1", "username": "ali"}},
            {"id": "C2", "text": "Narxi qancha?", "username": "vali",
             "timestamp": _iso(timedelta(hours=1)), "from": {"id": "u2", "username": "vali"}},
            {"id": "C3", "text": "Kanalimga obuna bo'ling!!! bit.ly/x", "username": "bot1",
             "timestamp": _iso(timedelta(hours=1))},
            {"id": "C_OWN", "text": "Savollar bo'lsa yozing", "username": ME,
             "timestamp": _iso(timedelta(hours=1))},
            {"id": "C_DONE", "text": "Zo'r", "username": "sardor",
             "timestamp": _iso(timedelta(hours=5)),
             "replies": {"data": [{"id": "R1", "username": ME}]}},
            {"id": "C_OLD", "text": "Eski izoh", "username": "aziz",
             "timestamp": _iso(timedelta(days=5))},
        ]}
        self.convs = [
            {"id": "T1", "messages": {"data": [
                {"id": D2, "created_time": _iso(timedelta(minutes=5)), "message": "Manzil qayerda?",
                 "from": {"id": "igsid-9", "username": "nodira"}},
                {"id": "D1", "created_time": _iso(timedelta(minutes=6)), "message": "Salom",
                 "from": {"id": "igsid-9", "username": "nodira"}}]}},
            {"id": "T2", "messages": {"data": [  # we already answered last
                {"id": "D4", "created_time": _iso(timedelta(minutes=3)), "message": "Marhamat",
                 "from": {"id": "17841", "username": ME}},
                {"id": "D3", "created_time": _iso(timedelta(minutes=4)), "message": "Rahmat",
                 "from": {"id": "igsid-8", "username": "kamol"}}]}},
            {"id": "T3", "messages": {"data": [  # outside the 24 h window
                {"id": "D5", "created_time": _iso(timedelta(hours=30)), "message": "Salom",
                 "from": {"id": "igsid-7", "username": "eski"}}]}},
        ]

    def install(self, monkeypatch) -> None:  # type: ignore[no-untyped-def]
        fake = self

        async def recent_media(self, ig, limit=12):  # type: ignore[no-untyped-def]
            return fake.media

        async def media_comments(self, media_id, limit=50):  # type: ignore[no-untyped-def]
            assert media_id != "M_OLD" and media_id != "M_NONE"
            return fake.comments.get(media_id, [])

        async def reply_to_comment(self, comment_id, message):  # type: ignore[no-untyped-def]
            fake.sent.append(("comment", comment_id, message))
            return "R-" + comment_id

        async def messaging_page(self, ig):  # type: ignore[no-untyped-def]
            assert ig == "17841"
            return ("PAGE1", "page-token")

        async def conversations(self, owner, limit=20):  # type: ignore[no-untyped-def]
            assert owner == "PAGE1" and self._token == "page-token"
            if fake.dm_error is not None:
                raise fake.dm_error
            return fake.convs

        async def send_message(self, owner, recipient, text):  # type: ignore[no-untyped-def]
            fake.sent.append(("dm", recipient, text))
            return "mid-" + recipient

        for name, fn in [("recent_media", recent_media), ("media_comments", media_comments),
                         ("reply_to_comment", reply_to_comment),
                         ("messaging_page", messaging_page), ("conversations", conversations),
                         ("send_message", send_message)]:
            monkeypatch.setattr(MetaGraph, name, fn)


async def _run(db_url: str, llm, redis=None):  # type: ignore[no-untyped-def]
    from app.core.config import get_settings
    from app.services.replies import run_replies

    engine, maker = _maker(db_url)
    try:
        return await run_replies(get_settings(), maker=maker,
                                 redis=redis or fakeredis.FakeAsyncRedis(), llm=llm)
    finally:
        await engine.dispose()


async def test_replies_to_new_comments_and_dms_once(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                   monkeypatch) -> None:
    client, google = app_client
    h, *_ = await _setup(client, google, monkeypatch)
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "replies_knowledge": "Manzil: Toshkent, Chilonzor 5. Ish vaqti 9:00-18:00."}})
    assert r.status_code == 200, r.text
    ig = FakeIG()
    ig.install(monkeypatch)
    llm = ReplyLLM({"C3": "skip", "C2": "owner"})

    res = await _run(migrated_db, llm)
    assert (res.replied, res.needs_owner, res.skipped, res.failed) == (2, 1, 1, 0), res
    dms = [x for x in ig.sent if x[0] == "dm"]
    assert sorted(x for x in ig.sent if x[0] == "comment") == [
        ("comment", "C1", "Rahmat! Javob C1"), ("comment", "C2", "Rahmat! Javob C2")]
    # the ~200-character Direct id reaches the AI as a short alias and is mapped back
    assert len(dms) == 1 and dms[0][1] == "igsid-9" and dms[0][2].startswith("Rahmat! Javob m")
    assert D2 not in llm.prompts[0]
    # both unanswered DMs reach the AI together; the business facts are in the prompt
    prompt = llm.prompts[0]
    assert "Salom\n" in prompt and "Manzil qayerda?" in prompt and "Chilonzor 5" in prompt
    assert "C_OWN" not in prompt and "C_DONE" not in prompt and "C_OLD" not in prompt
    assert "D5" not in prompt and "D4" not in prompt

    rows = {r.external_id: r for r in await _rows(migrated_db, select(EngagementReply))}
    assert {k: v.status for k, v in rows.items()} == {
        "C1": "replied", "C2": "needs_owner", "C3": "skipped", D2: "replied"}
    assert rows["C1"].reply_external_id == "R-C1" and rows["C1"].replied_at is not None
    assert rows["C2"].reason == "narx ma'lumoti yo'q"

    # second cycle: nothing is answered twice
    again = await _run(migrated_db, ReplyLLM())
    assert (again.replied, again.needs_owner, again.skipped) == (0, 0, 0)
    assert len(ig.sent) == 3

    logs = await _rows(migrated_db, select(ActivityLog).where(ActivityLog.action == "replies_sent"))
    assert len(logs) == 1 and "kutmoqda" in logs[0].message

    s = (await client.get("/api/v1/replies/summary", headers=h)).json()
    assert s["comments_on"] and s["dms_on"] and s["knowledge_set"]
    assert s["today"] == {"comments": 2, "dms": 1, "needs_owner": 1, "failed": 0}
    listed = (await client.get("/api/v1/replies?status=needs_owner", headers=h)).json()
    assert [x["author"] for x in listed] == ["vali"]


async def test_hourly_limit_and_switches(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, *_ = await _setup(client, google, monkeypatch)
    ig = FakeIG()
    ig.install(monkeypatch)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "replies_per_hour": "1", "replies_comments": "off"}})
    res = await _run(migrated_db, ReplyLLM())
    assert res.replied == 1 and [s[0] for s in ig.sent] == ["dm"]
    res = await _run(migrated_db, ReplyLLM())
    assert res.reason == "hourly_limit" and len(ig.sent) == 1

    await client.put("/api/v1/settings/keys", headers=h, json={"values": {"replies_dms": "off"}})
    assert (await _run(migrated_db, ReplyLLM())).reason == "disabled"
    bad = await client.put("/api/v1/settings/keys", headers=h,
                           json={"values": {"replies_per_hour": "500"}})
    assert bad.status_code == 400


async def test_missing_dm_permission_pauses_dms_but_comments_continue(  # type: ignore[no-untyped-def]
        app_client, migrated_db, monkeypatch) -> None:
    client, google = app_client
    h, *_ = await _setup(client, google, monkeypatch)
    ig = FakeIG()
    ig.dm_error = MetaPermissionError("Ruxsat yetarli emas: (#200) messaging")
    ig.install(monkeypatch)
    redis = fakeredis.FakeAsyncRedis()
    res = await _run(migrated_db, ReplyLLM(), redis)
    assert res.replied == 3 and {s[0] for s in ig.sent} == {"comment"}
    assert await redis.get("replies:perm:dm")
    await _run(migrated_db, ReplyLLM(), redis)  # warned once per day only
    warns = await _rows(migrated_db, select(ActivityLog).where(
        ActivityLog.action == "replies_permission_missing"))
    assert len(warns) == 1 and "instagram_manage_messages" in warns[0].message

    engine, maker = _maker(migrated_db)
    try:
        from app.core.config import get_settings
        from app.services.replies import summary
        from app.services.runtime_settings import effective_settings

        async with maker() as db:
            s = await summary(db, await effective_settings(db, get_settings()), redis)
        assert "dm" in s["problems"]
    finally:
        await engine.dispose()


async def test_send_failure_is_recorded_and_not_retried(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                       monkeypatch) -> None:
    from app.integrations.meta.graph import MetaError

    client, google = app_client
    h, *_ = await _setup(client, google, monkeypatch)
    ig = FakeIG()
    ig.install(monkeypatch)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {"replies_dms": "off"}})

    async def broken(self, comment_id, message):  # type: ignore[no-untyped-def]
        raise MetaError("Comment was deleted")

    monkeypatch.setattr(MetaGraph, "reply_to_comment", broken)
    res = await _run(migrated_db, ReplyLLM())
    assert res.failed == 3 and res.replied == 0
    rows = await _rows(migrated_db, select(EngagementReply))
    assert {r.status for r in rows} == {"failed"} and rows[0].reason == "Comment was deleted"
    assert (await _run(migrated_db, ReplyLLM())).failed == 0  # never sent twice
