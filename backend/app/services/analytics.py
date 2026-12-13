"""Collect real Instagram insights for published media and summarise what works.

* Only numbers returned by the Instagram API are stored (``instagram_insights``); nothing is
  estimated. Metrics Meta does not offer for a media type are simply missing.
* Story insights disappear 24 h after posting, so Stories are read early and often.
* The summary feeds the autopilot's planning prompt (what topics/formats performed best).
"""

from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.core.timeutil import now_utc
from app.integrations.meta.graph import MetaError, MetaGraph, MetaPermissionError, MetaTokenInvalid
from app.models import (
    ActivityLog,
    ContentItem,
    InstagramAccount,
    InstagramInsight,
    PublishedPost,
    ScheduledPost,
)

log = logging.getLogger("app.analytics")

METRICS: dict[str, list[str]] = {
    "FEED": ["reach", "likes", "comments", "saved", "shares", "total_interactions", "views"],
    "REELS": ["reach", "likes", "comments", "saved", "shares", "total_interactions", "views",
              "ig_reels_avg_watch_time"],
    "STORY": ["reach", "replies", "shares", "total_interactions", "views"],
}
TRACK_DAYS = 8
PER_RUN = 25


def _due(product: str, published_at: datetime, last: datetime | None, now: datetime) -> bool:
    age = now - published_at
    if age < timedelta(minutes=45):
        return False
    if product == "STORY":
        if age > timedelta(hours=23, minutes=30):
            return last is None and age < timedelta(hours=24)
        return last is None or now - last >= timedelta(hours=3)
    if age > timedelta(days=TRACK_DAYS):
        return False
    every = timedelta(hours=3) if age < timedelta(days=1) else timedelta(hours=12)
    return last is None or now - last >= every


async def _store(db: AsyncSession, post: PublishedPost, values: dict[str, float],
                 now: datetime) -> None:
    existing = {r.metric: r for r in (await db.execute(select(InstagramInsight).where(
        InstagramInsight.published_post_id == post.id,
        InstagramInsight.period == "lifetime"))).scalars()}
    for metric, value in values.items():
        row = existing.get(metric)
        if row is None:
            row = InstagramInsight(instagram_account_id=post.instagram_account_id,
                                   published_post_id=post.id, metric=metric, period="lifetime",
                                   end_time=post.published_at)
            db.add(row)
        row.value = Decimal(str(value))
        row.collected_at = now


async def collect_insights(db: AsyncSession, settings: Settings, *, now: datetime | None = None,
                           graph_factory: Any = None) -> int:
    """Refresh insights of recent media. Returns how many media were updated."""
    from app.services.instagram_service import graph_for_account

    now = now or now_utc()
    last_q = (select(InstagramInsight.published_post_id,
                     func.max(InstagramInsight.collected_at).label("last"))
              .where(InstagramInsight.published_post_id.is_not(None))
              .group_by(InstagramInsight.published_post_id).subquery())
    rows = (await db.execute(
        select(PublishedPost, last_q.c.last)
        .outerjoin(last_q, last_q.c.published_post_id == PublishedPost.id)
        .where(PublishedPost.published_at >= now - timedelta(days=TRACK_DAYS))
        .order_by(PublishedPost.published_at.desc())
    )).all()
    due = [(p, last) for p, last in rows
           if _due(p.media_product_type or "FEED", p.published_at, last, now)][:PER_RUN]
    graphs: dict[uuid.UUID, MetaGraph | None] = {}
    done = 0
    for post, _last in due:
        acc_id = post.instagram_account_id
        if acc_id not in graphs:
            try:
                graphs[acc_id] = (graph_factory(acc_id) if graph_factory else
                                  (await graph_for_account(db, settings, acc_id))[1])
            except AppError:
                graphs[acc_id] = None
        graph = graphs[acc_id]
        if graph is None:
            continue
        product = post.media_product_type or "FEED"
        try:
            values = await graph.media_insights(post.ig_media_id, METRICS.get(product,
                                                                               METRICS["FEED"]))
            if product != "STORY":
                counts = await graph.media_counts(post.ig_media_id)
                if "like_count" in counts:
                    values.setdefault("likes", counts["like_count"])
                if "comments_count" in counts:
                    values.setdefault("comments", counts["comments_count"])
        except MetaPermissionError as exc:
            graphs[acc_id] = None
            recent = (await db.execute(select(func.count()).select_from(ActivityLog).where(
                ActivityLog.action == "insights_permission_missing",
                ActivityLog.entity_id == str(acc_id),
                ActivityLog.created_at >= now - timedelta(hours=24)))).scalar_one()
            if recent:  # say it once a day, not every hour
                continue
            db.add(ActivityLog(actor_type="system", actor_id="analytics",
                               action="insights_permission_missing", entity_type="instagram_account",
                               entity_id=str(acc_id), level="warning",
                               message="Statistikani o'qish uchun ruxsat yo'q (instagram_manage_insights). "
                                       "Tokenni shu ruxsat bilan qayta yarating.",
                               data={"code": exc.code}))
            continue
        except MetaTokenInvalid:
            graphs[acc_id] = None
            continue
        except MetaError as exc:
            log.warning("insights deferred for %s: %s", post.ig_media_id, exc.code)
            continue
        if values:
            await _store(db, post, values, now)
            done += 1
    await db.commit()
    return done


def _rate(m: dict[str, float]) -> float | None:
    reach = m.get("reach") or m.get("views")
    inter = m.get("total_interactions")
    if inter is None:
        inter = sum(m.get(k, 0.0) for k in ("likes", "comments", "saved", "shares", "replies"))
    if not reach:
        return None
    return round(inter / reach * 100, 2)


async def performance(db: AsyncSession, account_id: uuid.UUID | None = None, *,
                      days: int = 30) -> dict[str, Any]:
    """Per-post metrics + per-format averages for the last ``days`` days (real data only)."""
    since = now_utc() - timedelta(days=days)
    q = (select(PublishedPost, ContentItem)
         .join(ScheduledPost, ScheduledPost.id == PublishedPost.scheduled_post_id)
         .join(ContentItem, ContentItem.id == ScheduledPost.content_item_id)
         .where(PublishedPost.published_at >= since)
         .order_by(PublishedPost.published_at.desc()))
    if account_id is not None:
        q = q.where(PublishedPost.instagram_account_id == account_id)
    posts = (await db.execute(q)).all()
    ids = [p.id for p, _ in posts]
    metrics: dict[uuid.UUID, dict[str, float]] = defaultdict(dict)
    if ids:
        for r in (await db.execute(select(InstagramInsight).where(
                InstagramInsight.published_post_id.in_(ids)))).scalars():
            if r.value is not None and r.published_post_id is not None:
                metrics[r.published_post_id][r.metric] = float(r.value)
    items = []
    by_format: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p, item in posts:
        m = metrics.get(p.id, {})
        row = {
            "id": str(p.id), "format": item.format, "topic": item.topic[:160],
            "autopilot": item.subtype in ("autopilot", "plan"),
            "hook": (item.qc_report or {}).get("hook_key"),
            "published_at": p.published_at.isoformat(), "permalink": p.permalink,
            "reach": m.get("reach"), "views": m.get("views"),
            "likes": m.get("likes"), "comments": m.get("comments"), "saved": m.get("saved"),
            "shares": m.get("shares"), "interactions": m.get("total_interactions"),
            "engagement_rate": _rate(m) if m else None,
        }
        items.append(row)
        by_format[item.format].append(row)
    formats = {}
    for fmt, rows in by_format.items():
        measured = [r for r in rows if r["reach"] is not None]
        formats[fmt] = {
            "count": len(rows), "measured": len(measured),
            "avg_reach": round(sum(r["reach"] for r in measured) / len(measured))
            if measured else None,
            "avg_engagement_rate": round(sum(r["engagement_rate"] or 0 for r in measured)
                                         / len(measured), 2) if measured else None,
        }
    ranked = sorted((r for r in items if r["engagement_rate"] is not None),
                    key=lambda r: (r["engagement_rate"], r["reach"] or 0), reverse=True)
    return {"days": days, "formats": formats, "posts": items[:50], "top": ranked[:3],
            "bottom": ranked[-3:][::-1] if len(ranked) > 3 else []}


def performance_prompt(perf: dict[str, Any]) -> str:
    """Compact, factual summary for the planning prompt. Empty when nothing is measured yet."""
    lines = []
    for fmt, f in perf.get("formats", {}).items():
        if f["measured"]:
            lines.append(f"- {fmt}: {f['measured']} measured, avg reach {f['avg_reach']}, "
                         f"avg engagement {f['avg_engagement_rate']}%")
    if perf.get("top"):
        lines.append("Best performing (repeat what worked, with a NEW topic):")
        lines += [f"  * [{r['format']}] {r['topic']} — reach {r['reach']}, "
                  f"engagement {r['engagement_rate']}%" for r in perf["top"]]
    if perf.get("bottom"):
        lines.append("Weakest (avoid these angles):")
        lines += [f"  * [{r['format']}] {r['topic']} — reach {r['reach']}, "
                  f"engagement {r['engagement_rate']}%" for r in perf["bottom"]]
    return "\n".join(lines)


def best_hours(posts: list[dict[str, Any]], tz: str = "Asia/Tashkent") -> list[dict[str, Any]]:
    """Average engagement by local publishing hour, from our measured posts only."""
    from zoneinfo import ZoneInfo

    buckets: dict[int, list[float]] = defaultdict(list)
    for p in posts:
        if p.get("engagement_rate") is None:
            continue
        hour = datetime.fromisoformat(p["published_at"]).astimezone(ZoneInfo(tz)).hour
        buckets[hour].append(float(p["engagement_rate"]))
    rows = [{"hour": h, "posts": len(v), "avg_engagement_rate": round(sum(v) / len(v), 2)}
            for h, v in buckets.items()]
    return sorted(rows, key=lambda r: (r["avg_engagement_rate"], r["posts"]), reverse=True)


async def account_overview(db: AsyncSession, settings: Settings, *, days: int = 7,
                           redis: Any = None) -> dict[str, Any]:
    """Dashboard numbers: profile + account insights (live from Instagram, cached 15 min)
    + our per-post performance. Every number is real; unavailable ones are None."""
    import json

    from app.services.instagram_service import graph_for_account

    days = 30 if days > 7 else 7
    account = (await db.execute(select(InstagramAccount).where(
        InstagramAccount.status != "disconnected").order_by(InstagramAccount.created_at))
    ).scalars().first()
    perf = await performance(db, account.id if account else None, days=max(days, 30))
    out: dict[str, Any] = {
        "days": days, "account": None, "insights": {}, "reach_series": [], "errors": [],
        "series_metric": "reach", "media": [], "notes": [],
        "performance": perf, "best_hours": best_hours(perf["posts"], settings.timezone),
    }
    if account is None:
        return out
    cache_key = f"analytics:overview:{account.id}:{days}"
    if redis is not None:
        cached = await redis.get(cache_key)
        if cached:
            live = json.loads(cached)
            out.update(live)
            return out
    live: dict[str, Any] = {"account": {"username": account.username}, "insights": {},
                            "reach_series": [], "series_metric": "reach", "media": [],
                            "notes": [], "errors": []}
    try:
        _acc, graph = await graph_for_account(db, settings, account.id)
        info = await graph.account_info(account.ig_user_id)
        live["account"].update({k: info.get(k) for k in (
            "name", "followers_count", "media_count", "profile_picture_url")})
        until = int(now_utc().timestamp())
        since = until - days * 86400
        try:
            live["insights"] = await graph.account_insights(account.ig_user_id, since=since,
                                                            until=until)
        except MetaPermissionError:
            live["errors"].append(
                "Qamrov, ko'rishlar va boshqa statistika uchun Instagram «instagram_manage_insights» "
                "ruxsatini bermagan. Meta ilovasidagi Unified login konfiguratsiyasiga shu "
                "ruxsatni qo'shing va «Instagram orqali ulash» ni qayta bosing.")
        live["reach_series"] = await graph.reach_series(account.ig_user_id, since=since,
                                                        until=until)
        live["series_metric"] = getattr(graph, "series_metric", "reach")
        try:
            live["media"] = media_table(await graph.recent_media(account.ig_user_id, limit=24),
                                        info.get("followers_count"))
        except MetaTokenInvalid:
            raise
        except AppError as exc:  # the post table is extra: the rest of the dashboard stays
            log.warning("recent media for dashboard failed: %s", exc.message)
        ins = live["insights"]
        if graph.host == "session" and "reach" not in ins:
            live["notes"].append(
                "Qamrov va profil tashriflarini Instagram faqat Professional (Business yoki "
                "Creator) akkauntga beradi. Instagram ilovasida: Sozlamalar → Akkaunt turi → "
                "Professional akkauntga o'tish. O'tgandan keyin bu raqamlar o'zi chiqadi. "
                "Hozircha like, izoh va ko'rishlar postlardan hisoblandi.")
        followers = info.get("followers_count")
        if followers and isinstance(ins.get("total_interactions"), int | float):
            posts = ins.get("posts") or len([m for m in live["media"]
                                             if m["timestamp"] and m["timestamp"] >= _iso_ts(since)])
            if posts:
                ins["engagement_rate"] = round(ins["total_interactions"] / posts / followers
                                               * 100, 2)
    except AppError as exc:
        live["errors"].append(exc.message)
    if redis is not None and not live["errors"]:
        await redis.set(cache_key, json.dumps(live), ex=900)
    out.update(live)
    return out


def _iso_ts(ts: int) -> str:
    from datetime import UTC, datetime
    return datetime.fromtimestamp(ts, UTC).isoformat()


def media_table(media: list[dict[str, Any]], followers: int | None) -> list[dict[str, Any]]:
    """The account's latest posts (made by the agent or not) with their public numbers.
    ER = (likes + comments) / followers, the standard public engagement rate."""
    rows = []
    for m in media:
        likes = m.get("like_count")
        comments = m.get("comments_count")
        inter = (likes or 0) + (comments or 0)
        rows.append({
            "id": str(m.get("id") or ""), "timestamp": m.get("timestamp"),
            "caption": (m.get("caption") or "")[:120],
            "format": "REELS" if m.get("media_product_type") == "REELS" else (
                "CAROUSEL" if m.get("media_type") == "CAROUSEL_ALBUM" else "FEED"),
            "permalink": m.get("permalink"), "likes": likes, "comments": comments,
            "views": m.get("views"),
            "engagement_rate": round(inter / followers * 100, 2) if followers else None})
    return rows


# ------------------------------------------------------------------ one post in detail
METRIC_UZ = {"reach": "Qamrov", "views": "Ko'rishlar", "likes": "Like", "comments": "Izohlar",
             "saved": "Saqlashlar", "shares": "Ulashishlar", "total_interactions": "Reaksiyalar",
             "replies": "Javoblar", "ig_reels_avg_watch_time": "O'rtacha tomosha"}


async def _post_rows(db: AsyncSession, any_id: uuid.UUID) -> tuple[Any, ...] | None:
    """(PublishedPost, ScheduledPost, ContentItem) by published-post id or scheduled-post id."""
    row = (await db.execute(
        select(PublishedPost, ScheduledPost, ContentItem)
        .join(ScheduledPost, ScheduledPost.id == PublishedPost.scheduled_post_id)
        .join(ContentItem, ContentItem.id == ScheduledPost.content_item_id)
        .where((PublishedPost.id == any_id) | (PublishedPost.scheduled_post_id == any_id))
    )).first()
    return tuple(row) if row else None


async def post_detail(db: AsyncSession, settings: Settings, any_id: uuid.UUID, *,
                      redis: Any = None, graph: Any = None) -> dict[str, Any]:
    """Everything about one published post: live metrics (refreshed at most every 10 min),
    engagement rate, comparison with the account's 30-day average for the same format, the
    media, the caption and the last AI analysis. Numbers are real; missing ones are None."""
    import json

    from app.core.errors import NotFound
    from app.models import ContentVariant, MediaAsset
    from app.services.instagram_service import _storage, graph_for_account

    row = await _post_rows(db, any_id)
    if row is None:
        raise NotFound("Bu post hali joylanmagan yoki topilmadi")
    post, sp, item = row
    product = post.media_product_type or "FEED"
    notes: list[str] = []
    fresh_key = f"insights:fresh:{post.id}"
    if redis is None or not await redis.get(fresh_key):
        try:
            g = graph or (await graph_for_account(db, settings, post.instagram_account_id))[1]
            values = await g.media_insights(post.ig_media_id, METRICS.get(product, METRICS["FEED"]))
            if product != "STORY":
                counts = await g.media_counts(post.ig_media_id)
                for src, dst in (("like_count", "likes"), ("comments_count", "comments")):
                    if src in counts:
                        values.setdefault(dst, counts[src])
            if values:
                await _store(db, post, values, now_utc())
                await db.commit()
            if redis is not None:
                await redis.set(fresh_key, "1", ex=600)
        except MetaPermissionError:
            notes.append("Statistika uchun instagram_manage_insights ruxsati kerak")
        except AppError as exc:
            notes.append(f"Instagram'dan yangilab bo'lmadi: {exc.message}")
    metrics: dict[str, float] = {}
    collected = None
    for r in (await db.execute(select(InstagramInsight).where(
            InstagramInsight.published_post_id == post.id))).scalars():
        if r.value is not None:
            metrics[r.metric] = float(r.value)
            collected = max(collected, r.collected_at) if collected else r.collected_at
    perf = await performance(db, post.instagram_account_id, days=30)
    avg = perf["formats"].get(item.format) or {}
    er = _rate(metrics) if metrics else None
    compare = {
        "reach": round(metrics["reach"] / avg["avg_reach"] * 100) if metrics.get("reach")
        and avg.get("avg_reach") else None,
        "engagement_rate": round(er / avg["avg_engagement_rate"] * 100) if er
        and avg.get("avg_engagement_rate") else None,
        "avg_reach": avg.get("avg_reach"), "avg_engagement_rate": avg.get("avg_engagement_rate"),
        "measured": avg.get("measured", 0)}
    ranked = [p for p in perf["posts"] if p["engagement_rate"] is not None
              and p["format"] == item.format]
    ranked.sort(key=lambda p: p["engagement_rate"], reverse=True)
    rank = next((i + 1 for i, p in enumerate(ranked) if p["id"] == str(post.id)), None)
    variant = await db.get(ContentVariant, sp.variant_id)
    asset = (await db.execute(select(MediaAsset).where(MediaAsset.content_item_id == item.id)
                              .order_by(MediaAsset.created_at.desc()).limit(1))).scalars().first()
    media_url = None
    if asset is not None:
        try:
            media_url = _storage(settings, db).public_url(asset.storage_key)
        except AppError:
            media_url = None
    analysis = None
    if redis is not None:
        raw = await redis.get(f"analysis:post:{post.id}")
        analysis = json.loads(raw) if raw else None
    age_h = (now_utc() - post.published_at).total_seconds() / 3600
    return {
        "id": str(post.id), "format": item.format, "topic": item.topic,
        "caption": (variant.caption if variant else None) or "",
        "hook": (variant.slides or [None])[0] if variant and item.format == "image_post" else None,
        "autopilot": item.subtype in ("autopilot", "plan"),
        "media": {"url": media_url, "kind": asset.kind if asset else None,
                  "source": asset.source if asset else None},
        "published_at": post.published_at.isoformat(), "permalink": post.permalink,
        "age_hours": round(age_h, 1), "metrics": metrics,
        "labels": {k: METRIC_UZ.get(k, k) for k in metrics},
        "collected_at": collected.isoformat() if collected else None,
        "engagement_rate": er, "compare": compare,
        "rank": {"place": rank, "of": len(ranked)} if rank else None,
        "quality": {"score": item.qc_score, "hook": (item.qc_report or {}).get("hook_key")},
        "analysis": analysis, "notes": notes,
    }


def post_analysis_prompt(d: dict[str, Any]) -> str:
    c = d["compare"]
    lines = [
        f"FORMAT: {d['format']}  | published {d['age_hours']} hours ago",
        f"TOPIC: {d['topic']}", f"CAPTION:\n{d['caption'][:1500]}",
        "METRICS (real Instagram insights): " + (", ".join(
            f"{k}={v:g}" for k, v in d["metrics"].items()) or "none yet"),
        f"ENGAGEMENT RATE: {d['engagement_rate']}%",
        f"ACCOUNT 30-DAY AVERAGE for this format: reach {c['avg_reach']}, engagement "
        f"{c['avg_engagement_rate']}% ({c['measured']} posts measured)",
        f"THIS POST vs AVERAGE: reach {c['reach']}%, engagement {c['engagement_rate']}%",
        f"RANK among this format (30 days): {d['rank']}",
    ]
    return (
        "Analyse this Instagram post for its owner. Use ONLY the numbers given; never invent "
        "numbers. If the post is younger than 24 h, say results are still early. Explain in "
        "simple Uzbek (Latin) what worked, what did not and exactly what to do next time "
        "(hook, topic, format, time, caption, CTA).\n\n" + "\n".join(lines))


class PostAnalysis(BaseModel):
    score: int = Field(ge=0, le=100, description="overall result 0-100 relative to the account")
    verdict: str = Field(min_length=3, max_length=400)
    strengths: list[str] = Field(default_factory=list, max_length=5)
    weaknesses: list[str] = Field(default_factory=list, max_length=5)
    next_steps: list[str] = Field(default_factory=list, max_length=5)


async def analyze_post(db: AsyncSession, settings: Settings, llm: Any, any_id: uuid.UUID, *,
                       redis: Any = None) -> dict[str, Any]:
    import json

    from app.integrations.llm.structured import generate_structured

    d = await post_detail(db, settings, any_id, redis=redis)
    out = (await generate_structured(
        llm, schema=PostAnalysis, system="You are a precise, honest Instagram analyst.",
        user=post_analysis_prompt(d), max_tokens=3000,
        max_retries=settings.ai_max_retries)).value
    result = {**out.model_dump(), "at": now_utc().isoformat()}
    if redis is not None:
        await redis.set(f"analysis:post:{d['id']}", json.dumps(result, ensure_ascii=False),
                        ex=30 * 86400)
    return result


__all__ = ["METRICS", "PostAnalysis", "account_overview", "analyze_post", "best_hours",
           "collect_insights", "performance", "performance_prompt", "post_detail"]
