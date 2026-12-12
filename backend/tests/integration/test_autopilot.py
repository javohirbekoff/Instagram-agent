"""Autopilot end to end: plan -> AI (fake) -> render -> queue -> scheduler publishes -> insights.

Meta, storage and the LLM are faked; PostgreSQL is real. Times are forced (``force=True``) or
moved explicitly, so the tests do not depend on the wall clock.
"""

from __future__ import annotations

import json
import shutil
from datetime import timedelta

import fakeredis
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.timeutil import now_utc
from app.hooks_library.catalog import HOOKS
from app.integrations.llm.base import LLMInvalidOutput, LLMResult
from app.integrations.meta.graph import MetaGraph
from app.models import (
    ActivityLog,
    ContentItem,
    InstagramInsight,
    MediaAsset,
    PublishedPost,
    ScheduledPost,
)
from tests.integration.test_scheduler import FakeStorage, _make_due, _setup, _tick

pytestmark = pytest.mark.db


class RoutedLLM:
    """Answers by the JSON schema title found in the system prompt."""

    name, model = "fake", "fake-1"

    def __init__(self, *, review_score: int = 88, publishable: bool = True,
                 fail: Exception | None = None) -> None:
        self.n = 0
        self.review_score, self.publishable, self.fail = review_score, publishable, fail
        self.prompts: list[str] = []

    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        if self.fail is not None:
            raise self.fail
        self.prompts.append(user)
        if '"title": "IdeaOut"' in system:
            self.n += 1
            topics = ["Ertalabki odatlar", "Vaqtni rejalashtirish", "Diqqatni jamlash",
                      "Kitob o'qish sirlari", "Uyquni yaxshilash", "Suv ichish foydasi"]
            out = {"topic": topics[(self.n - 1) % len(topics)] + f" {self.n}",
                   "angle": "Oddiy va amaliy maslahatlar", "goal": "saves",
                   "label": "Maslahat"}
        elif '"title": "HookScoringOutput"' in system:
            out = {"evaluations": [{
                "hook_key": h.key, "hook_text": f"{h.name} hook",
                "rationale": "r",
                "criteria": {k: (90 if i == 0 else 50) for k in (
                    "audience_relevance", "topic_relevance", "clarity", "curiosity",
                    "authenticity", "promise_accuracy")}} for i, h in enumerate(HOOKS)]}
        elif '"title": "PostDraft"' in system:
            out = {"hook_text": "Ertalab birinchi soat hammasini hal qiladi",
                   "caption": "Ertalab birinchi soat hammasini hal qiladi.\n\nTelefonni "
                              "keyinroq oling.\n\nSaqlab qo'ying!",
                   "hashtags": ["#odatlar", "#samaradorlik"], "cta": "Saqlab qo'ying!",
                   "alt_text": "Matnli rasm",
                   "key_points": ["Telefonni 30 daqiqa ochmang", "Suv iching",
                                  "Kun rejasini yozing"]}
        elif '"title": "ReviewOut"' in system:
            out = {"score": self.review_score, "publishable": self.publishable,
                   "problems": [] if self.publishable else ["Imlo xatolari bor"]}
        elif '"title": "ProfileStrategy"' in system:
            self.strategy_prompts = getattr(self, "strategy_prompts", []) + [user]
            out = {"summary": "Profil endi boshlanmoqda.", "working": [], "change": [],
                   "pillars": ["Ertalabki odatlar"], "hooks": ["Buni 5 soniyada tekshiring"],
                   "ideas": ["reel: 3 ta ertalabki odat"], "best_time": "09:00"}
        else:  # pragma: no cover - unexpected schema
            raise AssertionError(system[-300:])
        return LLMResult(text=json.dumps(out, ensure_ascii=False), provider="fake",
                         model="fake-1")


def _maker(db_url: str):  # type: ignore[no-untyped-def]
    engine = create_async_engine(db_url, poolclass=NullPool)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


async def _cycle(db_url: str, llm, redis=None, force: bool = True):  # type: ignore[no-untyped-def]
    from app.core.config import get_settings
    from app.services.autopilot import run_cycle

    engine, maker = _maker(db_url)
    try:
        return await run_cycle(get_settings(), maker=maker,
                               redis=redis or fakeredis.FakeAsyncRedis(), llm=llm, force=force,
                               storage=FakeStorage(None))
    finally:
        await engine.dispose()


async def _rows(db_url: str, stmt):  # type: ignore[no-untyped-def]
    engine, maker = _maker(db_url)
    try:
        async with maker() as db:
            return list((await db.execute(stmt)).scalars().all())
    finally:
        await engine.dispose()


def _fake_media(monkeypatch) -> dict[str, list[str]]:  # type: ignore[no-untyped-def]
    made: dict[str, list[str]] = {"reel": [], "story": []}

    async def reel(self, ig, *, video_url, caption, share_to_feed=True, thumb_offset_ms=None):  # type: ignore[no-untyped-def]
        made["reel"].append(video_url)
        return "R1"

    async def story(self, ig, *, image_url):  # type: ignore[no-untyped-def]
        made["story"].append(image_url)
        return "S1"

    async def bio(self, ig):  # type: ignore[no-untyped-def]
        return ""

    async def publish(self, ig, cid):  # type: ignore[no-untyped-def]
        made.setdefault("published", []).append(cid)
        return "M1" if len(made["published"]) == 1 else f"M{len(made['published'])}"

    monkeypatch.setattr(MetaGraph, "publish_container", publish)
    monkeypatch.setattr(MetaGraph, "create_reel_container", reel)
    monkeypatch.setattr(MetaGraph, "create_story_container", story)
    async def info(self, ig):  # type: ignore[no-untyped-def]
        return {"followers_count": 1200, "media_count": 40}

    async def empty(self, ig, *, since, until):  # type: ignore[no-untyped-def]
        return []

    async def no_insights(self, ig, *, since, until):  # type: ignore[no-untyped-def]
        return {}

    monkeypatch.setattr(MetaGraph, "biography", bio)
    monkeypatch.setattr(MetaGraph, "account_info", info)
    monkeypatch.setattr(MetaGraph, "account_insights", no_insights)
    monkeypatch.setattr(MetaGraph, "reach_series", empty)
    return made


async def _ready(client, google, monkeypatch, niche: str | None = "Shaxsiy rivojlanish"):  # type: ignore[no-untyped-def]
    h, acc, published = await _setup(client, google, monkeypatch)
    made = _fake_media(monkeypatch)
    if niche:
        r = await client.put("/api/v1/settings/keys", headers=h,
                             json={"values": {"autopilot_niche": niche}})
        assert r.status_code == 200, r.text
    return h, acc, published, made


async def test_autopilot_creates_publishes_and_rotates_formats(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                              monkeypatch) -> None:
    client, google = app_client
    h, _acc, published, made = await _ready(client, google, monkeypatch)
    llm = RoutedLLM()

    # 1) feed post first
    res = await _cycle(migrated_db, llm)
    assert res.created == 1, res
    items = await _rows(migrated_db, select(ContentItem))
    assert [(i.format, i.subtype, i.status) for i in items] == [("image_post", "autopilot",
                                                                 "scheduled")]
    assert items[0].qc_score is not None and items[0].qc_score >= 70
    asset = (await _rows(migrated_db, select(MediaAsset)))[0]
    assert (asset.kind, asset.width, asset.height, asset.source) == ("image", 1080, 1350,
                                                                     "rendered")
    # one pending item at a time: a second cycle does nothing until it is published
    assert (await _cycle(migrated_db, llm)).created == 0

    await _make_due(migrated_db)
    await _tick(migrated_db)
    assert made["published"] == ["C1"]
    pp = (await _rows(migrated_db, select(PublishedPost)))[0]
    assert pp.media_product_type == "FEED"

    # 2) Reels next (needs ffmpeg), 3) then a Story
    if shutil.which("ffmpeg"):
        assert (await _cycle(migrated_db, llm)).created == 1
        reel_asset = (await _rows(migrated_db, select(MediaAsset).where(
            MediaAsset.kind == "video")))[0]
        assert reel_asset.mime_type == "video/mp4" and reel_asset.height == 1920
        await _make_due(migrated_db)
        await _tick(migrated_db)
        assert len(made["reel"]) == 1
    else:
        monkeypatch.setattr("app.services.media_render.ffmpeg_path", lambda: None)
    assert (await _cycle(migrated_db, llm)).created == 1
    await _make_due(migrated_db)
    await _tick(migrated_db)
    assert len(made["story"]) == 1
    products = sorted(p.media_product_type for p in await _rows(migrated_db,
                                                                 select(PublishedPost)))
    assert "STORY" in products and "FEED" in products

    status = (await client.get("/api/v1/autopilot/status")).json()
    assert status["enabled"] and status["today"]["story"]["done"] == 1
    posts = (await client.get("/api/v1/instagram/posts")).json()
    assert any(p["format"] == "story" and p["autopilot"] for p in posts)


async def test_daily_limit_never_exceeded(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "autopilot_posts_per_day": "1", "autopilot_reels_per_day": "0",
        "autopilot_stories_per_day": "0"}})
    llm = RoutedLLM()
    assert (await _cycle(migrated_db, llm)).created == 1
    await _make_due(migrated_db)
    await _tick(migrated_db)
    res = await _cycle(migrated_db, llm)
    assert res.created == 0 and res.skipped == "plan_complete"


async def test_quality_gate_rejects_and_backs_off(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await _ready(client, google, monkeypatch)
    redis = fakeredis.FakeAsyncRedis()
    res = await _cycle(migrated_db, RoutedLLM(publishable=False), redis=redis)
    assert res.created == 0
    assert await _rows(migrated_db, select(ScheduledPost)) == []
    logs = await _rows(migrated_db, select(ActivityLog).where(
        ActivityLog.action == "autopilot_failed"))
    assert logs and "muharrir rad etdi" in logs[0].message
    # paused: the next automatic cycle waits (backoff) instead of hammering the AI
    res2 = await _cycle(migrated_db, RoutedLLM(), redis=redis, force=False)
    assert res2.skipped == "paused" and res2.created == 0
    st = (await client.get("/api/v1/autopilot/status")).json()
    assert st["mode"] == "paused" and st["failures"] == 1


async def test_low_score_is_not_published(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await _ready(client, google, monkeypatch)
    res = await _cycle(migrated_db, RoutedLLM(review_score=20))
    assert res.created == 0
    assert await _rows(migrated_db, select(ScheduledPost)) == []


async def test_ai_errors_are_recorded_not_crashing(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await _ready(client, google, monkeypatch)
    res = await _cycle(migrated_db, RoutedLLM(fail=LLMInvalidOutput("bad json")))
    assert res.created == 0
    st = (await client.get("/api/v1/autopilot/status")).json()
    assert st["last_error"] and st["paused_until"]


async def test_off_switch_and_missing_niche(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch, niche=None)
    res = await _cycle(migrated_db, RoutedLLM())
    assert res.skipped == "no_niche" and res.created == 0  # empty bio + no niche: waits
    await client.put("/api/v1/settings/keys", headers=h,
                     json={"values": {"autopilot_enabled": "off"}})
    res = await _cycle(migrated_db, RoutedLLM())
    assert res.skipped == "disabled"
    assert (await client.get("/api/v1/autopilot/status")).json()["mode"] == "off"


async def test_publish_failures_stop_autopilot_until_resume(app_client, migrated_db,  # type: ignore[no-untyped-def]
                                                           monkeypatch) -> None:
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    # room for a 4th item today, with or without FFmpeg (Reels) on the test machine
    await client.put("/api/v1/settings/keys", headers=h,
                     json={"values": {"autopilot_stories_per_day": "5"}})
    llm = RoutedLLM()
    for _ in range(3):
        assert (await _cycle(migrated_db, llm)).created == 1
        engine, _m = _maker(migrated_db)
        async with engine.begin() as conn:
            await conn.execute(update(ScheduledPost).where(ScheduledPost.status == "scheduled")
                               .values(status="failed"))
        await engine.dispose()
    res = await _cycle(migrated_db, llm)
    assert res.skipped == "publish_failures"
    assert (await client.get("/api/v1/autopilot/status")).json()["mode"] == "stopped"
    assert (await client.post("/api/v1/autopilot/resume", headers=h)).status_code == 204
    st = (await client.get("/api/v1/autopilot/status")).json()
    assert st["mode"] == "waiting"  # no AI key in tests; no longer "stopped"
    assert st["publish_failures_24h"] == 0
    res = await _cycle(migrated_db, llm)
    logs = [r.message for r in await _rows(migrated_db, select(ActivityLog).where(
        ActivityLog.action == "autopilot_failed"))]
    assert res.created == 1, logs


async def test_insights_collected_and_summarised(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    await _ready(client, google, monkeypatch)
    calls: list[str] = []

    async def insights(self, media_id, metrics):  # type: ignore[no-untyped-def]
        calls.append(media_id)
        return {"reach": 200.0, "total_interactions": 30.0, "saved": 9.0}

    async def counts(self, media_id):  # type: ignore[no-untyped-def]
        return {"like_count": 20.0, "comments_count": 1.0}

    monkeypatch.setattr(MetaGraph, "media_insights", insights)
    monkeypatch.setattr(MetaGraph, "media_counts", counts)
    assert (await _cycle(migrated_db, RoutedLLM())).created == 1
    await _make_due(migrated_db)
    await _tick(migrated_db)
    engine, _m = _maker(migrated_db)
    async with engine.begin() as conn:
        await conn.execute(update(PublishedPost).values(published_at=now_utc() - timedelta(hours=2)))
    await engine.dispose()

    from app.core.config import get_settings
    from app.services.analytics import collect_insights, performance, performance_prompt
    from app.services.runtime_settings import effective_settings

    engine, maker = _maker(migrated_db)
    async with maker() as db:
        settings = await effective_settings(db, get_settings())
        assert await collect_insights(db, settings) == 1
        assert await collect_insights(db, settings) == 0  # not due again so soon
        perf = await performance(db)
    await engine.dispose()
    assert calls == ["M1"]
    rows = await _rows(migrated_db, select(InstagramInsight))
    assert {r.metric for r in rows} == {"reach", "total_interactions", "saved", "likes",
                                        "comments"}
    post = perf["posts"][0]
    assert post["reach"] == 200.0 and post["engagement_rate"] == 15.0
    assert "avg reach 200" in performance_prompt(perf)
