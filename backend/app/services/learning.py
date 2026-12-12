"""The agent learns from its own results.

1. Every published post, Reel and Story gets an AI analysis automatically once its numbers
   have settled (feed/Reels after 24 h, Stories at 18 h, before they disappear).
2. Once a day the whole profile is analysed: what works, what to change, content pillars,
   fresh hooks and next ideas. The strategy and the lessons from recent analyses are fed into
   every new idea, so the agent keeps steering the profile by real numbers.

Everything is stored in Redis (analyses 30 days, strategy 8 days) and nothing here may stop
publishing: callers catch and log errors.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.timeutil import now_utc
from app.models import InstagramAccount, PublishedPost
from app.services import analytics

log = logging.getLogger("app.learning")

ANALYZE_PER_RUN = 2
STRATEGY_EVERY = timedelta(hours=24)
STRATEGY_KEEP = 8 * 86400


def _ready_for_analysis(product: str, age: timedelta) -> bool:
    if product == "STORY":
        return timedelta(hours=18) <= age < timedelta(hours=23, minutes=30)
    return timedelta(hours=24) <= age <= timedelta(days=7)


async def auto_analyze(db: AsyncSession, settings: Settings, llm: Any, redis: Any, *,
                       now: datetime | None = None) -> int:
    """Analyse settled posts that have no analysis yet. Returns how many were analysed."""
    now = now or now_utc()
    posts = (await db.execute(select(PublishedPost).where(
        PublishedPost.published_at >= now - timedelta(days=7))
        .order_by(PublishedPost.published_at.desc()))).scalars().all()
    done = 0
    for post in posts:
        if done >= ANALYZE_PER_RUN:
            break
        if not _ready_for_analysis(post.media_product_type or "FEED", now - post.published_at):
            continue
        if await redis.get(f"analysis:post:{post.id}"):
            continue
        if not await redis.set(f"analysis:tried:{post.id}", "1", nx=True, ex=12 * 3600):
            continue  # failed recently; try again later, not every hour
        try:
            await analytics.analyze_post(db, settings, llm, post.id, redis=redis)
            done += 1
        except AppError as exc:
            log.warning("auto analysis of %s failed: %s", post.id, exc.code)
            await db.rollback()
    return done


async def _analyses(redis: Any, ids: list[str]) -> list[dict[str, Any]]:
    out = []
    for pid in ids:
        raw = await redis.get(f"analysis:post:{pid}")
        if raw:
            try:
                out.append({"id": pid, **json.loads(raw)})
            except ValueError:
                continue
    return out


async def lessons_text(redis: Any, perf: dict[str, Any], limit: int = 6) -> str:
    """Next-step advice from the latest post analyses, newest first."""
    rows = {p["id"]: p for p in perf.get("posts", [])}
    lines = []
    for a in (await _analyses(redis, list(rows)))[:limit]:
        p = rows[a["id"]]
        steps = "; ".join(a.get("next_steps", [])[:3])
        lines.append(f"- [{p['format']}] {p['topic'][:80]} (score {a.get('score')}): {steps}")
    return "\n".join(lines)


class ProfileStrategy(BaseModel):
    summary: str = Field(min_length=3, max_length=700,
                         description="where the profile stands, in simple Uzbek")
    working: list[str] = Field(default_factory=list, max_length=5,
                               description="what is working, backed by the numbers")
    change: list[str] = Field(default_factory=list, max_length=5,
                              description="what to change or stop")
    pillars: list[str] = Field(default_factory=list, max_length=5,
                               description="3-5 content pillars (themes) to rotate")
    hooks: list[str] = Field(default_factory=list, max_length=10,
                             description="5-10 fresh opening hooks in the content language")
    ideas: list[str] = Field(default_factory=list, max_length=8,
                             description="next post/Reels/Story ideas, each 'format: idea'")
    best_time: str = Field(default="", max_length=200)


def strategy_prompt(*, username: str, niche: str, perf: dict[str, Any], overview: dict[str, Any],
                    lessons: str, language: str) -> str:
    acc = overview.get("account") or {}
    hours = ", ".join(f"{h['hour']}:00 ({h['avg_engagement_rate']}%)"
                      for h in overview.get("best_hours", [])[:3]) or "no data yet"
    return (
        f"Analyse the Instagram profile @{username} and write its content strategy.\n"
        f"NICHE: {niche or 'infer from the posts'}\nCONTENT LANGUAGE: {language}\n"
        f"FOLLOWERS: {acc.get('followers_count', 'unknown')}  POSTS: "
        f"{acc.get('media_count', 'unknown')}\n"
        f"BEST HOURS (our posts, local time): {hours}\n\n"
        f"LAST 30 DAYS (real Instagram insights):\n"
        f"{analytics.performance_prompt(perf) or '(nothing measured yet - plan a strong start)'}\n\n"
        f"LESSONS FROM RECENT POST ANALYSES:\n{lessons or '(none yet)'}\n\n"
        "Rules: use ONLY the numbers given, never invent numbers; be concrete and practical. "
        "summary/working/change/best_time in simple Uzbek (Latin). Hooks and ideas in the "
        "content language: short, specific, curiosity or benefit driven, no clickbait lies, "
        "no politics or religion. Ideas must cover feed posts, Reels and Stories."
    )


async def get_strategy(redis: Any, account_id: uuid.UUID | str) -> dict[str, Any] | None:
    raw = await redis.get(f"strategy:{account_id}")
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


async def refresh_strategy(db: AsyncSession, settings: Settings, llm: Any, redis: Any,
                           account: InstagramAccount, *, niche: str = "", language: str = "uz",
                           force: bool = False) -> dict[str, Any] | None:
    """Re-analyse the profile at most once a day (or right away with ``force``)."""
    from app.integrations.llm.structured import generate_structured

    if not force and not await redis.set(f"strategy:fresh:{account.id}", "1", nx=True,
                                         ex=int(STRATEGY_EVERY.total_seconds())):
        return None
    perf = await analytics.performance(db, account.id)
    try:
        overview = await analytics.account_overview(db, settings, days=30, redis=redis)
    except AppError:
        overview = {}
    out = (await generate_structured(
        llm, schema=ProfileStrategy, system="You are a senior Instagram growth strategist.",
        user=strategy_prompt(username=account.username, niche=niche, perf=perf,
                             overview=overview, lessons=await lessons_text(redis, perf),
                             language=language),
        max_tokens=4000, max_retries=settings.ai_max_retries)).value
    result = {**out.model_dump(), "at": now_utc().isoformat(),
              "measured": sum(f["measured"] for f in perf.get("formats", {}).values())}
    await redis.set(f"strategy:{account.id}", json.dumps(result, ensure_ascii=False),
                    ex=STRATEGY_KEEP)
    if force:
        await redis.set(f"strategy:fresh:{account.id}", "1",
                        ex=int(STRATEGY_EVERY.total_seconds()))
    return result


def strategy_text(strategy: dict[str, Any] | None) -> str:
    """The part of the strategy that steers the next idea."""
    if not strategy:
        return ""
    parts = []
    if strategy.get("pillars"):
        parts.append("CONTENT PILLARS: " + "; ".join(strategy["pillars"]))
    if strategy.get("change"):
        parts.append("CHANGE: " + "; ".join(strategy["change"]))
    if strategy.get("hooks"):
        parts.append("HOOK STYLES THAT FIT (adapt, do not copy word for word): "
                     + " | ".join(strategy["hooks"][:8]))
    if strategy.get("ideas"):
        parts.append("IDEA BANK (pick or improve one that fits the format): "
                     + " | ".join(strategy["ideas"][:8]))
    return "PROFILE STRATEGY (from the daily profile analysis):\n" + "\n".join(parts)


async def learning_context(redis: Any, account_id: uuid.UUID, perf: dict[str, Any]) -> str:
    lessons = await lessons_text(redis, perf)
    text = strategy_text(await get_strategy(redis, account_id))
    if lessons:
        text += ("\n" if text else "") + "LESSONS FROM RECENT POST ANALYSES:\n" + lessons
    return text


async def run_learning(db: AsyncSession, settings: Settings, llm: Any, redis: Any,
                       accounts: list[InstagramAccount], *, niche_for: Any,
                       language: str) -> dict[str, int]:
    """Hourly: analyse settled posts; daily: refresh each profile's strategy."""
    analysed = await auto_analyze(db, settings, llm, redis)
    strategies = 0
    for acc in accounts:
        try:
            if await refresh_strategy(db, settings, llm, redis, acc,
                                      niche=await niche_for(acc), language=language):
                strategies += 1
        except AppError as exc:
            log.warning("strategy refresh failed: %s", exc.code)
            await redis.delete(f"strategy:fresh:{acc.id}")
            await db.rollback()
    return {"analysed": analysed, "strategies": strategies}


__all__ = ["ProfileStrategy", "auto_analyze", "get_strategy", "learning_context",
           "lessons_text", "refresh_strategy", "run_learning", "strategy_text"]
