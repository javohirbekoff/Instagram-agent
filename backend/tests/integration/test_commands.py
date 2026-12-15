"""Owner commands: plan parsing -> validated tasks -> autopilot prepares them -> stats report."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from zoneinfo import ZoneInfo

import fakeredis
import pytest
from sqlalchemy import select

from app.core.timeutil import now_utc
from app.integrations.llm.base import LLMResult
from app.integrations.meta.graph import MetaGraph
from app.models import ContentItem, DailyPlan, ScheduledPost
from tests.integration.test_autopilot import RoutedLLM, _cycle, _maker, _ready, _rows

pytestmark = pytest.mark.db
TZ = ZoneInfo("Asia/Tashkent")


class CommandLLM(RoutedLLM):
    def __init__(self, parse: dict, **kw) -> None:  # type: ignore[no-untyped-def]
        super().__init__(**kw)
        self.parse = parse

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        if '"title": "CommandParse"' in system:
            self.parse_user = user
            return LLMResult(text=json.dumps(self.parse, ensure_ascii=False), provider="fake",
                             model="f")
        if '"title": "ReportText"' in system:
            self.report_prompt = user
            return LLMResult(text=json.dumps({"analysis": "Reels yaxshi ishlayapti, davom eting.",
                                              "recommendations": ["Kuniga 1 ta Reels"]}),
                             provider="fake", model="f")
        return await super().complete_json(system=system, user=user, max_tokens=max_tokens)


def _local(delta: timedelta) -> tuple[str, str]:
    t = (now_utc() + delta).astimezone(TZ)
    return t.strftime("%Y-%m-%d"), t.strftime("%H:%M")


async def _run(db_url: str, llm, text: str = "buyruq"):  # type: ignore[no-untyped-def]
    from app.core.config import get_settings
    from app.services.commands import run_command
    from app.services.runtime_settings import effective_settings

    engine, maker = _maker(db_url)
    try:
        async with maker() as db:
            settings = await effective_settings(db, get_settings())
            return await run_command(db, settings, llm, text, None,
                                     redis=fakeredis.FakeAsyncRedis())
    finally:
        await engine.dispose()


async def test_today_reel_and_story_are_planned_and_prepared(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                            monkeypatch) -> None:
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    d, t = _local(timedelta(minutes=50))
    llm = CommandLLM({"summary": "Bugun Reels va Story joylanadi.", "tasks": [
        {"format": "story", "date": d, "time": t, "topic": "Ertalabki odatlar haqida savol"},
        {"format": "image_post", "date": d, "time": t, "topic": "Uyqu va samaradorlik"},
    ]})
    res = await _run(migrated_db, llm, "bugun Story va post qo'y")
    assert [x["format"] for x in res["tasks"]] == ["story", "image_post"]
    plans = await _rows(migrated_db, select(DailyPlan))
    assert plans[0].raw_prompt == "bugun Story va post qo'y"
    items = await _rows(migrated_db, select(ContentItem))
    assert {(i.subtype, i.status) for i in items} == {("plan", "pending")}

    # the owner's plan runs even with the autopilot switched off
    await client.put("/api/v1/settings/keys", headers=h,
                     json={"values": {"autopilot_enabled": "off"}})
    assert (await _cycle(migrated_db, llm, force=False)).created == 1
    assert (await _cycle(migrated_db, llm, force=False)).created == 1
    sps = await _rows(migrated_db, select(ScheduledPost))
    assert len(sps) == 2 and {s.status for s in sps} == {"scheduled"}
    items = await _rows(migrated_db, select(ContentItem))
    assert {i.status for i in items} == {"scheduled"}
    assert all(i.topic in ("Ertalabki odatlar haqida savol", "Uyqu va samaradorlik")
               for i in items)  # the owner's topics are kept
    # nothing else is created by the autopilot on a planned day
    assert (await _cycle(migrated_db, llm, force=False)).created == 0


async def test_limits_past_times_and_far_future(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await _ready(client, google, monkeypatch)
    d, t = _local(timedelta(hours=2))
    pd, pt = _local(timedelta(hours=-1))
    fd, ft = _local(timedelta(days=120))
    yd, yt = _local(timedelta(days=-2))
    tasks = [{"format": "reel", "date": d, "time": t, "topic": f"Reels {i}"} for i in range(4)]
    tasks += [{"format": "story", "date": fd, "time": ft, "topic": "uzoq"},
              {"format": "story", "date": yd, "time": yt, "topic": "kecha"}]
    if pd == d:  # an hour ago, still today: moved to now + 15 min
        tasks.append({"format": "image_post", "date": pd, "time": pt, "topic": "kechikkan"})
    res = await _run(migrated_db, CommandLLM({"summary": "Reja", "tasks": tasks}))
    formats = [x["format"] for x in res["tasks"]]
    assert formats.count("reel") == 2  # hard daily limit
    assert "story" not in formats
    notes = " | ".join(res["notes"])
    assert "chegarasi" in notes and "90 kundan" in notes and "O'tgan sana" in notes
    if pd == d:
        assert "o'tib ketgan" in notes and "image_post" in formats


async def test_cancel_plan_item_and_list(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    d, t = _local(timedelta(days=1))
    await _run(migrated_db, CommandLLM({"summary": "Reja", "tasks": [
        {"format": "image_post", "date": d, "time": t, "topic": "Ertangi post"}]}))
    plan = (await client.get("/api/v1/agent/plan")).json()
    assert plan[0]["topic"] == "Ertangi post"
    r = await client.post(f"/api/v1/agent/plan/{plan[0]['id']}/cancel", headers=h)
    assert r.status_code == 204
    assert (await client.get("/api/v1/agent/plan")).json() == []


async def test_settings_and_autopilot_switch_by_command(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                       monkeypatch) -> None:
    client, google = app_client
    await _ready(client, google, monkeypatch)
    res = await _run(migrated_db, CommandLLM({
        "summary": "Avtopilot to'xtatildi", "autopilot": "off",
        "settings": [{"key": "autopilot_audience", "value": "Talabalar"}]}))
    assert set(res["settings"]) == {"autopilot_enabled", "autopilot_audience"}
    st = (await client.get("/api/v1/autopilot/status")).json()
    assert st["enabled"] is False


async def test_report_uses_real_numbers(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await _ready(client, google, monkeypatch)

    async def info(self, ig):  # type: ignore[no-untyped-def]
        return {"username": "xasan_test", "followers_count": 1234, "media_count": 10}

    async def acc_insights(self, ig, *, since, until):  # type: ignore[no-untyped-def]
        return {"reach": 5000.0, "profile_views": 300.0}

    async def series(self, ig, *, since, until):  # type: ignore[no-untyped-def]
        return [("2026-12-10T08:00:00+0000", 700.0)]

    monkeypatch.setattr(MetaGraph, "account_info", info)
    monkeypatch.setattr(MetaGraph, "account_insights", acc_insights)
    async def recent(self, ig, limit=12):  # type: ignore[no-untyped-def]
        return [{"id": "m1", "caption": "Salom", "media_type": "IMAGE",
                 "media_product_type": "FEED", "timestamp": "2099-01-01T08:00:00+0000",
                 "permalink": "https://www.instagram.com/p/A/", "like_count": 100,
                 "comments_count": 23}]

    monkeypatch.setattr(MetaGraph, "reach_series", series)
    monkeypatch.setattr(MetaGraph, "recent_media", recent)
    llm = CommandLLM({"summary": "Statistika", "report_days": 7})
    res = await _run(migrated_db, llm, "statistikani ber")
    assert res["report"]["stats"]["account"]["followers_count"] == 1234
    assert res["report"]["stats"]["insights"]["reach"] == 5000.0
    assert "5000" in llm.report_prompt and res["report"]["analysis"]

    ov = (await client.get("/api/v1/analytics/overview?days=7")).json()
    assert ov["account"]["followers_count"] == 1234 and ov["reach_series"][0][1] == 700.0
    assert ov["media"][0]["likes"] == 100 and ov["media"][0]["engagement_rate"] == 9.97
    assert ov["series_metric"] == "reach" and not ov["errors"]


async def test_background_job_reports_failure_cleanly(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                      monkeypatch) -> None:
    from app.core.config import get_settings
    from app.services import commands

    client, google = app_client
    await _ready(client, google, monkeypatch)
    redis = fakeredis.FakeAsyncRedis()
    engine, maker = _maker(migrated_db)
    bad = CommandLLM({"summary": "x", "tasks": [{"format": "gif", "date": "x", "time": "y",
                                                  "topic": "t"}]})
    jid = await commands.start_job(redis, "buyruq", None, maker=maker, base=get_settings(),  # type: ignore[arg-type]
                                   llm=bad)
    for _ in range(100):
        job = await commands.get_job(redis, jid)
        if job and job["status"] != "running":
            break
        await asyncio.sleep(0.05)
    await engine.dispose()
    assert job["status"] == "failed" and job["error"]
    assert (await commands.history(redis))[0]["id"] == jid


async def test_failed_plan_task_counts_attempt_and_pauses(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                         monkeypatch) -> None:
    """Regression: after a failed AI call the task's attempt is recorded (no crash) and the
    autopilot waits instead of retrying every minute."""
    from app.integrations.llm.base import LLMError

    client, google = app_client
    await _ready(client, google, monkeypatch)
    d, t = _local(timedelta(minutes=30))
    await _run(migrated_db, CommandLLM({"summary": "Reels", "tasks": [
        {"format": "image_post", "date": d, "time": t, "topic": "Uyqu va samaradorlik"}]}))
    bad = RoutedLLM(fail=LLMError("Claude Code xatosi: boom"))
    res = await _cycle(migrated_db, bad, force=False)
    assert res.created == 0
    item = (await _rows(migrated_db, select(ContentItem)))[0]
    assert item.status == "pending" and item.qc_report["attempts"] == 1
    assert (await _cycle(migrated_db, bad, force=False)).skipped == "paused"
    item = (await _rows(migrated_db, select(ContentItem)))[0]
    assert item.qc_report["attempts"] == 1  # no retry storm


async def test_claude_limit_pauses_everything_until_reset(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                          monkeypatch) -> None:
    from app.integrations.llm.base import LLMLimitError
    from app.services import llm_limit

    client, google = app_client
    await _ready(client, google, monkeypatch)
    d, t = _local(timedelta(minutes=30))
    await _run(migrated_db, CommandLLM({"summary": "Post", "tasks": [
        {"format": "image_post", "date": d, "time": t, "topic": "Uyqu va samaradorlik"}]}))
    redis = fakeredis.FakeAsyncRedis()
    resets = now_utc() + timedelta(hours=3)
    bad = RoutedLLM(fail=LLMLimitError("Claude limiti tugadi", resets_at=resets))
    await _cycle(migrated_db, bad, redis=redis, force=False)
    item = (await _rows(migrated_db, select(ContentItem)))[0]
    assert item.status == "pending" and "attempts" not in (item.qc_report or {})
    marker = await llm_limit.active(redis)
    assert marker and marker["message"] == "Claude limiti tugadi"
    assert 2.9 * 3600 < await redis.ttl(llm_limit.KEY) <= 3 * 3600 + 180
    # even a working model is not called until the reset
    good = RoutedLLM()
    assert (await _cycle(migrated_db, good, redis=redis, force=True)).skipped == "llm_limit"
    assert good.prompts == []


async def test_command_sees_real_state_and_reports_facts(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                         monkeypatch) -> None:
    client, google = app_client
    await _ready(client, google, monkeypatch)
    d, t = _local(timedelta(hours=2))
    llm = CommandLLM({"summary": "Tushundim: bitta Story.", "tasks": [
        {"format": "story", "date": d, "time": t, "topic": "Kun savoli"}]})
    res = await _run(migrated_db, llm, "2 soatdan keyin Story qo'y")
    assert res["done"][0].startswith("Rejaga qo'shildi: 1 ta Story")
    llm2 = CommandLLM({"summary": "Tushundim: reja so'raldi."})
    res = await _run(migrated_db, llm2, "nima rejalashtirilgan?")
    assert res["done"] == ["Hech narsa o'zgarmadi: yangi vazifa yoki sozlama qo'shilmadi"]
    assert "REAL STATE" in llm2.parse_user and "story: Kun savoli" in llm2.parse_user
