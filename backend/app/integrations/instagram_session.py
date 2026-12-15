"""Instagram through the owner's own browser session (cookies), via instagrapi.

This is NOT an official Meta API. It drives the same private endpoints the Instagram app uses,
signed in with the owner's ``sessionid`` cookie. It is offered only as an alternative for
owners who cannot use the Graph API; Instagram may ask for a security check ("challenge"),
limit actions or block the account. The dashboard says so before the cookies are uploaded.

``SessionGraph`` mirrors the subset of :class:`app.integrations.meta.graph.MetaGraph` the rest
of the app uses (publishing, comments, Direct, basic numbers), so services do not care which
connection an account has. instagrapi is synchronous: every call runs in a worker thread.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx

from app.integrations.meta.graph import (
    DiscoveredAccount,
    MetaError,
    MetaPermissionError,
    MetaTokenInvalid,
)

SESSION_HOST = "session"
MAX_COOKIE_TEXT = 200_000
_MEDIA_TYPE = {1: "IMAGE", 2: "VIDEO", 8: "CAROUSEL_ALBUM"}
_RELOGIN_HELP = ("Instagram cookies eskirgan yoki Instagram xavfsizlik tekshiruvini so'rayapti. "
                 "Telefoningizda Instagram'ni ochib tekshiruvdan o'ting, so'ng brauzerdan yangi "
                 "cookies olib saytga qayta yuklang.")


class CookieFormatError(ValueError):
    """The uploaded text has no Instagram ``sessionid`` cookie."""


@dataclass(frozen=True, slots=True)
class SessionCookies:
    sessionid: str
    csrftoken: str | None = None
    ds_user_id: str | None = None


# ------------------------------------------------------------------ cookie parsing
def _pairs_from_json(data: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if isinstance(data, dict):
        if isinstance(data.get("cookies"), list | dict):  # {"cookies": [...]} wrappers
            return _pairs_from_json(data["cookies"])
        for k, v in data.items():
            if isinstance(v, str | int):
                out[str(k)] = str(v)
    elif isinstance(data, list):
        for c in data:
            if not isinstance(c, dict):
                continue
            domain = str(c.get("domain") or c.get("host") or "instagram.com")
            name, value = c.get("name"), c.get("value")
            if name and value is not None and "instagram" in domain.lower():
                out[str(name)] = str(value)
    return out


def _pairs_from_netscape(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) >= 7 and "instagram" in parts[0].lower():
            out[parts[5].strip()] = parts[6].strip()
    return out


def _pairs_from_header(text: str) -> dict[str, str]:
    body = text.split(":", 1)[1] if text.lower().startswith("cookie:") else text
    out: dict[str, str] = {}
    for part in body.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip().strip('"')
    return out


def parse_cookies(text: str) -> SessionCookies:
    """Accept a browser-extension JSON export, a Netscape cookies.txt, a ``Cookie:`` header,
    ``name=value; ...`` pairs, or just the ``sessionid`` value."""
    raw = (text or "").strip().lstrip("﻿")
    if not raw:
        raise CookieFormatError("Cookies bo'sh")
    if len(raw) > MAX_COOKIE_TEXT:
        raise CookieFormatError("Cookies fayli juda katta — faqat instagram.com cookies'ini "
                                "eksport qiling")
    pairs: dict[str, str] = {}
    if raw[0] in "[{":
        try:
            pairs = _pairs_from_json(json.loads(raw))
        except json.JSONDecodeError:
            pairs = {}
    if not pairs and "\t" in raw:
        pairs = _pairs_from_netscape(raw)
    if not pairs and "=" in raw:
        pairs = _pairs_from_header(raw)
    if not pairs and "=" not in raw and " " not in raw and "%3A" in raw.upper():
        pairs = {"sessionid": raw}  # only the sessionid value was pasted
    sessionid = unquote(pairs.get("sessionid", "")).strip()
    if not sessionid or ":" not in sessionid or not sessionid.split(":", 1)[0].isdigit():
        raise CookieFormatError(
            "Cookies ichida Instagram 'sessionid' topilmadi. instagram.com sahifasida "
            "akkauntingizga kirgan holda cookies'ni eksport qiling.")
    ds_user_id = pairs.get("ds_user_id") or sessionid.split(":", 1)[0]
    return SessionCookies(sessionid=sessionid, csrftoken=pairs.get("csrftoken") or None,
                          ds_user_id=ds_user_id)


# ------------------------------------------------------------------ errors
def map_error(exc: Exception) -> MetaError:
    """instagrapi exceptions -> the app's Meta errors (the same handling as the Graph API)."""
    if isinstance(exc, MetaError):
        return exc
    name = type(exc).__name__
    detail = str(exc)[:200]
    names = {cls.__name__ for cls in type(exc).__mro__}
    if names & {"LoginRequired", "ChallengeRequired", "ChallengeError", "ClientLoginRequired",
                "ReloginAttemptExceeded", "BadPassword", "TwoFactorRequired",
                "ChallengeUnknownStep", "SelectContactPointRecoveryForm",
                "RecaptchaChallengeForm", "ConsentRequired", "GeoBlockRequired"}:
        return MetaTokenInvalid(f"{_RELOGIN_HELP} ({name})")
    if names & {"ClientUnauthorizedError"} or ("401" in detail and "Unauthorized" in detail):
        return MetaTokenInvalid(f"{_RELOGIN_HELP} (401)")
    if names & {"PleaseWaitFewMinutes", "RateLimitError", "ClientThrottledError"}:
        return MetaError("Instagram vaqtincha cheklov qo'ydi — biroz kutib qayta uriniladi "
                         f"({name})", retryable=True)
    if names & {"FeedbackRequired", "SentryBlock", "ProxyAddressIsBlocked"}:
        return MetaPermissionError(
            "Instagram bu amalni blokladi (spamga o'xshash faollik). Bir necha soat kuting va "
            f"avtomatik javoblar sonini kamaytiring. ({detail or name})")
    if names & {"ClientConnectionError", "ClientRequestTimeout", "ConnectionError",
                "Timeout", "ReadTimeout", "ConnectTimeout"}:
        return MetaError(f"Instagram bilan bog'lanib bo'lmadi ({name})", retryable=True)
    return MetaError(f"Instagram xatosi: {detail or name}")


# ------------------------------------------------------------------ the client
ClientFactory = Callable[[], Any]


def _default_client() -> Any:
    try:
        from instagrapi import Client
    except ImportError as exc:  # pragma: no cover - dependency is in pyproject
        raise MetaError("instagrapi o'rnatilmagan: pip install instagrapi") from exc
    cl = Client()
    cl.delay_range = [1, 3]  # human-like pauses between private-API requests
    return cl


def login_with_cookies(cookies: SessionCookies, *, client_factory: ClientFactory | None = None
                       ) -> tuple[dict[str, Any], DiscoveredAccount]:
    """Sign in with the sessionid; returns (state to store encrypted, the account)."""
    cl = (client_factory or _default_client)()
    try:
        cl.login_by_sessionid(cookies.sessionid)
        if cookies.csrftoken:
            try:
                cl.private.cookies.set("csrftoken", cookies.csrftoken)
            except Exception:  # noqa: S110 — optional, the session works without it
                pass
        pk = str(getattr(cl, "user_id", None) or cookies.ds_user_id or "")
        user = cl.user_info_v1(pk)
    except AssertionError as exc:
        raise MetaTokenInvalid("Cookies ichidagi sessionid noto'g'ri") from exc
    except Exception as exc:
        raise map_error(exc) from exc
    acc = DiscoveredAccount(str(user.pk), str(user.username), user.full_name or None,
                            str(user.profile_pic_url) if user.profile_pic_url else None,
                            SESSION_HOST)  # type: ignore[arg-type]
    state = {"v": 1, "settings": cl.get_settings(), "user_id": acc.ig_user_id,
             "username": acc.username}
    return state, acc


def _iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _fill_days(lo: datetime, hi: datetime, values: dict[str, float]) -> list[tuple[str, float]]:
    """One point per day of the window (missing days are 0), oldest first."""
    out: list[tuple[str, float]] = []
    day = lo.date()
    while day <= hi.date():
        out.append((day.isoformat(), float(values.get(day.isoformat(), 0.0))))
        day = day.fromordinal(day.toordinal() + 1)
    return out


def _num(v: Any) -> float | None:
    """A metric value: a number, or {"value": n} / {"count": n}, or a dict of such parts."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int | float):
        return float(v)
    if isinstance(v, str) and v.strip().isdigit():
        return float(v)
    if isinstance(v, dict):
        for k in ("value", "count", "total", "total_count"):
            if k in v:
                n = _num(v[k])
                if n is not None:
                    return n
        parts = [_num(x) for x in v.values() if isinstance(x, dict)]
        parts = [x for x in parts if x is not None]
        if parts:
            return float(sum(parts))
    return None


# Instagram's private names -> the names the dashboard uses (same as the Graph API)
_MEDIA_KEYS = {
    "reach_count": "reach", "reach": "reach",
    "impression_count": "impressions", "impressions": "impressions",
    "view_count": "views", "views": "views", "video_view_count": "views", "play_count": "views",
    "owner_profile_views_count": "profile_views", "profile_views": "profile_views",
    "profile_view_count": "profile_views", "profile_visits": "profile_views",
    "share_count": "shares", "shares": "shares", "save_count": "saved", "saves": "saved",
    "saved": "saved", "like_count": "likes", "comment_count": "comments",
    "follow_count": "follows", "follows": "follows", "bio_link_click": "website_clicks",
    "website_clicks": "website_clicks", "total_interactions": "total_interactions",
}


def parse_media_insights(payload: dict[str, Any]) -> dict[str, float]:
    """``Client.insights_media`` result -> {metric: value}. Unknown fields are ignored."""
    out: dict[str, float] = {}
    node = payload.get("inline_insights_node") or {}
    sources: list[dict[str, Any]] = [payload]
    if isinstance(node, dict):
        if isinstance(node.get("metrics"), dict):
            sources.append(node["metrics"])
        sources.append(node)
    for src in sources:  # later (more specific) sources win
        for key, val in src.items():
            name = _MEDIA_KEYS.get(str(key).lower())
            if name is None:
                continue
            n = _num(val)
            if n is not None:
                out[name] = n
    if "views" not in out and "impressions" in out:
        out["views"] = out["impressions"]
    out.pop("impressions", None)
    return out


_ACCOUNT_PATTERNS = (  # (substring of the field name, dashboard metric)
    ("accounts_engaged", "accounts_engaged"), ("engaged", "accounts_engaged"),
    ("profile_visit", "profile_views"), ("profile_view", "profile_views"),
    ("website", "website_clicks"), ("impression", "views"), ("reach", "reach"),
)


def parse_account_insights(payload: dict[str, Any]
                           ) -> tuple[dict[str, float], list[tuple[str, float]]]:
    """``Client.insights_account`` result -> (totals, daily reach series). Reads only fields
    whose names clearly say what they are; returns empty results for anything else."""
    totals: dict[str, float] = {}
    series: list[tuple[str, float]] = []

    def walk(obj: Any, depth: int) -> None:
        nonlocal series
        if depth > 5 or not isinstance(obj, dict):
            return
        for key, val in obj.items():
            k = str(key).lower()
            if k.endswith("_graph") and "reach" in k and not series and isinstance(val, dict):
                pts = val.get("data_points") or []
                parsed = [(str(p.get("label")), _num(p.get("value"))) for p in pts
                          if isinstance(p, dict)]
                series = [(d, v) for d, v in parsed if v is not None]
                continue
            if k.endswith(("_count", "_metric_count", "_total")) or k in {"reach", "impressions"}:
                for pat, name in _ACCOUNT_PATTERNS:
                    if pat in k and name not in totals:
                        n = _num(val)
                        if n is not None and not k.startswith(("follower", "followers")):
                            totals[name] = n
                        break
            if isinstance(val, dict):
                walk(val, depth + 1)

    walk(payload, 0)
    return totals, series


class SessionGraph:
    """Drop-in for MetaGraph on accounts connected with cookies."""

    host = SESSION_HOST

    def __init__(self, state: dict[str, Any], *, client_factory: ClientFactory | None = None,
                 http_transport: httpx.AsyncBaseTransport | None = None,
                 on_invalid: Callable[[MetaTokenInvalid], Awaitable[None]] | None = None
                 ) -> None:
        self._state = state
        self._on_invalid = on_invalid
        self._invalid: MetaTokenInvalid | None = None
        self._factory = client_factory or _default_client
        self._client: Any = None
        self._lock = threading.Lock()
        self._transport = http_transport
        self.version = "session"
        self._no_insights: set[str] = set()
        self._series: list[tuple[str, float]] | None = None
        self._series_metric = "reach"
        self.insights_available = False

    # -- plumbing
    def _cl(self) -> Any:
        with self._lock:
            if self._client is None:
                cl = self._factory()
                try:
                    cl.set_settings(self._state.get("settings") or {})
                except Exception as exc:
                    raise map_error(exc) from exc
                self._client = cl
            return self._client

    async def _guard(self, fn: Callable[[], Any]) -> Any:
        """Run blocking client code in a thread. Once Instagram says the session is dead, make no
        more requests with it and tell the owner (``on_invalid``) exactly once."""
        if self._invalid is not None:
            raise self._invalid
        try:
            return await asyncio.to_thread(fn)
        except MetaTokenInvalid as exc:
            self._invalid = exc
            if self._on_invalid is not None:
                await self._on_invalid(exc)
            raise

    async def _call(self, fn: Callable[[Any], Any]) -> Any:
        def run() -> Any:
            try:
                return fn(self._cl())
            except MetaError:
                raise
            except Exception as exc:
                raise map_error(exc) from exc

        return await self._guard(run)

    def current_state(self) -> dict[str, Any]:
        """Updated cookies after use (Instagram rotates some of them)."""
        if self._client is None:
            return self._state
        try:
            return {**self._state, "settings": self._client.get_settings()}
        except Exception:
            return self._state

    async def _download(self, url: str, suffix: str, tmp: Path) -> Path:
        try:
            async with httpx.AsyncClient(timeout=120, follow_redirects=True,
                                         transport=self._transport) as c:
                resp = await c.get(url)
        except httpx.HTTPError as exc:
            raise MetaError(f"Media faylini yuklab bo'lmadi: {url[:120]}",
                            retryable=True) from exc
        if resp.status_code >= 400 or not resp.content:
            raise MetaError(f"Media fayli topilmadi (HTTP {resp.status_code})")
        path = tmp / f"media{suffix}"
        path.write_bytes(resp.content)
        return path

    # -- accounts
    async def discover_accounts(self) -> list[DiscoveredAccount]:
        uid = str(self._state.get("user_id") or "")
        user = await self._call(lambda cl: cl.user_info_v1(uid))
        return [DiscoveredAccount(str(user.pk), str(user.username), user.full_name or None,
                                  str(user.profile_pic_url) if user.profile_pic_url else None,
                                  SESSION_HOST)]  # type: ignore[arg-type]

    async def account_info(self, ig_user_id: str) -> dict[str, Any]:
        user = await self._call(lambda cl: cl.user_info_v1(ig_user_id))
        return {"username": user.username, "name": user.full_name,
                "profile_picture_url": str(user.profile_pic_url) if user.profile_pic_url
                else None, "followers_count": user.follower_count,
                "media_count": user.media_count, "id": str(user.pk)}

    async def biography(self, ig_user_id: str) -> str:
        try:
            user = await self._call(lambda cl: cl.user_info_v1(ig_user_id))
        except MetaError:
            return ""
        return " ".join(x for x in (user.full_name or "", user.biography or "") if x).strip()

    # -- publishing: uploading IS publishing here, so the "container" is the new media id
    async def publishing_quota(self, ig_user_id: str) -> tuple[int | None, int | None]:
        return None, None

    async def create_image_container(self, ig_user_id: str, *, image_url: str, caption: str,
                                     alt_text: str | None = None,
                                     ai_generated: bool = False) -> str:
        with tempfile.TemporaryDirectory(prefix="xasan-ig-") as tmp:
            path = await self._download(image_url, ".jpg", Path(tmp))
            media = await self._call(lambda cl: cl.photo_upload(path, caption))
        return str(media.id)

    async def create_story_container(self, ig_user_id: str, *, image_url: str) -> str:
        with tempfile.TemporaryDirectory(prefix="xasan-ig-") as tmp:
            path = await self._download(image_url, ".jpg", Path(tmp))
            story = await self._call(lambda cl: cl.photo_upload_to_story(path))
        return str(story.id)

    async def create_reel_container(self, ig_user_id: str, *, video_url: str, caption: str,
                                    share_to_feed: bool = True,
                                    thumb_offset_ms: int | None = None) -> str:
        with tempfile.TemporaryDirectory(prefix="xasan-ig-") as tmp:
            path = await self._download(video_url, ".mp4", Path(tmp))
            thumb = await asyncio.to_thread(video_thumbnail, path, (thumb_offset_ms or 1000))
            media = await self._call(lambda cl: cl.clip_upload(path, caption, thumbnail=thumb))
        return str(media.id)

    async def wait_container_ready(self, container_id: str, *, attempts: int = 20,
                                   delay: float = 3.0) -> None:
        return None

    async def publish_container(self, ig_user_id: str, container_id: str) -> str:
        return container_id

    async def container_status(self, container_id: str) -> str | None:
        # A stored "container" is an already-published media: never upload it again.
        return "PUBLISHED" if container_id else None

    async def permalink(self, media_id: str) -> str | None:
        try:
            media = await self._call(lambda cl: cl.media_info(media_id.split("_")[0]))
        except MetaError:
            return None
        code = getattr(media, "code", None)
        return f"https://www.instagram.com/p/{code}/" if code else None

    # -- analytics. Professional (Business/Creator) accounts get Instagram's own insights through
    # the private "ads/graphql" endpoints; anything those do not return is computed from the
    # public numbers of each post (likes, comments, plays). Nothing is estimated.
    def _insights_once(self, kind: str, fn: Callable[[Any], Any]) -> Any:
        """Run one insights call; None when Instagram offers no insights for it."""
        if kind in self._no_insights:
            return None
        try:
            return fn(self._cl())
        except Exception as exc:
            err = map_error(exc)
            if isinstance(err, MetaTokenInvalid):
                raise err from exc
            names = {c.__name__ for c in type(exc).__mro__}
            if "MediaError" not in names or err.retryable:  # one post without data: go on
                self._no_insights.add(kind)  # personal account / blocked / throttled: stop
            return None

    async def media_insights(self, media_id: str, metrics: list[str]) -> dict[str, float]:
        pk = media_id.split("_")[0]
        media = await self._call(lambda cl: cl.media_info(pk))
        out: dict[str, float] = {}
        views = getattr(media, "play_count", None) or getattr(media, "view_count", None)
        if views is not None:
            out["views"] = float(views)
        out["likes"] = float(media.like_count or 0)
        out["comments"] = float(media.comment_count or 0)
        payload = await self._guard(lambda: self._insights_once(
            "media", lambda cl: cl.insights_media(pk)))
        if isinstance(payload, dict):
            out.update(parse_media_insights(payload))
        if "total_interactions" not in out:
            out["total_interactions"] = sum(out.get(k, 0.0) for k in (
                "likes", "comments", "saved", "shares"))
        return {k: v for k, v in out.items() if k in metrics or k == "total_interactions"} \
            if metrics else out

    async def media_counts(self, media_id: str) -> dict[str, float]:
        media = await self._call(lambda cl: cl.media_info(media_id.split("_")[0]))
        return {"like_count": float(media.like_count or 0),
                "comments_count": float(media.comment_count or 0)}

    async def account_insights(self, ig_user_id: str, *, since: int, until: int
                               ) -> dict[str, float]:
        """Account totals for [since, until): Instagram's own numbers where it gives them,
        otherwise sums over the posts published in the window."""
        medias = await self._call(lambda cl: cl.user_medias(ig_user_id, amount=60))
        lo = datetime.fromtimestamp(since, UTC)
        hi = datetime.fromtimestamp(until, UTC)
        window = [m for m in medias if m.taken_at and lo <= _aware(m.taken_at) < hi]
        out: dict[str, float] = {"posts": float(len(window)),
                                 "likes": float(sum(m.like_count or 0 for m in window)),
                                 "comments": float(sum(m.comment_count or 0 for m in window))}
        plays = [getattr(m, "play_count", None) or getattr(m, "view_count", None)
                 for m in window]
        if any(p is not None for p in plays):
            out["views"] = float(sum(p or 0 for p in plays))
        daily: dict[str, dict[str, float]] = {}
        post_sums: dict[str, float] = {}
        for m in window[:12]:  # a few posts only: every call is one more private request
            day = _aware(m.taken_at).date().isoformat()
            d = daily.setdefault(day, {})
            d["interactions"] = d.get("interactions", 0.0) + (m.like_count or 0) + (
                m.comment_count or 0)
            pk = str(getattr(m, "pk", None) or str(m.id).split("_")[0])
            payload = await self._guard(lambda pk=pk: self._insights_once(
                "media", lambda cl: cl.insights_media(pk)))
            if not isinstance(payload, dict):
                continue
            mi = parse_media_insights(payload)
            for key in ("reach", "views", "profile_views", "saved", "shares", "follows",
                        "website_clicks"):
                if key in mi:
                    post_sums[key] = post_sums.get(key, 0.0) + mi[key]
            if "reach" in mi:
                d["reach"] = d.get("reach", 0.0) + mi["reach"]
        for key in ("reach", "profile_views", "follows", "website_clicks", "shares"):
            if key in post_sums:
                out[key] = post_sums[key]
        if "saved" in post_sums:
            out["saves"] = post_sums["saved"]
        if "views" in post_sums:
            out["views"] = max(out.get("views", 0.0), post_sums["views"])
        out["total_interactions"] = out["likes"] + out["comments"] + out.get("saves", 0.0) + \
            out.get("shares", 0.0)
        account = await self._guard(lambda: self._insights_once(
            "account", lambda cl: cl.insights_account()))
        series: list[tuple[str, float]] = []
        if isinstance(account, dict):
            totals, series = parse_account_insights(account)
            out.update(totals)  # Instagram's own account totals win over the post sums
        if not series and any("reach" in d for d in daily.values()):
            series = [(day, d.get("reach", 0.0)) for day, d in sorted(daily.items())]
            self._series_metric = "reach"
        elif series:
            self._series_metric = "reach"
        else:
            series = _fill_days(lo, hi, {k: v.get("interactions", 0.0)
                                         for k, v in daily.items()})
            self._series_metric = "interactions"
        self._series = series
        self.insights_available = "reach" in out
        return out

    async def reach_series(self, ig_user_id: str, *, since: int, until: int
                           ) -> list[tuple[str, float]]:
        if self._series is None:
            await self.account_insights(ig_user_id, since=since, until=until)
        return list(self._series or [])

    @property
    def series_metric(self) -> str:
        return self._series_metric

    async def recent_media(self, ig_user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        medias = await self._call(lambda cl: cl.user_medias(ig_user_id, amount=limit))
        out = []
        for m in medias:
            product = (m.product_type or "").lower()
            out.append({
                "id": str(m.id), "caption": m.caption_text or "",
                "media_type": _MEDIA_TYPE.get(int(m.media_type or 1), "IMAGE"),
                "media_product_type": "REELS" if product == "clips" else "FEED",
                "timestamp": _iso(m.taken_at),
                "permalink": f"https://www.instagram.com/p/{m.code}/" if m.code else None,
                "like_count": m.like_count, "comments_count": m.comment_count,
                "views": getattr(m, "play_count", None) or getattr(m, "view_count", None)})
        return out

    # -- comments
    async def media_comments(self, media_id: str, limit: int = 50) -> list[dict[str, Any]]:
        comments = await self._call(lambda cl: cl.media_comments(media_id, amount=limit))
        return [{
            # the media id travels inside the comment id: replying needs both
            "id": f"{media_id}:{c.pk}", "text": c.text, "timestamp": _iso(c.created_at_utc),
            "username": c.user.username if c.user else None,
            "from": {"id": str(c.user.pk) if c.user else None,
                     "username": c.user.username if c.user else None},
            "replies": {"data": []},
        } for c in comments]

    async def reply_to_comment(self, comment_id: str, message: str) -> str:
        media_id, _, pk = comment_id.rpartition(":")
        if not media_id or not pk:
            raise MetaError("Izoh ID noto'g'ri")
        res = await self._call(lambda cl: cl.media_comment(media_id, message,
                                                           replied_to_comment_id=int(pk)))
        return str(getattr(res, "pk", "") or "")

    # -- Direct
    async def messaging_page(self, ig_user_id: str) -> tuple[str, str] | None:
        return None  # not used: SessionGraph sends Direct messages itself

    async def conversations(self, owner_id: str, limit: int = 20) -> list[dict[str, Any]]:
        threads = await self._call(lambda cl: cl.direct_threads(amount=limit,
                                                                thread_message_limit=10))
        me = str(self._state.get("user_id") or "")
        out = []
        for t in threads:
            names = {str(u.pk): u.username for u in (t.users or [])}
            msgs = []
            for m in t.messages or []:
                uid = str(m.user_id or "")
                msgs.append({
                    "id": str(m.id), "created_time": _iso(m.timestamp),
                    "from": {"id": uid, "username": names.get(uid) or
                             (self._state.get("username") if uid == me else None)},
                    "message": m.text or ""})
            out.append({"id": str(t.id), "updated_time": _iso(t.last_activity_at),
                        "messages": {"data": msgs}})
        return out

    async def send_message(self, owner_id: str, recipient_id: str, text: str) -> str:
        msg = await self._call(lambda cl: cl.direct_send(text, user_ids=[int(recipient_id)]))
        return str(getattr(msg, "id", "") or "")


def video_thumbnail(video: Path, offset_ms: int = 1000) -> Path:
    """A JPEG frame for the Reel cover (instagrapi would otherwise need moviepy)."""
    thumb = video.with_suffix(".jpg")
    exe = os.environ.get("FFMPEG_PATH") or shutil.which("ffmpeg")
    if exe:
        subprocess.run(  # noqa: S603 — fixed argv
            [exe, "-y", "-loglevel", "error", "-ss", f"{max(offset_ms, 0) / 1000:.2f}",
             "-i", str(video), "-frames:v", "1", "-q:v", "3", str(thumb)],
            capture_output=True, timeout=60, check=False)
        if thumb.exists() and thumb.stat().st_size > 0:
            return thumb
    from PIL import Image  # fallback: plain dark cover (never blocks publishing)

    Image.new("RGB", (1080, 1920), (17, 17, 17)).save(thumb, "JPEG", quality=85)
    return thumb


__all__ = ["CookieFormatError", "SESSION_HOST", "SessionCookies", "SessionGraph",
           "login_with_cookies", "map_error", "parse_cookies", "video_thumbnail"]
