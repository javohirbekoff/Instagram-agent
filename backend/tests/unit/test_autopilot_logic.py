"""Autopilot planning, limits, quality gate and backoff (pure functions, no DB/network)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.config import Settings
from app.services import autopilot as ap
from app.services.content_generation import GeneratedPost, PostBrief, PostDraft, QCIssue

TASHKENT_OFFSET = timedelta(hours=5)


def _cfg(**kw) -> ap.AutopilotConfig:  # type: ignore[no-untyped-def]
    return ap.config_from(Settings(_env_file=None, **kw))  # type: ignore[call-arg]


def _at(h: int, m: int = 0) -> datetime:
    """Tashkent wall-clock time on a fixed day, as UTC."""
    return datetime(2026, 12, 11, h, m, tzinfo=UTC) - TASHKENT_OFFSET


def test_defaults_are_safe_and_on() -> None:
    cfg = _cfg()
    assert cfg.enabled
    assert cfg.caps == {"image_post": 1, "reel": 1, "story": 1}
    assert cfg.min_quality == 70 and cfg.min_gap == timedelta(hours=3)


def test_hard_limits_clamp_whatever_is_entered() -> None:
    s = Settings(_env_file=None).model_copy(update={  # type: ignore[call-arg]
        "autopilot_posts_per_day": 50, "autopilot_reels_per_day": "9",
        "autopilot_stories_per_day": -3, "autopilot_min_gap_minutes": 1,
        "autopilot_min_quality": 5, "autopilot_window": "22:00-08:00"})
    cfg = ap.config_from(s)
    assert cfg.caps == {"image_post": 3, "reel": 2, "story": 0}
    assert cfg.min_gap == timedelta(minutes=60) and cfg.min_quality == 40
    assert (cfg.window_start.hour, cfg.window_end.hour) == (9, 21)  # invalid window -> default


def test_off_switch() -> None:
    assert not _cfg(autopilot_enabled="off").enabled


def test_nothing_outside_window() -> None:
    cfg = _cfg()
    early = ap.plan_next(cfg, _at(6), done_today={}, last_feed_at=None, last_story_at=None)
    assert early is not None and early.when == _at(9)  # waits for the window to open
    assert ap.plan_next(cfg, _at(21, 30), done_today={}, last_feed_at=None,
                        last_story_at=None) is None


def test_daily_caps_respected() -> None:
    cfg = _cfg()
    full = {"image_post": 1, "reel": 1, "story": 2}
    assert ap.plan_next(cfg, _at(12), done_today=full, last_feed_at=None,
                        last_story_at=None) is None
    assert ap.plan_next(cfg, _at(12), done_today=full, last_feed_at=None, last_story_at=None,
                        force=True) is None  # "run now" never exceeds the daily limit


def test_format_rotation_and_gap() -> None:
    cfg = _cfg()
    first = ap.plan_next(cfg, _at(10), done_today={}, last_feed_at=None, last_story_at=None)
    assert first is not None and first.format == "image_post"
    assert first.when == _at(10) + ap.LEAD
    # after a post: the Reel must wait for the feed gap (12 h window / 2 feed items = 6 h)
    nxt = ap.plan_next(cfg, _at(10, 30), done_today={"image_post": 1},
                       last_feed_at=_at(10, 10), last_story_at=None)
    assert nxt is not None and nxt.format == "reel" and nxt.when == _at(16, 10)


def test_story_fits_when_feed_is_blocked() -> None:
    cfg = _cfg()
    slot = ap.plan_next(cfg, _at(19), done_today={"image_post": 1, "reel": 0, "story": 0},
                        last_feed_at=_at(18), last_story_at=None)
    assert slot is not None and slot.format == "story"


def test_duplicate_topics_detected() -> None:
    recent = ["IELTS uchun so'z yodlashning 3 ta usuli"]
    assert ap.is_duplicate("IELTS uchun so'z yodlashning eng yaxshi usuli", recent)
    assert not ap.is_duplicate("Speaking bo'limida pauza qilmaslik", recent)


def test_backoff_grows_and_caps() -> None:
    assert [ap.backoff_for(n) for n in (1, 2, 3, 4, 9)] == [
        timedelta(minutes=15), timedelta(hours=1), timedelta(hours=4), timedelta(hours=24),
        timedelta(hours=24)]


def _gen(hook_score: int, warnings: int = 0, hashtags: list[str] | None = None,
         caption: str = "Hook line here and more text for the caption.") -> GeneratedPost:
    draft = PostDraft(hook_text="Hook line here", caption=caption,
                      hashtags=hashtags or ["#a", "#b"], cta="Saqlang", key_points=["xx1", "yy22"])
    return GeneratedPost(
        brief=PostBrief(topic="topic"), top_hooks=[{"score": hook_score}], selected_hook_key="k",
        draft=draft, qc_passed=True,
        qc_issues=[QCIssue(code="W", message="w", severity="warning")] * warnings,
        provider="fake", model="m", input_tokens=0, output_tokens=0)


def test_quality_score_combines_hook_review_and_warnings() -> None:
    assert ap.quality_score(_gen(80), ap.ReviewOut(score=90, publishable=True)) == 86
    assert ap.quality_score(_gen(80, warnings=2), ap.ReviewOut(score=90, publishable=True)) == 80


def test_caption_hashtags_not_duplicated() -> None:
    cap, tags = ap.assemble_caption(_gen(80, hashtags=["#a", "#b", "#a"],
                                         caption="Hook line here text and more #a"))
    assert cap.endswith("\n\n#b") and cap.count("#a") == 1
    assert tags == ["#a", "#b"]


def test_best_hours_groups_by_local_hour_and_ignores_unmeasured():
    from app.services.analytics import best_hours

    posts = [
        {"published_at": "2026-12-01T14:05:00+00:00", "engagement_rate": 8.0},  # 19:05 Tashkent
        {"published_at": "2026-12-02T14:40:00+00:00", "engagement_rate": 6.0},  # 19:40
        {"published_at": "2026-12-03T07:00:00+00:00", "engagement_rate": 3.0},  # 12:00
        {"published_at": "2026-12-04T07:00:00+00:00", "engagement_rate": None},
    ]
    rows = best_hours(posts, "Asia/Tashkent")
    assert rows[0] == {"hour": 19, "posts": 2, "avg_engagement_rate": 7.0}
    assert rows[1] == {"hour": 12, "posts": 1, "avg_engagement_rate": 3.0}
    assert len(rows) == 2
