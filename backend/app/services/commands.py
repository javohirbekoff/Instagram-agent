"""Natural-language commands: "make a 30-day plan from this", "post a Reel and a Story today at
12:00 for my audience", "show me the stats", "stop the autopilot"...

Flow: the AI turns the command into a validated ``CommandParse`` (tasks with exact local
times, optional settings changes and a stats request); we enforce the hard safety limits,
store the plan (``daily_plans``) and its tasks (``content_items`` with status ``pending`` and
subtype ``plan``). The autopilot writes, designs and queues every task shortly before its
time; the scheduler publishes it. A stats request is answered from real Instagram numbers
plus an AI analysis written on top of them (the AI never invents numbers).

Commands run in the background (the AI needs 1–5 minutes); the website polls the job.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ValidationFailed
from app.core.timeutil import now_utc
from app.integrations.llm.base import LLMLimitError, LLMProvider
from app.integrations.llm.structured import generate_structured
from app.models import ActivityLog, ContentItem, DailyPlan, InstagramAccount, ScheduledPost
from app.services import analytics, llm_limit
from app.services.autopilot import FORMAT_UZ, HARD_CAPS, config_from, load_state
from app.services.content_generation import SYSTEM_BASE
from app.services.runtime_settings import save_values

log = logging.getLogger("app.commands")

MAX_TASKS = 120
MAX_DAYS_AHEAD = 90
SETTING_KEYS = ("autopilot_niche", "autopilot_audience", "autopilot_language",
                "autopilot_brand_voice", "autopilot_cta", "autopilot_banned_topics",
                "autopilot_posts_per_day", "autopilot_reels_per_day",
                "autopilot_stories_per_day", "autopilot_window", "replies_comments",
                "replies_dms", "replies_per_hour")
JOB_TTL = 24 * 3600


class TaskSpec(BaseModel):
    format: Literal["image_post", "reel", "story"]
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="local date YYYY-MM-DD")
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$", description="local time HH:MM")
    topic: str = Field(min_length=3, max_length=300)
    notes: str | None = Field(default=None, max_length=500)


class SettingChange(BaseModel):
    key: Literal[SETTING_KEYS]  # type: ignore[valid-type]
    value: str = Field(max_length=500)


class CommandParse(BaseModel):
    summary: str = Field(min_length=3, max_length=3000,
                         description="Uzbek: what you understood, your analysis, what will happen")
    tasks: list[TaskSpec] = Field(default_factory=list, max_length=MAX_TASKS)
    report_days: Annotated[int, Field(ge=1, le=90)] | None = None
    autopilot: Literal["on", "off"] | None = None
    settings: list[SettingChange] = Field(default_factory=list, max_length=10)
    questions: list[str] = Field(default_factory=list, max_length=5)


class ReportText(BaseModel):
    analysis: str = Field(min_length=10, max_length=4000)
    recommendations: list[Annotated[str, Field(max_length=400)]] = Field(
        default_factory=list, max_length=8)


def parse_prompt(command: str, *, now_local: datetime, cfg_text: str,
                 state_text: str = "") -> str:
    return (
        f"NOW (Asia/Tashkent): {now_local:%Y-%m-%d %H:%M} ({now_local:%A})\n"
        f"CURRENT AUTOPILOT SETTINGS:\n{cfg_text}\n\n"
        f"REAL STATE FROM THE DATABASE (the only source of truth about what happened):\n"
        f"{state_text or '(not available)'}\n\n"
        "You are the Instagram agent's command interpreter. The account owner wrote the command "
        "below (usually in Uzbek). Turn it into actions:\n"
        "- tasks: every piece of content to publish, with exact LOCAL date and time. Formats: "
        "image_post (feed post), reel (short video), story. 'bugun' = today, 'ertaga' = "
        "tomorrow. For a multi-day plan (e.g. 30 days) create one task per item per day. If the "
        "owner gives no time, pick good times between 09:00 and 21:00 and spread them out. If "
        "they give no topic, choose distinct, useful topics for the account's audience.\n"
        f"- Hard limits per day: posts {HARD_CAPS['image_post']}, reels {HARD_CAPS['reel']}, "
        f"stories {HARD_CAPS['story']}; at most {MAX_DAYS_AHEAD} days ahead, "
        f"{MAX_TASKS} tasks in total. Never plan beyond them; say so in the summary.\n"
        "- report_days: if they ask for statistics/analysis/results, the period in days.\n"
        "- autopilot: 'on'/'off' only if they ask to start/stop the autonomous mode.\n"
        "- settings: only if they clearly change niche, audience, language, voice, CTA, banned "
        "topics, daily counts or the publishing window, or turn auto-replies on/off "
        "(replies_comments / replies_dms = 'on'|'off', replies_per_hour = 0-60).\n"
        "- summary (in Uzbek, simple words): first one sentence 'Tushundim: ...' restating "
        "exactly what the owner asked (dates, times, counts, formats, topics). Then a short "
        "analysis and what will happen. If the owner asks a question (why a post did not go "
        "out, what is planned, what was published, why something failed), answer it ONLY from "
        "REAL STATE above, quoting the times and error texts found there; if REAL STATE does "
        "not contain the answer, say plainly that you do not know.\n"
        "- questions: only if something essential is ambiguous (still plan the rest).\n"
        "STRICT RULES: follow the command literally — the exact number of items, formats, "
        "dates and times the owner gave; do not add extra tasks, days or formats they did not "
        "ask for, and do not drop any they asked for. Never claim that something was "
        "published, scheduled, changed or fixed unless it is in REAL STATE or in your own "
        "tasks/settings output. Never invent numbers, statistics, facts, prices or "
        "promotions. Do not promise things the agent cannot do.\n\n"
        f"COMMAND:\n{command}"
    )


def report_prompt(stats: dict[str, Any], days: int, command: str) -> str:
    return (
        f"The owner asked: {command}\n\nReal Instagram numbers for the last {days} days "
        f"(JSON; null = not available):\n{json.dumps(stats, ensure_ascii=False)[:12000]}\n\n"
        "Write the analysis in Uzbek (simple words): what is working, what is not, which "
        "formats/topics/hours perform best, and concrete recommendations. Use ONLY these "
        "numbers; if data is missing, say so instead of guessing."
    )


async def state_text(db: AsyncSession, settings: Settings, redis: Any, now: datetime) -> str:
    """Facts the command AI may rely on: account, autopilot state, plan, recent posts."""
    tz = ZoneInfo(settings.timezone or "Asia/Tashkent")

    def t(dt: datetime | None) -> str:
        return f"{dt.astimezone(tz):%Y-%m-%d %H:%M}" if dt else "-"

    lines: list[str] = []
    acc = (await db.execute(select(InstagramAccount).where(
        InstagramAccount.status != "disconnected").order_by(InstagramAccount.created_at))
    ).scalars().first()
    lines.append(f"Instagram: @{acc.username} ({acc.status})" if acc else
                 "Instagram: no account connected")
    state = await load_state(db)
    if state.get("paused_until"):
        lines.append(f"Autopilot paused until (UTC): {state['paused_until']}")
    if state.get("last_error"):
        lines.append(f"Autopilot last error ({state.get('last_error_at')}): {state['last_error']}")
    limited = await llm_limit.active(redis) if redis is not None else None
    if limited:
        lines.append(f"Claude limit: {limited.get('message')}")
    plan = (await db.execute(select(ContentItem).where(
        ContentItem.subtype == "plan", ContentItem.status == "pending")
        .order_by(ContentItem.planned_publish_at).limit(15))).scalars().all()
    lines.append("Pending plan tasks (local time): " + ("none" if not plan else ""))
    lines += [f"  - {t(i.planned_publish_at)} {i.format}: {i.topic[:90]}" for i in plan]
    rows = (await db.execute(
        select(ContentItem, ScheduledPost)
        .outerjoin(ScheduledPost, ScheduledPost.content_item_id == ContentItem.id)
        .where(ContentItem.status != "pending")
        .order_by(func.coalesce(ContentItem.updated_at, ContentItem.created_at).desc())
        .limit(12))).all()
    lines.append("Latest content (newest first): " + ("none" if not rows else ""))
    for item, sp in rows:
        err = (item.qc_report or {}).get("error") or \
            ((sp.last_error or {}).get("message") if sp is not None else None)
        when = sp.scheduled_at if sp is not None else item.planned_publish_at
        status = f"{item.status}/{sp.status}" if sp is not None else item.status
        lines.append(f"  - {t(when)} {item.format} [{status}] {item.topic[:80]}"
                     + (f" — error: {str(err)[:160]}" if err else ""))
    return "\n".join(lines)[:6000]


def facts_done(result: dict[str, Any], tz: ZoneInfo) -> list[str]:
    """What the server really did, written by code (not by the AI)."""
    out: list[str] = []
    tasks = result.get("tasks") or []
    if tasks:
        by_fmt: dict[str, int] = {}
        for task in tasks:
            by_fmt[task["format"]] = by_fmt.get(task["format"], 0) + 1
        what = ", ".join(f"{n} ta {FORMAT_UZ.get(f, f)}" for f, n in by_fmt.items())
        first = datetime.fromisoformat(tasks[0]["at"]).astimezone(tz)
        last = datetime.fromisoformat(tasks[-1]["at"]).astimezone(tz)
        out.append(f"Rejaga qo'shildi: {what} ({first:%d.%m %H:%M}"
                   + (f" — {last:%d.%m %H:%M}" if len(tasks) > 1 else "") + ")")
    if result.get("settings"):
        out.append("Sozlamalar o'zgardi: " + ", ".join(result["settings"]))
    if result.get("report"):
        out.append(f"Statistika tahlili tayyorlandi (oxirgi {result['report']['days']} kun)")
    if not out:
        out.append("Hech narsa o'zgarmadi: yangi vazifa yoki sozlama qo'shilmadi")
    return out


def _cfg_text(settings: Settings) -> str:
    c = config_from(settings)
    return (f"niche={c.niche or '(from bio)'}; audience={c.audience or '-'}; "
            f"language={c.language}; per day: posts {c.caps['image_post']}, reels "
            f"{c.caps['reel']}, stories {c.caps['story']}; window {c.window_start:%H:%M}-"
            f"{c.window_end:%H:%M}; autopilot={'on' if c.enabled else 'off'}")


async def _account(db: AsyncSession) -> InstagramAccount:
    acc = (await db.execute(select(InstagramAccount).where(
        InstagramAccount.status == "connected").order_by(InstagramAccount.created_at))
    ).scalars().first()
    if acc is None:
        raise ValidationFailed("Avval Instagram akkaunt ulang")
    return acc


async def _day_counts(db: AsyncSession, account_id: uuid.UUID, day: date, tz: str
                      ) -> dict[str, int]:
    start = datetime.combine(day, time(0, 0), ZoneInfo(tz))
    rows = (await db.execute(
        select(ContentItem.format, func.count())
        .where(ContentItem.instagram_account_id == account_id,
               ContentItem.status.not_in(("cancelled", "failed")),
               ContentItem.planned_publish_at >= start,
               ContentItem.planned_publish_at < start + timedelta(days=1))
        .group_by(ContentItem.format))).all()
    return {f: int(n) for f, n in rows}


async def create_tasks(db: AsyncSession, settings: Settings, account: InstagramAccount,
                       plan: DailyPlan, tasks: list[TaskSpec], now: datetime
                       ) -> tuple[list[dict[str, Any]], list[str]]:
    """Validate times and limits, then store the tasks. Returns (created, notes)."""
    tz = ZoneInfo(settings.timezone or "Asia/Tashkent")
    created: list[dict[str, Any]] = []
    notes: list[str] = []
    counts: dict[date, dict[str, int]] = {}
    for t in sorted(tasks, key=lambda x: (x.date, x.time)):
        try:
            local = datetime.combine(date.fromisoformat(t.date), time.fromisoformat(t.time), tz)
        except ValueError:
            notes.append(f"Noto'g'ri sana/vaqt: {t.date} {t.time}")
            continue
        when = local.astimezone(now.tzinfo)
        if when < now - timedelta(minutes=1):
            if local.date() == now.astimezone(tz).date():
                when = now + timedelta(minutes=15)  # "today at 12:00" asked at 12:10
                notes.append(f"{t.time} o'tib ketgan — {FORMAT_UZ[t.format]} "
                             f"{when.astimezone(tz):%H:%M} da joylanadi")
            else:
                notes.append(f"O'tgan sana o'tkazib yuborildi: {t.date} {t.time}")
                continue
        if when > now + timedelta(days=MAX_DAYS_AHEAD):
            notes.append(f"{MAX_DAYS_AHEAD} kundan uzoq: {t.date} o'tkazib yuborildi")
            continue
        day = when.astimezone(tz).date()
        if day not in counts:
            counts[day] = await _day_counts(db, account.id, day, str(tz))
        if counts[day].get(t.format, 0) >= HARD_CAPS[t.format]:
            notes.append(f"{day:%d.%m}: kunlik {FORMAT_UZ[t.format]} chegarasi "
                         f"({HARD_CAPS[t.format]}) — ortiqchasi qo'shilmadi")
            continue
        counts[day][t.format] = counts[day].get(t.format, 0) + 1
        item = ContentItem(instagram_account_id=account.id, daily_plan_id=plan.id,
                           format=t.format, subtype="plan", topic=t.topic[:500],
                           goal=(t.notes or None), language=config_from(settings).language,
                           status="pending", auto_publish_allowed=True, planned_publish_at=when)
        db.add(item)
        await db.flush()
        created.append({"id": str(item.id), "format": t.format, "topic": t.topic,
                        "at": when.isoformat()})
    return created, notes


async def stats_for(db: AsyncSession, settings: Settings, days: int, redis: Any = None
                    ) -> dict[str, Any]:
    ov = await analytics.account_overview(db, settings, days=days, redis=redis)
    perf = ov["performance"]
    return {
        "account": ov.get("account"), "insights": ov.get("insights"),
        "formats": perf.get("formats"), "top_posts": perf.get("top"),
        "weak_posts": perf.get("bottom"), "best_hours": ov.get("best_hours", [])[:5],
        "posts": [{k: p[k] for k in ("format", "topic", "published_at", "reach", "likes",
                                     "comments", "saved", "shares", "engagement_rate")}
                  for p in perf.get("posts", [])[:30]],
        "errors": ov.get("errors"),
    }


async def run_command(db: AsyncSession, settings: Settings, llm: LLMProvider, command: str,
                      user_id: uuid.UUID | None, *, redis: Any = None,
                      now: datetime | None = None) -> dict[str, Any]:
    command = command.strip()
    if not 3 <= len(command) <= 8000:
        raise ValidationFailed("Buyruq 3–8000 belgi bo'lishi kerak")
    now = now or now_utc()
    tz = settings.timezone or "Asia/Tashkent"
    try:
        facts = await state_text(db, settings, redis, now)
    except Exception:  # the command must still work without the extra context
        log.exception("command state context failed")
        await db.rollback()
        facts = ""
    parsed = (await generate_structured(
        llm, schema=CommandParse,
        system="You execute the owner's Instagram commands precisely and literally. "
               + SYSTEM_BASE,
        user=parse_prompt(command, now_local=now.astimezone(ZoneInfo(tz)),
                          cfg_text=_cfg_text(settings), state_text=facts),
        max_tokens=16000, max_retries=settings.ai_max_retries)).value
    result: dict[str, Any] = {"summary": parsed.summary, "questions": parsed.questions,
                              "tasks": [], "notes": [], "report": None, "settings": []}

    changes: dict[str, str | None] = {c.key: c.value for c in parsed.settings}
    if parsed.autopilot:
        changes["autopilot_enabled"] = parsed.autopilot
    if changes:
        try:
            result["settings"] = await save_values(db, settings, changes, user_id)
            await db.commit()
        except AppError as exc:
            await db.rollback()
            result["notes"].append(f"Sozlama o'zgarmadi: {exc.message}")

    if parsed.tasks:
        account = await _account(db)
        plan = DailyPlan(instagram_account_id=account.id,
                         plan_date=now.astimezone(ZoneInfo(tz)).date(), raw_prompt=command,
                         parsed=parsed.model_dump(), status="scheduled",
                         created_by_user_id=user_id)
        db.add(plan)
        await db.flush()
        created, notes = await create_tasks(db, settings, account, plan, parsed.tasks, now)
        result["tasks"], result["notes"] = created, result["notes"] + notes
        result["plan_id"] = str(plan.id)
        if not created:
            plan.status = "cancelled"
        await db.commit()

    if parsed.report_days:
        stats = await stats_for(db, settings, parsed.report_days, redis)
        report = (await generate_structured(
            llm, schema=ReportText, system="You are a careful Instagram analyst. " + SYSTEM_BASE,
            user=report_prompt(stats, parsed.report_days, command), max_tokens=4000,
            max_retries=settings.ai_max_retries)).value
        result["report"] = {"days": parsed.report_days, "stats": stats,
                            "analysis": report.analysis,
                            "recommendations": report.recommendations}

    result["done"] = facts_done(result, ZoneInfo(tz))
    db.add(ActivityLog(
        actor_type="agent", actor_id=str(user_id) if user_id else None, action="command_done",
        entity_type="daily_plan", entity_id=result.get("plan_id"), level="info",
        message=(f"Buyruq bajarildi: {len(result['tasks'])} ta vazifa rejalashtirildi"
                 + (", statistika tayyorlandi" if result["report"] else "")
                 + (", sozlamalar yangilandi" if result["settings"] else "")),
        data={"tasks": len(result["tasks"])}))
    await db.commit()
    return result


# ---------------------------------------------------------------- background jobs
_JOBS: set[asyncio.Task[Any]] = set()


def _key(job_id: str) -> str:
    return f"command:job:{job_id}"


async def start_job(redis: Any, command: str, user_id: uuid.UUID, *, maker: Any = None,
                    base: Settings | None = None, llm: LLMProvider | None = None) -> str:
    job_id = uuid.uuid4().hex
    await redis.set(_key(job_id), json.dumps({"status": "running", "command": command[:500],
                                              "started_at": now_utc().isoformat()}), ex=JOB_TTL)

    async def _run() -> None:
        from app.core.config import get_settings
        from app.db.session import get_async_sessionmaker
        from app.services.runtime_settings import effective_settings

        payload: dict[str, Any]
        try:
            async with (maker or get_async_sessionmaker())() as db:
                settings = await effective_settings(db, base or get_settings())
                model = llm
                if model is None:
                    from app.integrations.llm.registry import get_llm

                    model = get_llm(settings)
                result = await run_command(db, settings, model, command, user_id, redis=redis)
            payload = {"status": "done", "result": result}
        except LLMLimitError as exc:
            await llm_limit.note(redis, exc)
            payload = {"status": "failed", "error": exc.message}
        except AppError as exc:
            payload = {"status": "failed", "error": exc.message}
        except Exception as exc:  # keep the reason visible, never crash the server
            log.exception("command failed")
            payload = {"status": "failed", "error": f"Kutilmagan xato ({type(exc).__name__})"}
        payload.update(command=command[:500], finished_at=now_utc().isoformat())
        await redis.set(_key(job_id), json.dumps(payload, default=str), ex=JOB_TTL)
        await redis.lpush("command:history", job_id)
        await redis.ltrim("command:history", 0, 19)

    task = asyncio.create_task(_run(), name=f"command-{job_id}")
    _JOBS.add(task)
    task.add_done_callback(_JOBS.discard)
    return job_id


async def get_job(redis: Any, job_id: str) -> dict[str, Any] | None:
    raw = await redis.get(_key(job_id))
    return json.loads(raw) if raw else None


async def history(redis: Any) -> list[dict[str, Any]]:
    out = []
    for jid in await redis.lrange("command:history", 0, 19):
        jid = jid.decode() if isinstance(jid, bytes) else str(jid)
        job = await get_job(redis, jid)
        if job:
            out.append({"id": jid, "status": job["status"], "command": job.get("command"),
                        "finished_at": job.get("finished_at"),
                        "summary": (job.get("result") or {}).get("summary")})
    return out


async def clear_history(redis: Any) -> int:
    """Forget the list of past commands (running commands finish normally)."""
    ids = await redis.lrange("command:history", 0, -1)
    done = 0
    for jid in ids:
        jid = jid.decode() if isinstance(jid, bytes) else str(jid)
        job = await get_job(redis, jid)
        if job and job.get("status") == "running":
            continue
        done += int(await redis.delete(_key(jid)))
    await redis.delete("command:history")
    return done


async def upcoming_plan(db: AsyncSession, limit: int = 60) -> list[dict[str, Any]]:
    rows = (await db.execute(
        select(ContentItem).where(ContentItem.subtype == "plan",
                                  ContentItem.status == "pending")
        .order_by(ContentItem.planned_publish_at).limit(limit))).scalars().all()
    return [{"id": str(i.id), "format": i.format, "topic": i.topic,
             "at": i.planned_publish_at.isoformat() if i.planned_publish_at else None}
            for i in rows]


async def cancel_plan_item(db: AsyncSession, item_id: uuid.UUID) -> None:
    item = await db.get(ContentItem, item_id)
    if item is None or item.subtype != "plan":
        from app.core.errors import NotFound

        raise NotFound("Reja vazifasi topilmadi")
    if item.status != "pending":
        from app.core.errors import Conflict

        raise Conflict("Bu vazifa allaqachon tayyorlangan — Postlar bo'limida bekor qiling")
    item.status = "cancelled"
    await db.commit()


__all__ = ["CommandParse", "TaskSpec", "cancel_plan_item", "create_tasks", "get_job", "history",
           "run_command", "start_job", "stats_for", "upcoming_plan"]
