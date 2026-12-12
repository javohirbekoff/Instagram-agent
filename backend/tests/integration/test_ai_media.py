"""AI photos for autopilot posts (with fallback + daily budget) and per-post statistics."""

from __future__ import annotations

import io
from datetime import timedelta
import json

import pytest
from PIL import Image
from sqlalchemy import select

from app.integrations import media_ai
from app.integrations.llm.base import LLMResult
from app.integrations.meta.graph import MetaGraph
from app.models import ContentItem, MediaAsset, PublishedPost
from tests.integration.test_autopilot import RoutedLLM, _cycle, _make_due, _ready, _rows, _tick

pytestmark = pytest.mark.db


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1024, 1536), "#4477aa").save(out, "PNG")
    return out.getvalue()


def _fake_images(monkeypatch, *, fail: str | None = None) -> list[str]:  # type: ignore[no-untyped-def]
    prompts: list[str] = []

    async def gen(settings, prompt, *, aspect, transport=None):  # type: ignore[no-untyped-def]
        prompts.append(prompt)
        if fail:
            raise media_ai.MediaGenError(fail)
        return media_ai.Generated(_png(), "image/png", "gemini", "gemini-test-image")

    monkeypatch.setattr(media_ai, "generate_image", gen)
    return prompts


async def _only_feed(client, h) -> None:  # type: ignore[no-untyped-def]
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "gemini_api_key": "g-key", "ai_image_provider": "auto", "autopilot_reels_per_day": "0",
        "autopilot_stories_per_day": "0"}})
    assert r.status_code == 200, r.text


async def test_feed_post_gets_an_ai_photo(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    await _only_feed(client, h)
    prompts = _fake_images(monkeypatch)
    assert (await _cycle(migrated_db, RoutedLLM())).created == 1
    asset = (await _rows(migrated_db, select(MediaAsset)))[0]
    assert (asset.source, asset.width, asset.height, asset.mime_type) == (
        "generated_image", 1080, 1350, "image/jpeg")
    assert asset.provider == "gemini:gemini-test-image" and asset.meta["ai_generated"] is True
    assert "no text" in prompts[0].lower() and "Shaxsiy rivojlanish" in prompts[0]
    item = (await _rows(migrated_db, select(ContentItem)))[0]
    assert item.qc_report["media_source"] == "generated_image"
    st = (await client.get("/api/v1/autopilot/status")).json()["ai_media"]
    assert st["on"] and st["image_provider"] == "gemini" and st["images"]["done"] == 1


async def test_ai_failure_falls_back_to_design_and_budget_is_respected(  # type: ignore[no-untyped-def]
        app_client, migrated_db, monkeypatch) -> None:
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    await _only_feed(client, h)
    _fake_images(monkeypatch, fail="Gemini rasm: limit yoki balans tugagan (HTTP 429)")
    assert (await _cycle(migrated_db, RoutedLLM())).created == 1
    asset = (await _rows(migrated_db, select(MediaAsset)))[0]
    assert asset.source == "rendered" and asset.meta["ai_generated"] is False
    st = (await client.get("/api/v1/autopilot/status")).json()["ai_media"]
    assert "429" in st["last_error"]

    # budget 0: the AI is not even asked
    await _make_due(migrated_db)
    await _tick(migrated_db)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "ai_images_per_day": "0", "autopilot_posts_per_day": "2",
        "autopilot_min_gap_minutes": "60"}})
    prompts = _fake_images(monkeypatch)
    await _cycle(migrated_db, RoutedLLM())
    assert prompts == []


async def test_claude_draws_the_photo_without_any_api_key(  # type: ignore[no-untyped-def]
        app_client, migrated_db, monkeypatch) -> None:
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    r = await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "autopilot_reels_per_day": "0", "autopilot_stories_per_day": "0"}})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(media_ai, "claude_ready", lambda s: True)
    briefs: list[str] = []

    async def art(settings, prompt, *, size, llm=None):  # type: ignore[no-untyped-def]
        briefs.append(prompt)
        return media_ai.Generated(_png(), "image/png", "claude", "claude-sub")

    monkeypatch.setattr(media_ai, "claude_art", art)
    assert (await _cycle(migrated_db, RoutedLLM())).created == 1
    asset = (await _rows(migrated_db, select(MediaAsset)))[0]
    assert asset.source == "generated_image" and asset.provider == "claude:claude-sub"
    assert briefs and "Shaxsiy rivojlanish" in briefs[0]
    st = (await client.get("/api/v1/autopilot/status")).json()["ai_media"]
    assert st["image_provider"] == "claude" and st["images"]["done"] == 1


class AnalysisLLM(RoutedLLM):
    async def complete_json(self, *, system: str, user: str, max_tokens: int) -> LLMResult:
        if '"title": "PostAnalysis"' in system:
            self.analysis_prompt = user
            return LLMResult(text=json.dumps({
                "score": 72, "verdict": "Qamrov yaxshi, saqlashlar kam.",
                "strengths": ["Kuchli hook"], "weaknesses": ["CTA yo'q"],
                "next_steps": ["Oxirida saqlashga chaqiring"]}), provider="fake", model="f")
        return await super().complete_json(system=system, user=user, max_tokens=max_tokens)


async def test_post_statistics_and_ai_analysis(app_client, migrated_db, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "autopilot_reels_per_day": "0", "autopilot_stories_per_day": "0"}})
    llm = AnalysisLLM()
    assert (await _cycle(migrated_db, llm)).created == 1
    await _make_due(migrated_db)
    await _tick(migrated_db)
    pp = (await _rows(migrated_db, select(PublishedPost)))[0]

    asked: list[str] = []

    async def insights(self, media_id, metrics):  # type: ignore[no-untyped-def]
        asked.append(media_id)
        return {"reach": 1200.0, "saved": 30.0, "shares": 12.0, "total_interactions": 150.0}

    async def counts(self, media_id):  # type: ignore[no-untyped-def]
        return {"like_count": 95.0, "comments_count": 13.0}

    monkeypatch.setattr(MetaGraph, "media_insights", insights)
    monkeypatch.setattr(MetaGraph, "media_counts", counts)
    posts = (await client.get("/api/v1/instagram/posts")).json()
    sp_id = posts[0]["id"]
    d = (await client.get(f"/api/v1/analytics/posts/{sp_id}")).json()
    assert d["id"] == str(pp.id) and d["format"] == "image_post"
    assert d["metrics"]["reach"] == 1200 and d["metrics"]["likes"] == 95
    assert d["engagement_rate"] == 12.5 and d["labels"]["reach"] == "Qamrov"
    assert d["compare"]["reach"] == 100 and d["rank"] == {"place": 1, "of": 1}
    assert d["media"]["kind"] == "image" and d["media"]["url"]
    # refreshed from Instagram at most every 10 minutes
    await client.get(f"/api/v1/analytics/posts/{pp.id}")
    assert asked == [pp.ig_media_id]

    monkeypatch.setattr("app.api.v1.agent.get_llm", lambda settings: llm)
    a = (await client.post(f"/api/v1/analytics/posts/{sp_id}/analyze", headers=h)).json()
    assert a["score"] == 72 and a["next_steps"] == ["Oxirida saqlashga chaqiring"]
    assert "reach=1200" in llm.analysis_prompt
    again = (await client.get(f"/api/v1/analytics/posts/{sp_id}")).json()
    assert again["analysis"]["verdict"] == "Qamrov yaxshi, saqlashlar kam."
    missing = await client.get("/api/v1/analytics/posts/00000000-0000-0000-0000-000000000000")
    assert missing.status_code == 404


async def test_agent_learns_from_posts_and_steers_new_ideas(  # type: ignore[no-untyped-def]
        app_client, migrated_db, monkeypatch) -> None:
    import fakeredis
    from sqlalchemy import update

    from app.core.timeutil import now_utc
    from tests.integration.test_autopilot import _maker

    client, google = app_client
    h, *_ = await _ready(client, google, monkeypatch)
    await client.put("/api/v1/settings/keys", headers=h, json={"values": {
        "autopilot_reels_per_day": "0", "autopilot_stories_per_day": "0",
        "autopilot_posts_per_day": "2", "autopilot_min_gap_minutes": "60"}})

    async def insights(self, media_id, metrics):  # type: ignore[no-untyped-def]
        return {"reach": 900.0, "saved": 20.0, "total_interactions": 80.0}

    async def counts(self, media_id):  # type: ignore[no-untyped-def]
        return {"like_count": 50.0, "comments_count": 4.0}

    monkeypatch.setattr(MetaGraph, "media_insights", insights)
    monkeypatch.setattr(MetaGraph, "media_counts", counts)
    redis = fakeredis.FakeAsyncRedis()
    llm = AnalysisLLM()
    assert (await _cycle(migrated_db, llm, redis=redis)).created == 1
    # first cycle: no posts yet, but the profile strategy is written right away
    assert llm.strategy_prompts and "@" in llm.strategy_prompts[0]
    assert "FOLLOWERS: 1200" in llm.strategy_prompts[0]
    await _make_due(migrated_db)
    await _tick(migrated_db)
    pp = (await _rows(migrated_db, select(PublishedPost)))[0]
    engine, maker = _maker(migrated_db)
    async with maker() as db:
        await db.execute(update(PublishedPost).where(PublishedPost.id == pp.id).values(
            published_at=now_utc() - timedelta(hours=26)))
        await db.commit()
    await engine.dispose()

    await redis.delete("autopilot:learn", "autopilot:insights")
    llm.prompts.clear()
    await _cycle(migrated_db, llm, redis=redis)
    assert json.loads(await redis.get(f"analysis:post:{pp.id}"))["score"] == 72
    idea = next(p for p in llm.prompts if "Plan the NEXT piece" in p)
    assert "PROFILE STRATEGY" in idea and "Buni 5 soniyada tekshiring" in idea
    assert "LESSONS FROM RECENT POST ANALYSES" in idea and "Oxirida saqlashga" in idea
    # once per day: the strategy is not rebuilt on every cycle
    assert len(llm.strategy_prompts) == 1
    # the dashboard shows the strategy
    monkeypatch.setattr("app.integrations.llm.registry.get_llm", lambda s: llm)
    r = await client.post("/api/v1/autopilot/strategy", headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["pillars"] == ["Ertalabki odatlar"]
    st = (await client.get("/api/v1/autopilot/status")).json()
    assert st["strategy"]["hooks"] == ["Buni 5 soniyada tekshiring"]
