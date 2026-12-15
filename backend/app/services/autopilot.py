"""Autopilot: the agent plans, writes, designs, schedules and learns — without human approval.

One cycle (every ``AUTOPILOT_INTERVAL_SECONDS``, one leader via a Redis lock):

1. Refresh insights of recent media (hourly) — real numbers from Instagram only.
2. For each connected account pick the next format (post / Reels / Story) that still has room
   in today's limit and a free time slot inside the publishing window.
3. Ask the AI for a fresh topic (recent topics + what performed best/worst are in the prompt),
   write it with the 29-hook pipeline, then let a second AI pass review it (quality gate).
4. Design the media (feed image, Story image or Reels video) and queue it in
   ``scheduled_posts``. The existing scheduler publishes it at its time, with idempotency,
   retries and the Instagram quota check.

Safety rails (all enforced here, whatever is typed in the settings):
* hard daily limits per format (posts ≤ 3, Reels ≤ 2, Stories ≤ 5) and a minimum gap between
  feed publications; nothing outside the local publishing window;
* at most one autopilot item waiting per account, created ≤ 3 h before its slot;
* quality gate: deterministic checks + AI review score must reach ``autopilot_min_quality``;
  near-duplicate topics are rejected;
* failure backoff: 15 min → 1 h → 4 h → 24 h after consecutive generation failures, and a stop
  after 3 publish failures in 24 h (until "Davom ettirish" is pressed);
* everything it does is written to the activity feed, and every queued item can be cancelled.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import hashlib
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.errors import AppError, ProviderNotConnected
from app.core.locks import LockNotAcquired, redis_lock
from app.core.redis import get_redis
from app.core.timeutil import now_utc
from app.db.session import get_async_sessionmaker
from app.integrations.llm.base import LLMLimitError, LLMProvider
from app.integrations.llm.structured import generate_structured
from app.models import (
    ActivityLog,
    ContentItem,
    ContentVariant,
    InstagramAccount,
    MediaAsset,
    ScheduledPost,
    SystemSetting,
)
from app.services import analytics
from app.services import llm_limit
from app.services import media_render as mr
from app.services.content_generation import (
    SYSTEM_BASE,
    GeneratedPost,
    PostBrief,
    generate_post,
)
from app.services.runtime_settings import effective_settings

log = logging.getLogger("app.autopilot")

Format = Literal["image_post", "reel", "story"]
FORMATS: tuple[Format, ...] = ("image_post", "reel", "story")
FEED_FORMATS = ("image_post", "reel")
HARD_CAPS: dict[str, int] = {"image_post": 3, "reel": 2, "story": 5}
FORMAT_UZ = {"image_post": "post", "reel": "Reels", "story": "Story"}
LEAD = timedelta(minutes=10)  # never publish sooner than this after creating
PREPARE_AHEAD = timedelta(hours=3)  # create content at most this long before its slot
STORY_MIN_GAP = timedelta(minutes=90)
PUBLISH_FAILS_TO_STOP = 3
BACKOFF = (timedelta(minutes=15), timedelta(hours=1), timedelta(hours=4), timedelta(hours=24))
STATE_KEY = "autopilot.state"
ACTIVE = ("scheduled", "queued", "publishing", "container_created")


# ------------------------------------------------------------------ config
@dataclass(frozen=True, slots=True)
class AutopilotConfig:
    enabled: bool
    niche: str
    audience: str
    language: Literal["uz", "ru", "en"]
    brand_voice: str
    banned_topics: list[str]
    cta: str
    caps: dict[str, int]
    window_start: time
    window_end: time
    min_gap: timedelta
    min_quality: int
    tz: str

    @property
    def daily_total(self) -> int:
        return sum(self.caps.values())


def _clamp(value: Any, lo: int, hi: int, default: int) -> int:
    try:
        return min(max(int(value), lo), hi)
    except (TypeError, ValueError):
        return default


def _parse_window(raw: str) -> tuple[time, time]:
    m = re.fullmatch(r"\s*([01]\d|2[0-3]):([0-5]\d)\s*-\s*([01]\d|2[0-3]):([0-5]\d)\s*", raw or "")
    if not m:
        return time(9, 0), time(21, 0)
    start, end = time(int(m[1]), int(m[2])), time(int(m[3]), int(m[4]))
    if start >= end:
        return time(9, 0), time(21, 0)
    return start, end


def config_from(s: Settings) -> AutopilotConfig:
    start, end = _parse_window(s.autopilot_window)
    lang = s.autopilot_language if s.autopilot_language in ("uz", "ru", "en") else "uz"
    return AutopilotConfig(
        enabled=str(s.autopilot_enabled) == "on",
        niche=(s.autopilot_niche or "").strip()[:500],
        audience=(s.autopilot_audience or "").strip()[:500],
        language=lang,  # type: ignore[arg-type]
        brand_voice=(s.autopilot_brand_voice or "").strip()[:1000],
        banned_topics=[t.strip() for t in (s.autopilot_banned_topics or "").split(",")
                       if t.strip()][:50],
        cta=(s.autopilot_cta or "").strip()[:200],
        caps={"image_post": _clamp(s.autopilot_posts_per_day, 0, HARD_CAPS["image_post"], 1),
              "reel": _clamp(s.autopilot_reels_per_day, 0, HARD_CAPS["reel"], 1),
              "story": _clamp(s.autopilot_stories_per_day, 0, HARD_CAPS["story"], 2)},
        window_start=start, window_end=end,
        min_gap=timedelta(minutes=_clamp(s.autopilot_min_gap_minutes, 60, 1440, 180)),
        min_quality=_clamp(s.autopilot_min_quality, 40, 95, 70),
        tz=s.timezone or "Asia/Tashkent",
    )


# ------------------------------------------------------------------ planning (pure)
@dataclass(frozen=True, slots=True)
class Slot:
    format: Format
    when: datetime


def _window(cfg: AutopilotConfig, day: date) -> tuple[datetime, datetime]:
    tz = ZoneInfo(cfg.tz)
    return (datetime.combine(day, cfg.window_start, tz), datetime.combine(day, cfg.window_end, tz))


def plan_next(cfg: AutopilotConfig, now: datetime, *, done_today: dict[str, int],
              last_feed_at: datetime | None, last_story_at: datetime | None,
              force: bool = False) -> Slot | None:
    """Next format and time to publish today, or None when today's plan is complete/closed.

    ``done_today`` counts autopilot items planned for today (any outcome except cancelled), so a
    failure never makes the agent create extra content the same day."""
    local_now = now.astimezone(ZoneInfo(cfg.tz))
    start, end = _window(cfg, local_now.date())
    remaining = {f: cfg.caps.get(f, 0) - done_today.get(f, 0) for f in FORMATS}
    candidates = [f for f in FORMATS if remaining[f] > 0]
    if not candidates:
        return None
    # the format furthest behind its daily target goes first (posts before Reels before Stories)
    candidates.sort(key=lambda f: (done_today.get(f, 0) / max(cfg.caps[f], 1), FORMATS.index(f)))
    window_len = end - start
    feed_total = sum(cfg.caps[f] for f in FEED_FORMATS)
    feed_gap = max(cfg.min_gap, window_len / feed_total) if feed_total else cfg.min_gap
    story_gap = max(STORY_MIN_GAP, window_len / cfg.caps["story"]) if cfg.caps["story"] else \
        STORY_MIN_GAP
    if force:  # "Hozir yarat": only today's limits apply
        return Slot(candidates[0], now + timedelta(minutes=3))
    earliest = max(now + LEAD, start.astimezone(now.tzinfo))
    for fmt in candidates:
        when = earliest
        last, gap = (last_story_at, story_gap) if fmt == "story" else (last_feed_at, feed_gap)
        if last is not None:
            when = max(when, last + gap)
        if when <= end.astimezone(now.tzinfo):
            return Slot(fmt, when)
    return None


# ------------------------------------------------------------------ quality
_WORD = re.compile(r"\w+", re.UNICODE)


def _words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) > 3}


def is_duplicate(topic: str, recent: list[str], threshold: float = 0.6) -> bool:
    a = _words(topic)
    if not a:
        return False
    for other in recent:
        b = _words(other)
        if b and len(a & b) / len(a | b) >= threshold:
            return True
    return False


class IdeaOut(BaseModel):
    topic: str = Field(min_length=5, max_length=300)
    angle: str = Field(min_length=5, max_length=500)
    goal: str = Field(min_length=2, max_length=120)
    label: str = Field(min_length=2, max_length=30, description="2-3 word category tag")
    visual: str = Field(default="", max_length=600,
                        description="ENGLISH description of one photo/video scene that fits the "
                                    "post (people, place, objects, mood). No text in the scene.")


class ReviewOut(BaseModel):
    score: int = Field(ge=0, le=100)
    publishable: bool
    problems: list[str] = Field(default_factory=list, max_length=10)


FORMAT_GUIDE = {
    "image_post": "a feed image post people SAVE: one clear, practical idea with 3-4 takeaways",
    "reel": "a short vertical Reels video (4-6 text scenes, ~15 s): a strong hook, one idea "
            "per scene, fast and punchy",
    "story": "a light Instagram Story: one quick tip, question or reminder that gets replies",
}


def idea_prompt(cfg: AutopilotConfig, niche: str, fmt: str, recent: list[str], perf: str,
                today: date, extra: str = "") -> str:
    avoid = "\n".join(f"- {t}" for t in recent[:40]) or "(nothing published yet)"
    return (
        f"ACCOUNT NICHE: {niche}\nAUDIENCE: {cfg.audience or 'infer from the niche'}\n"
        f"LANGUAGE: {cfg.language}\nBRAND VOICE: {cfg.brand_voice or 'friendly, expert, concise'}\n"
        f"BANNED TOPICS: {', '.join(cfg.banned_topics) or 'none'}\n"
        f"TODAY: {today.isoformat()} ({today.strftime('%A')})\n\n"
        f"Plan the NEXT piece of content: {FORMAT_GUIDE[fmt]}.\n"
        "Rules: a topic that is genuinely useful for this audience; it must NOT repeat or closely "
        "resemble any recent topic below; no invented statistics, prices, discounts, "
        "testimonials or promises; nothing about banned topics, politics or religion. "
        "Write topic, angle and label in the content language; write visual in English (a "
        "realistic, attractive scene for the photo or video, no text or logos in it).\n\n"
        f"RECENT TOPICS (do not repeat):\n{avoid}\n\n"
        f"PERFORMANCE DATA (real Instagram insights):\n{perf or '(no data yet)'}\n{extra}"
    )


def review_prompt(fmt: str, brief: PostBrief, gen: GeneratedPost) -> str:
    d = gen.draft
    return (
        f"Review this Instagram {fmt} before it is published automatically, without a human. "
        f"Language must be {brief.language}. Audience: {brief.audience or 'general'}.\n\n"
        f"HOOK: {d.hook_text}\nKEY POINTS: {' | '.join(d.key_points)}\nCAPTION:\n{d.caption}\n"
        f"HASHTAGS: {' '.join(d.hashtags)}\n\n"
        "Score 0-100 for overall quality (usefulness, clarity, correct grammar/spelling in the "
        "target language, honesty, fit for Instagram). publishable=false if anything is "
        "factually doubtful, misleading, offensive, spammy, off-topic, or written in the wrong "
        "language. List concrete problems."
    )


@dataclass(slots=True)
class Candidate:
    format: Format
    idea: IdeaOut
    brief: PostBrief
    post: GeneratedPost
    review: ReviewOut
    score: int
    issues: list[str] = field(default_factory=list)


def quality_score(gen: GeneratedPost, review: ReviewOut) -> int:
    hook = int(gen.top_hooks[0]["score"]) if gen.top_hooks else 0  # type: ignore[call-overload]
    warnings = sum(1 for i in gen.qc_issues if i.severity == "warning")
    return max(0, min(100, round(0.4 * hook + 0.6 * review.score) - 3 * warnings))


# ------------------------------------------------------------------ state
async def load_state(db: AsyncSession) -> dict[str, Any]:
    row = (await db.execute(select(SystemSetting).where(SystemSetting.key == STATE_KEY))
           ).scalar_one_or_none()
    return dict(row.value) if row is not None and isinstance(row.value, dict) else {}


async def save_state(db: AsyncSession, state: dict[str, Any]) -> None:
    row = (await db.execute(select(SystemSetting).where(SystemSetting.key == STATE_KEY))
           ).scalar_one_or_none()
    if row is None:
        row = SystemSetting(key=STATE_KEY, is_secret=False)
        db.add(row)
    row.value = state
    await db.commit()


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def _dt(raw: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(raw) if raw else None
    except (TypeError, ValueError):
        return None


def backoff_for(failures: int) -> timedelta:
    return BACKOFF[min(max(failures, 1), len(BACKOFF)) - 1]


async def _log(db: AsyncSession, action: str, message: str, *, level: str = "info",
               entity_id: str | None = None, data: dict[str, Any] | None = None) -> None:
    db.add(ActivityLog(actor_type="agent", actor_id="autopilot", action=action,
                       entity_type="autopilot", entity_id=entity_id, level=level,
                       message=message[:1000], data=data or {}))
    await db.commit()


async def record_failure(db: AsyncSession, message: str, *, code: str = "AUTOPILOT_FAILED",
                         pause: timedelta | None = None) -> None:
    state = await load_state(db)
    failures = int(state.get("failures", 0)) + 1
    wait = pause or backoff_for(failures)
    until = now_utc() + wait
    state.update(failures=failures, paused_until=_iso(until), last_error=message[:500],
                 last_error_code=code, last_error_at=_iso(now_utc()))
    await save_state(db, state)
    mins = round(wait.total_seconds() / 60)
    await _log(db, "autopilot_failed",
               f"Avtopilot: {message[:400]} — {mins} daqiqadan keyin qayta uriniladi",
               level="warning", data={"code": code, "failures": failures})


async def record_success(db: AsyncSession) -> None:
    state = await load_state(db)
    state.update(failures=0, paused_until=None, last_success_at=_iso(now_utc()))
    await save_state(db, state)


async def resume(db: AsyncSession) -> None:
    state = await load_state(db)
    state.update(failures=0, paused_until=None, publish_failures_ack_at=_iso(now_utc()),
                 last_error=None, last_error_code=None)
    await save_state(db, state)
    await _log(db, "autopilot_resumed", "Avtopilot qayta ishga tushirildi")


# ------------------------------------------------------------------ queries
def _local_day_bounds(cfg: AutopilotConfig, now: datetime) -> tuple[datetime, datetime]:
    tz = ZoneInfo(cfg.tz)
    day = now.astimezone(tz).date()
    start = datetime.combine(day, time(0, 0), tz)
    return start, start + timedelta(days=1)


async def done_today(db: AsyncSession, cfg: AutopilotConfig, account_id: uuid.UUID,
                     now: datetime) -> dict[str, int]:
    start, end = _local_day_bounds(cfg, now)
    rows = (await db.execute(
        select(ContentItem.format, func.count())
        .where(ContentItem.instagram_account_id == account_id,
               ContentItem.subtype == "autopilot", ContentItem.status != "cancelled",
               ContentItem.planned_publish_at >= start, ContentItem.planned_publish_at < end)
        .group_by(ContentItem.format))).all()
    return {fmt: int(n) for fmt, n in rows}


async def _last_at(db: AsyncSession, cfg: AutopilotConfig, account_id: uuid.UUID,
                   formats: tuple[str, ...], now: datetime) -> datetime | None:
    """Latest publish time (done or planned) of these formats up to the end of today —
    manual posts count too, so the agent never crowds the owner's own posts."""
    _start, day_end = _local_day_bounds(cfg, now)
    return (await db.execute(
        select(func.max(ScheduledPost.scheduled_at))
        .join(ContentItem, ContentItem.id == ScheduledPost.content_item_id)
        .where(ScheduledPost.instagram_account_id == account_id,
               ContentItem.format.in_(formats), ScheduledPost.scheduled_at < day_end,
               ScheduledPost.status.in_((*ACTIVE, "published"))))).scalar_one_or_none()


async def pending_item(db: AsyncSession, account_id: uuid.UUID) -> ScheduledPost | None:
    return (await db.execute(
        select(ScheduledPost).join(ContentItem, ContentItem.id == ScheduledPost.content_item_id)
        .where(ScheduledPost.instagram_account_id == account_id,
               ContentItem.subtype == "autopilot", ScheduledPost.status.in_(ACTIVE))
        .limit(1))).scalar_one_or_none()


async def recent_topics(db: AsyncSession, account_id: uuid.UUID, limit: int = 40) -> list[str]:
    return list((await db.execute(
        select(ContentItem.topic).where(ContentItem.instagram_account_id == account_id,
                                        ContentItem.status != "cancelled")
        .order_by(ContentItem.created_at.desc()).limit(limit))).scalars())


async def publish_failures_24h(db: AsyncSession, state: dict[str, Any], now: datetime) -> int:
    since = now - timedelta(hours=24)
    ack = _dt(state.get("publish_failures_ack_at"))
    if ack and ack > since:
        since = ack
    return int((await db.execute(
        select(func.count()).select_from(ScheduledPost)
        .join(ContentItem, ContentItem.id == ScheduledPost.content_item_id)
        .where(ContentItem.subtype.in_(("autopilot", "plan")),
               ScheduledPost.status.in_(("failed", "manual_action_required")),
               func.coalesce(ScheduledPost.updated_at, ScheduledPost.created_at) >= since)
    )).scalar_one())


# ------------------------------------------------------------------ generation
async def make_candidate(llm: LLMProvider, settings: Settings, cfg: AutopilotConfig, *,
                         niche: str, fmt: Format, recent: list[str], perf: str,
                         today: date, fixed: IdeaOut | None = None) -> Candidate:
    """Idea -> 29-hook post -> AI review. Retries once with a new idea if the first one is a
    duplicate or fails the quality gate. Raises AppError when nothing good enough came out."""
    mt, mr_ = settings.ai_max_output_tokens, settings.ai_max_retries
    extra, last_reason = "", ""
    for _attempt in range(2):
        if fixed is not None:  # the owner chose the topic (command / plan): keep it
            idea = fixed
        else:
            idea = (await generate_structured(
                llm, schema=IdeaOut,
                system="You are the content strategist of an Instagram account. " + SYSTEM_BASE,
                user=idea_prompt(cfg, niche, fmt, recent, perf, today, extra),
                max_tokens=1500, max_retries=mr_)).value
        if fixed is None and is_duplicate(idea.topic, recent):
            last_reason = f"mavzu takrorlandi: {idea.topic}"
            extra = f"\nYour previous idea '{idea.topic}' was too similar to a recent topic."
            continue
        brief = PostBrief(
            topic=f"{idea.topic} — {idea.angle}"[:500] + (f" (account: {niche[:200]})"
                                                          if fixed is not None else ""),
            audience=cfg.audience or None,
            goal=idea.goal[:300], language=cfg.language, format=fmt,
            brand_voice=cfg.brand_voice or None, banned_topics=cfg.banned_topics,
            cta_hint=cfg.cta or None)
        gen = await generate_post(llm, brief, max_tokens=mt, max_retries=mr_)
        if not gen.qc_passed:
            last_reason = "sifat tekshiruvi: " + "; ".join(
                i.message for i in gen.qc_issues if i.severity == "error")
            extra = f"\nAvoid this problem: {last_reason}"
            continue
        if fmt == "reel" and len(gen.draft.key_points) < 2:
            last_reason = "Reels uchun sahnalar yetarli emas"
            continue
        review = (await generate_structured(
            llm, schema=ReviewOut,
            system="You are a strict Instagram editor. " + SYSTEM_BASE,
            user=review_prompt(fmt, brief, gen), max_tokens=1000, max_retries=mr_)).value
        score = quality_score(gen, review)
        if not review.publishable or score < cfg.min_quality:
            last_reason = (f"sifat bahosi {score} < {cfg.min_quality}" if review.publishable
                           else "muharrir rad etdi") + (
                f" ({'; '.join(review.problems[:3])})" if review.problems else "")
            extra = f"\nThe previous draft was rejected: {last_reason}"
            continue
        return Candidate(fmt, idea, brief, gen, review, score,
                         [i.message for i in gen.qc_issues])
    raise QualityRejected(last_reason or "kontent sifat talabiga javob bermadi")


class QualityRejected(AppError):
    code, status_code = "AUTOPILOT_QUALITY_REJECTED", 422


def assemble_caption(gen: GeneratedPost) -> tuple[str, list[str]]:
    caption = gen.draft.caption.strip()
    present = {w.lower() for w in caption.split() if w.startswith("#")}
    tags = [h for h in dict.fromkeys(gen.draft.hashtags) if h.lower() not in present]
    room = 30 - len(present)
    tags = tags[:max(room, 0)]
    full = caption
    if tags:
        full = f"{caption}\n\n{' '.join(tags)}"
    while len(full) > 2200 and tags:
        tags.pop()
        full = f"{caption}\n\n{' '.join(tags)}" if tags else caption
    return full[:2200], [h for h in dict.fromkeys(gen.draft.hashtags)][:30]


def visual_prompt(c: Candidate, *, niche: str, video: bool) -> str:
    """Prompt for the AI photo/clip. The hook text is added later by us (AI models misspell
    Uzbek), so the scene itself must contain no text at all."""
    scene = (c.idea.visual or "").strip() or f"A scene that illustrates: {c.idea.topic}"
    kind = ("a vertical 9:16 Instagram Reels video clip, smooth cinematic camera movement, "
            "natural motion, no one talking to the camera" if video else
            "a vertical Instagram photo")
    return (f"Create {kind}. Scene: {scene}. Topic: {c.idea.topic}. Account theme: {niche}. "
            "Style: photorealistic, modern, authentic, natural light, rich but natural colours, "
            "sharp focus, professional quality. Keep the lower third calm and uncluttered. "
            "Absolutely no text, letters, numbers, captions, subtitles, logos or watermarks.")[:1800]


async def _ai_used_today(db: AsyncSession, account_id: uuid.UUID, tz: str) -> dict[str, int]:
    start = datetime.combine(now_utc().astimezone(ZoneInfo(tz)).date(), time.min,
                             tzinfo=ZoneInfo(tz))
    rows = await db.execute(select(MediaAsset.source, func.count()).where(
        MediaAsset.instagram_account_id == account_id, MediaAsset.created_at >= start,
        MediaAsset.source.in_(("generated_image", "generated_video"))).group_by(MediaAsset.source))
    return {src: int(n) for src, n in rows}


async def render_media(c: Candidate, *, username: str, settings: Settings | None = None,
                       ai_left: dict[str, int] | None = None, niche: str = ""
                       ) -> tuple[bytes, str, str, dict[str, Any]]:
    """Returns (bytes, mime, kind, meta). With AI media switched on (and budget left) the
    background is an AI photo / clip; any AI failure falls back to the designed cards, so a
    post is never lost because an image API is down. meta["source"] says which one was used."""
    from app.integrations import media_ai

    d = c.post.draft
    seed = f"{username}|{c.idea.topic}"
    footer = f"@{username}"
    ai_on = settings is not None and str(settings.ai_media) == "on"
    left = ai_left or {}
    ai_error: str | None = None
    if ai_on and c.format in ("image_post", "story") and left.get("image", 0) > 0 \
            and media_ai.image_provider(settings) is not None:  # type: ignore[arg-type]
        try:
            gen = await media_ai.generate_image(
                settings, visual_prompt(c, niche=niche, video=False),  # type: ignore[arg-type]
                aspect="9:16" if c.format == "story" else "4:5")
            story = c.format == "story"
            card = mr.CardText(d.hook_text, (d.key_points[0],) if story and d.key_points else (),
                               c.idea.label, footer)
            data = await asyncio.to_thread(mr.render_photo_card, gen.data, card, seed=seed,
                                           story=story)
            return data, "image/jpeg", "image", {
                "width": 1080, "height": 1920 if story else 1350, "source": "generated_image",
                "provider": f"{gen.provider}:{gen.model}"}
        except AppError as exc:
            ai_error = exc.message
    if ai_on and c.format == "reel" and left.get("video", 0) > 0 \
            and media_ai.video_ready(settings):  # type: ignore[arg-type]
        try:
            gen = await media_ai.generate_video(
                settings, visual_prompt(c, niche=niche, video=True))  # type: ignore[arg-type]
            video = await mr.render_clip_reel(gen.data, mr.CardText(d.hook_text, (), c.idea.label),
                                              seed=seed)
            return video.data, "video/mp4", "video", {
                "width": video.width, "height": video.height, "duration_ms": video.duration_ms,
                "source": "generated_video", "provider": f"{gen.provider}:{gen.model}"}
        except AppError as exc:
            ai_error = exc.message
    meta: dict[str, Any] = {"source": "rendered", "provider": "autopilot"}
    if ai_error:
        meta["ai_error"] = ai_error[:300]
    if c.format == "image_post":
        data = await asyncio.to_thread(mr.render_feed_image, mr.CardText(
            d.hook_text, tuple(d.key_points[:4]), c.idea.label, footer), seed=seed)
        return data, "image/jpeg", "image", {"width": 1080, "height": 1350, **meta}
    if c.format == "story":
        point = (d.key_points[0],) if d.key_points else ()
        data = await asyncio.to_thread(mr.render_story_image, mr.CardText(
            d.hook_text, point, c.idea.label, footer), seed=seed)
        return data, "image/jpeg", "image", {"width": 1080, "height": 1920, **meta}
    scenes = [mr.CardText(d.hook_text, (), c.idea.label)]
    scenes += [mr.CardText(p) for p in d.key_points[:5]]
    scenes.append(mr.CardText(d.cta[:120], (), "", footer))
    scenes = scenes[:8]
    voices, voice_error = await narrate(settings, [s.headline for s in scenes])
    if voice_error:
        meta["voice_error"] = voice_error[:300]
    if any(voices):
        meta["voice"] = str(settings.reels_voice)  # type: ignore[union-attr]
    video = await mr.render_reel(scenes, seed=seed, voices=voices if any(voices) else None)
    return video.data, "video/mp4", "video", {"width": video.width, "height": video.height,
                                              "duration_ms": video.duration_ms, **meta}


async def narrate(settings: Settings | None, lines: list[str]) -> tuple[list[bytes | None], str | None]:
    """Uzbek narration for each Reels scene (Claude wrote the words). Never blocks the post:
    without a voice key, or if a line fails, that scene just has music."""
    from app.integrations import tts

    if settings is None or not tts.voice_ready(settings):
        return [None] * len(lines), None
    results = await asyncio.gather(*(tts.synthesize(settings, line) for line in lines),
                                   return_exceptions=True)
    voices: list[bytes | None] = []
    error: str | None = None
    for r in results:
        if isinstance(r, bytes):
            voices.append(r)
        else:
            voices.append(None)
            if isinstance(r, AppError):
                error = error or r.message
            elif isinstance(r, Exception):
                error = error or "Diktor ovozini yaratib bo'lmadi"
            else:
                raise r
    return voices, error


async def queue_candidate(db: AsyncSession, settings: Settings, account: InstagramAccount,
                          c: Candidate, when: datetime, storage: Any = None,
                          item: ContentItem | None = None) -> ScheduledPost:
    from app.services.instagram_service import _storage

    used = await _ai_used_today(db, account.id, settings.timezone or "Asia/Tashkent")
    ai_left = {"image": int(settings.ai_images_per_day) - used.get("generated_image", 0),
               "video": int(settings.ai_videos_per_day) - used.get("generated_video", 0)}
    data, mime, kind, meta = await render_media(c, username=account.username, settings=settings,
                                                ai_left=ai_left,
                                                niche=config_from(settings).niche or c.brief.audience or "")
    sha = hashlib.sha256(data).hexdigest()
    ext = "mp4" if kind == "video" else "jpg"
    key = f"instagram/{account.id}/{now_utc():%Y/%m}/ap-{uuid.uuid4().hex}.{ext}"
    storage = storage or _storage(settings, db)
    await storage.put(key, data, mime)
    caption, hashtags = assemble_caption(c.post)
    if c.format == "story":
        caption = None  # type: ignore[assignment]
    d = c.post.draft
    if item is None:
        item = ContentItem(instagram_account_id=account.id, format=c.format,
                           subtype="autopilot", topic=c.idea.topic[:500], goal=c.idea.goal)
        db.add(item)
    item.language, item.status, item.qc_score = c.brief.language, "scheduled", c.score
    item.auto_publish_allowed, item.planned_publish_at = True, when
    item.qc_report = {"hook_key": c.post.selected_hook_key, "hook_score": c.post.top_hooks[0]["score"]
                   if c.post.top_hooks else None, "review_score": c.review.score,
                   "review_problems": c.review.problems, "issues": c.issues,
                   "angle": c.idea.angle, "provider": c.post.provider, "model": c.post.model,
                   "media_source": meta["source"], "media_error": meta.get("ai_error")}
    await db.flush()
    variant = ContentVariant(
        content_item_id=item.id, version=1, caption=caption, hashtags=hashtags, cta=d.cta,
        slides=list(d.key_points),
        reel_script={"scenes": [d.hook_text, *d.key_points, d.cta]} if c.format == "reel" else None,
        story_spec={"headline": d.hook_text, "points": d.key_points[:1]}
        if c.format == "story" else None)
    db.add(variant)
    await db.flush()
    item.selected_variant_id = variant.id
    db.add(MediaAsset(instagram_account_id=account.id, content_item_id=item.id, kind=kind,
                      source=meta["source"], storage_key=key, mime_type=mime,
                      size_bytes=len(data),
                      width=meta.get("width"), height=meta.get("height"),
                      duration_ms=meta.get("duration_ms"), sha256=sha, status="ready",
                      provider=meta["provider"][:64],
                      meta={"alt_text": d.alt_text,
                            "ai_generated": meta["source"] != "rendered"}))
    sp = ScheduledPost(
        content_item_id=item.id, variant_id=variant.id, instagram_account_id=account.id,
        scheduled_at=when, status="scheduled",
        # one key per item: a failed earlier item with an identical design must not block this one
        idempotency_key=hashlib.sha256(
            f"ap|{account.id}|{c.format}|{sha}|{item.id}".encode()).hexdigest())
    db.add(sp)
    local = when.astimezone(ZoneInfo(settings.timezone or "Asia/Tashkent"))
    db.add(ActivityLog(
        actor_type="agent", actor_id="autopilot", action="autopilot_created",
        entity_type="scheduled_post", entity_id=str(sp.id), level="info",
        message=(f"{'Reja bo' + chr(39) + 'yicha' if item.subtype == 'plan' else 'Avtopilot'} "
                 f"{FORMAT_UZ[c.format]} tayyorladi: «{c.idea.topic[:120]}» — "
                 f"sifat {c.score}/100, {local:%d.%m %H:%M} da joylanadi"),
        data={"format": c.format, "score": c.score, "hook": c.post.selected_hook_key}))
    await db.commit()
    return sp


# ------------------------------------------------------------------ the cycle
@dataclass(slots=True)
class CycleResult:
    created: int = 0
    insights: int = 0
    skipped: str | None = None


async def _niche(db: AsyncSession, settings: Settings, cfg: AutopilotConfig,
                 account: InstagramAccount, redis: Any) -> str:
    if cfg.niche:
        return cfg.niche
    cache_key = f"autopilot:bio:{account.id}"
    cached = await redis.get(cache_key)
    if cached:
        return cached.decode() if isinstance(cached, bytes) else str(cached)
    from app.services.instagram_service import graph_for_account

    try:
        _acc, graph = await graph_for_account(db, settings, account.id)
        bio = await graph.biography(account.ig_user_id)
    except AppError:
        bio = ""
    text = (bio or "").strip()
    if text:
        await redis.set(cache_key, text, ex=24 * 3600)
    return text


PLAN_MISSED_AFTER = timedelta(hours=2)
PLAN_MAX_ATTEMPTS = 3
FORMAT_LABEL_DEFAULT = {"image_post": "Foydali", "reel": "Reels", "story": "Yangi"}


async def _has_plan_today(db: AsyncSession, cfg: AutopilotConfig, account_id: uuid.UUID,
                          now: datetime) -> bool:
    start, end = _local_day_bounds(cfg, now)
    n = (await db.execute(select(func.count()).select_from(ContentItem).where(
        ContentItem.instagram_account_id == account_id, ContentItem.subtype == "plan",
        ContentItem.status != "cancelled", ContentItem.planned_publish_at >= start,
        ContentItem.planned_publish_at < end))).scalar_one()
    return bool(n)


async def _plan_task(db: AsyncSession, settings: Settings, cfg: AutopilotConfig,
                     account: InstagramAccount, redis: Any, llm: LLMProvider | None,
                     now: datetime, storage: Any) -> str:
    """Prepare the next due task of the owner's plan. Returns created / none / stop."""
    item = (await db.execute(
        select(ContentItem).where(ContentItem.instagram_account_id == account.id,
                                  ContentItem.subtype == "plan",
                                  ContentItem.status == "pending",
                                  ContentItem.planned_publish_at <= now + PREPARE_AHEAD)
        .order_by(ContentItem.planned_publish_at).limit(1))).scalar_one_or_none()
    if item is None or item.planned_publish_at is None:
        return "none"
    if item.planned_publish_at < now - PLAN_MISSED_AFTER:
        item.status = "failed"
        item.qc_report = {**(item.qc_report or {}), "error": "vaqti o'tib ketdi"}
        await db.commit()
        await _log(db, "plan_task_missed",
                   f"Reja vazifasi o'tkazib yuborildi (vaqti o'tib ketgan): {item.topic[:120]}",
                   level="warning", entity_id=str(item.id))
        return "none"
    if item.format == "reel" and mr.ffmpeg_path() is None:
        item.status = "failed"
        item.qc_report = {**(item.qc_report or {}), "error": "FFmpeg yo'q"}
        await db.commit()
        await _log(db, "autopilot_reels_unavailable",
                   "Serverda FFmpeg yo'q — rejadagi Reels tayyorlanmadi", level="error")
        return "none"
    try:
        if llm is None:
            from app.integrations.llm.registry import get_llm

            llm = get_llm(settings)
    except ProviderNotConnected as exc:
        await record_failure(db, exc.message, code=exc.code, pause=timedelta(hours=1))
        return "stop"
    niche = await _niche(db, settings, cfg, account, redis) or item.topic
    fixed = IdeaOut(topic=item.topic[:300], angle=(item.goal or item.topic)[:500],
                    goal="engagement", label=FORMAT_LABEL_DEFAULT[item.format])
    when = max(item.planned_publish_at, now + timedelta(minutes=3))
    item_id = item.id  # after a rollback the ORM object is expired and must not be touched
    try:
        cand = await make_candidate(
            llm, settings, cfg, niche=niche, fmt=item.format,  # type: ignore[arg-type]
            recent=await recent_topics(db, account.id), perf="",
            today=now.astimezone(ZoneInfo(cfg.tz)).date(), fixed=fixed)
        await db.refresh(item)
        if item.status != "pending":  # cancelled by the owner while the AI was writing
            return "none"
        await queue_candidate(db, settings, account, cand, when, storage=storage, item=item)
    except LLMLimitError as exc:
        # not the task's fault: keep it pending (no attempt counted) and wait for the reset
        await db.rollback()
        until = await llm_limit.note(redis, exc, now)
        await record_failure(db, exc.message, code=exc.code, pause=until - now)
        return "stop"
    except Exception as exc:
        if not isinstance(exc, AppError):
            log.exception("plan task crashed")
        await db.rollback()
        item = await db.get(ContentItem, item_id)  # type: ignore[assignment]
        if item is None:
            return "stop"
        attempts = int((item.qc_report or {}).get("attempts", 0)) + 1
        item.qc_report = {**(item.qc_report or {}), "attempts": attempts,
                          "error": getattr(exc, "message", type(exc).__name__)[:300]}
        if attempts >= PLAN_MAX_ATTEMPTS:
            item.status = "failed"
        await db.commit()
        await record_failure(db, f"Rejadagi {FORMAT_UZ.get(item.format, 'post')} tayyorlanmadi "
                                 f"({attempts}/{PLAN_MAX_ATTEMPTS}) — "
                                 f"{getattr(exc, 'message', type(exc).__name__)}",
                             code=getattr(exc, "code", "PLAN_FAILED"),
                             pause=timedelta(minutes=5))
        return "stop"
    await record_success(db)
    return "created"


async def run_cycle(base: Settings | None = None, *, maker: Any = None, redis: Any = None,
                    llm: LLMProvider | None = None, force: bool = False,
                    storage: Any = None) -> CycleResult:
    """One autopilot cycle. ``maker``/``redis``/``llm``/``storage`` are injectable for tests."""
    base = base or get_settings()
    redis = redis if redis is not None else get_redis()
    maker = maker or get_async_sessionmaker()
    result = CycleResult()
    try:
        async with redis_lock(redis, "autopilot:tick", 1800):
            async with maker() as db:
                settings = await effective_settings(db, base)
                if await redis.set("autopilot:insights", "1", nx=True, ex=3600):
                    try:
                        result.insights = await analytics.collect_insights(db, settings)
                    except Exception:  # analytics must never stop publishing
                        log.exception("insights collection failed")
                        await db.rollback()
                cfg = config_from(settings)
                if not await llm_limit.active(redis) and \
                        await redis.set("autopilot:learn", "1", nx=True, ex=3600):
                    await _learn(db, settings, cfg, redis, llm)
                await _cycle(db, settings, cfg, redis, llm, force, storage, result)
    except LockNotAcquired:
        result.skipped = "busy"
        if force:
            raise
    return result


async def _learn(db: AsyncSession, settings: Settings, cfg: AutopilotConfig, redis: Any,
                 llm: LLMProvider | None) -> None:
    """Analyse settled posts and refresh the profile strategy. Never stops publishing."""
    from app.services import learning

    try:
        accounts = list((await db.execute(select(InstagramAccount).where(
            InstagramAccount.status == "connected"))).scalars().all())
        if not accounts:
            return
        if llm is None:
            from app.integrations.llm.registry import get_llm

            llm = get_llm(settings)

        async def niche_for(acc: InstagramAccount) -> str:
            return await _niche(db, settings, cfg, acc, redis)

        res = await learning.run_learning(db, settings, llm, redis, accounts,
                                          niche_for=niche_for, language=cfg.language)
        if res["analysed"] or res["strategies"]:
            await _log(db, "agent_learned",
                       f"Agent o'rgandi: {res['analysed']} ta post tahlil qilindi"
                       + (", profil strategiyasi yangilandi" if res["strategies"] else ""))
    except ProviderNotConnected:
        await redis.delete("autopilot:learn")
    except LLMLimitError as exc:
        await db.rollback()
        await llm_limit.note(redis, exc)
    except Exception:
        log.exception("learning step failed")
        await db.rollback()


async def _cycle(db: AsyncSession, settings: Settings, cfg: AutopilotConfig, redis: Any,
                 llm: LLMProvider | None, force: bool, storage: Any, result: CycleResult) -> None:
    now = now_utc()
    state = await load_state(db)
    if await publish_failures_24h(db, state, now) >= PUBLISH_FAILS_TO_STOP:
        result.skipped = "publish_failures"
        if await redis.set("autopilot:warn:publish", "1", nx=True, ex=6 * 3600):
            await _log(db, "autopilot_stopped",
                       "Avtopilot to'xtatildi: 24 soatda 3 ta joylash xatosi. Sababini "
                       "Postlar bo'limida ko'ring va Avtopilot sahifasida «Davom ettirish»ni "
                       "bosing.", level="error")
        return
    accounts = (await db.execute(select(InstagramAccount).where(
        InstagramAccount.status == "connected").order_by(InstagramAccount.created_at))
    ).scalars().all()
    if not accounts:
        result.skipped = "no_account"
        return
    limited = await llm_limit.active(redis)
    if limited:
        result.skipped = "llm_limit"  # Claude's limit is used up: wait for the reset quietly
        return
    paused = _dt(state.get("paused_until"))
    if paused and paused > now and not force:
        result.skipped = "paused"  # after a failure: no retry storm, owner's tasks included
        return
    # 1) tasks the owner ordered (commands / plans) run even when the autopilot is off
    for account in accounts:
        status = await _plan_task(db, settings, cfg, account, redis, llm, now, storage)
        if status == "created":
            result.created += 1
            return
        if status == "stop":
            return
    if not cfg.enabled:
        result.skipped = "disabled"
        return
    if cfg.caps["reel"] and mr.ffmpeg_path() is None:
        # no FFmpeg on this server: plan without Reels so posts and Stories still go out
        cfg = dataclasses.replace(cfg, caps={**cfg.caps, "reel": 0})
        if await redis.set("autopilot:warn:ffmpeg", "1", nx=True, ex=24 * 3600):
            await _log(db, "autopilot_reels_unavailable",
                       "Serverda FFmpeg yo'q — Reels o'tkazib yuboriladi", level="warning")
    for account in accounts:
        if await pending_item(db, account.id) is not None:
            continue
        if await _has_plan_today(db, cfg, account.id, now):
            result.skipped = result.skipped or "plan_day"  # the owner's plan rules this day
            continue
        slot = plan_next(cfg, now, done_today=await done_today(db, cfg, account.id, now),
                         last_feed_at=await _last_at(db, cfg, account.id, FEED_FORMATS, now),
                         last_story_at=await _last_at(db, cfg, account.id, ("story",), now),
                         force=force)
        if slot is None:
            result.skipped = result.skipped or "plan_complete"
            continue
        if slot.when - now > PREPARE_AHEAD and not force:
            result.skipped = result.skipped or "waiting_for_slot"
            continue
        niche = await _niche(db, settings, cfg, account, redis)
        if not niche:
            if await redis.set("autopilot:warn:niche", "1", nx=True, ex=6 * 3600):
                await _log(db, "autopilot_needs_niche",
                           "Avtopilot kutmoqda: Avtopilot sahifasida akkaunt mavzusini kiriting "
                           "(yoki Instagram profil bio'sini to'ldiring).", level="warning")
            result.skipped = "no_niche"
            continue
        try:
            if llm is None:
                from app.integrations.llm.registry import get_llm

                llm = get_llm(settings)
        except ProviderNotConnected as exc:
            await record_failure(db, exc.message, code=exc.code, pause=timedelta(hours=1))
            result.skipped = "no_llm"
            return
        from app.services import learning

        perf_data = await analytics.performance(db, account.id)
        perf = analytics.performance_prompt(perf_data)
        learned = await learning.learning_context(redis, account.id, perf_data)
        if learned:
            perf = f"{perf}\n\n{learned}" if perf else learned
        try:
            cand = await make_candidate(
                llm, settings, cfg, niche=niche, fmt=slot.format,
                recent=await recent_topics(db, account.id), perf=perf,
                today=now.astimezone(ZoneInfo(cfg.tz)).date())
            await queue_candidate(db, settings, account, cand, slot.when, storage=storage)
        except LLMLimitError as exc:
            await db.rollback()
            until = await llm_limit.note(redis, exc, now)
            await record_failure(db, exc.message, code=exc.code, pause=until - now)
            return
        except AppError as exc:
            await db.rollback()
            await record_failure(db, f"{FORMAT_UZ[slot.format]} yaratilmadi — {exc.message}",
                                 code=exc.code)
            return
        except Exception as exc:  # never crash the loop; keep the reason visible
            log.exception("autopilot generation crashed")
            await db.rollback()
            await record_failure(db, f"{FORMAT_UZ[slot.format]} yaratilmadi ({type(exc).__name__})")
            return
        await record_success(db)
        result.created += 1
        return  # one item per cycle keeps AI usage and load predictable


async def autopilot_loop(stop: asyncio.Event) -> None:
    interval = get_settings().autopilot_interval_seconds
    log.info("autopilot loop started (every %ss)", interval)
    await asyncio.sleep(5)  # let the API finish starting
    while not stop.is_set():
        try:
            res = await run_cycle()
            if res.created or res.insights:
                log.info("autopilot cycle", extra={"stats": {"created": res.created,
                                                             "insights": res.insights}})
        except Exception:
            log.exception("autopilot cycle failed")
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=interval)
    log.info("autopilot loop stopped")


# ------------------------------------------------------------------ status for the UI
async def status(db: AsyncSession, settings: Settings, redis: Any = None) -> dict[str, Any]:
    from app.integrations.llm.registry import provider_statuses

    cfg = config_from(settings)
    now = now_utc()
    state = await load_state(db)
    accounts = (await db.execute(select(InstagramAccount).where(
        InstagramAccount.status != "disconnected").order_by(InstagramAccount.created_at))
    ).scalars().all()
    acc = accounts[0] if accounts else None
    today = await done_today(db, cfg, acc.id, now) if acc else {}
    llm_ready = any(s.connected for s in provider_statuses(settings))
    pf = await publish_failures_24h(db, state, now)
    paused = _dt(state.get("paused_until"))
    if not cfg.enabled:
        mode = "off"
    elif pf >= PUBLISH_FAILS_TO_STOP:
        mode = "stopped"
    elif paused and paused > now:
        mode = "paused"
    elif acc is not None and acc.status == "reauth_required":
        mode = "reauth"
    elif not llm_ready or acc is None:
        mode = "waiting"
    else:
        mode = "on"
    nxt = None
    if acc is not None and cfg.enabled:
        slot = plan_next(cfg, now, done_today=today,
                         last_feed_at=await _last_at(db, cfg, acc.id, FEED_FORMATS, now),
                         last_story_at=await _last_at(db, cfg, acc.id, ("story",), now))
        if slot:
            nxt = {"format": slot.format, "at": slot.when.isoformat()}
    return {
        "enabled": cfg.enabled, "mode": mode, "llm_ready": llm_ready,
        "reels_ready": mr.ffmpeg_path() is not None, "account": acc.username if acc else None,
        "niche_set": bool(cfg.niche),
        "today": {f: {"done": today.get(f, 0), "cap": cfg.caps[f]} for f in FORMATS},
        "window": f"{cfg.window_start:%H:%M}-{cfg.window_end:%H:%M}",
        "min_quality": cfg.min_quality, "next": nxt,
        "llm_limit": await llm_limit.active(redis) if redis is not None else None,
        "paused_until": _iso(paused) if paused and paused > now else None,
        "failures": int(state.get("failures", 0)), "publish_failures_24h": pf,
        "last_error": state.get("last_error"), "last_error_at": state.get("last_error_at"),
        "last_success_at": state.get("last_success_at"),
        "performance": await analytics.performance(db, acc.id if acc else None),
        "ai_media": await _ai_status(db, settings, acc, cfg.tz),
        "strategy": await _strategy_status(acc, redis),
    }


async def first_account(db: AsyncSession) -> InstagramAccount | None:
    return (await db.execute(select(InstagramAccount).where(
        InstagramAccount.status == "connected").order_by(InstagramAccount.created_at).limit(1))
    ).scalars().first()


async def _strategy_status(acc: InstagramAccount | None, redis: Any) -> dict[str, Any] | None:
    from app.services import learning

    if acc is None:
        return None
    try:
        return await learning.get_strategy(redis if redis is not None else get_redis(), acc.id)
    except Exception:  # status must render even when Redis is down
        return None


async def _ai_status(db: AsyncSession, settings: Settings, acc: InstagramAccount | None,
                     tz: str) -> dict[str, Any]:
    from app.integrations import media_ai

    used = await _ai_used_today(db, acc.id, tz) if acc else {}
    last = None
    if acc:
        item = (await db.execute(select(ContentItem).where(
            ContentItem.instagram_account_id == acc.id, ContentItem.qc_report.isnot(None))
            .order_by(ContentItem.created_at.desc()).limit(1))).scalars().first()
        last = (item.qc_report or {}).get("media_error") if item else None
    return {"on": str(settings.ai_media) == "on",
            "image_provider": media_ai.image_provider(settings),
            "video_ready": media_ai.video_ready(settings),
            "video_provider": media_ai.video_provider(settings),
            "images": {"done": used.get("generated_image", 0),
                       "cap": int(settings.ai_images_per_day)},
            "videos": {"done": used.get("generated_video", 0),
                       "cap": int(settings.ai_videos_per_day)},
            "last_error": last}


__all__ = ["AutopilotConfig", "Slot", "autopilot_loop", "config_from", "is_duplicate",
           "plan_next", "quality_score", "resume", "run_cycle", "status"]
