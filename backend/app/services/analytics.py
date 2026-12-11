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
                            "reach_series": [], "errors": []}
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
            live["errors"].append("Akkaunt statistikasi uchun instagram_manage_insights ruxsati "
                                  "kerak")
        live["reach_series"] = await graph.reach_series(account.ig_user_id, since=since,
                                                        until=until)
    except AppError as exc:
        live["errors"].append(exc.message)
    if redis is not None and not live["errors"]:
        await redis.set(cache_key, json.dumps(live), ex=900)
    out.update(live)
    return out


__all__ = ["METRICS", "account_overview", "best_hours", "collect_insights", "performance",
           "performance_prompt"]
