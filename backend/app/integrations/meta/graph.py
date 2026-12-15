"""Minimal, versioned Meta Graph API client for Instagram.

Two token kinds are supported:
* ``facebook`` host (graph.facebook.com) — Instagram API with Unified Login
  (Business Integration System User Access Token); IG accounts via /me/assigned_instagram_accounts.
* ``instagram`` host (graph.instagram.com) — Instagram User access token (Instagram Login /
  tokens generated in the App Dashboard); IG account via /me?fields=user_id,username.

Docs: https://developers.facebook.com/docs/instagram-platform/
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.core.errors import AppError

Host = Literal["facebook", "instagram"]
HOSTS: dict[Host, str] = {
    "facebook": "https://graph.facebook.com",
    "instagram": "https://graph.instagram.com",
}


class MetaError(AppError):
    code, status_code = "META_API_ERROR", 502

    def __init__(self, message: str, *, meta_code: int | None = None, subcode: int | None = None,
                 retryable: bool = False, http_status: int | None = None) -> None:
        super().__init__(message, details={"meta_code": meta_code, "subcode": subcode,
                                           "http_status": http_status})
        self.meta_code, self.subcode, self.retryable = meta_code, subcode, retryable


class MetaTokenInvalid(MetaError):
    code, status_code = "META_TOKEN_INVALID", 401


class MetaPermissionError(MetaError):
    code, status_code = "META_PERMISSION_ERROR", 403


_RATE_LIMIT_CODES = {4, 17, 32, 613, 80001, 80002}


def classify_error(status: int, payload: dict[str, Any]) -> MetaError:
    err = payload.get("error") or {}
    code = err.get("code")
    sub = err.get("error_subcode")
    # Meta's message is safe to show (never contains our token) but we cap its length.
    msg = str(err.get("error_user_msg") or err.get("message") or f"HTTP {status}")[:300]
    if code == 190 or status == 401:
        return MetaTokenInvalid(f"Instagram token yaroqsiz yoki muddati o'tgan: {msg}",
                                meta_code=code, subcode=sub, http_status=status)
    if "api access blocked" in msg.lower():
        return MetaPermissionError(
            "Meta ilovangiz bloklangan (API access blocked). developers.facebook.com/apps → "
            "ilovangiz: yuqoridagi ogohlantirish va Required actions (Data Use Checkup, "
            "Business verification) ni bajaring, App settings → Basic'da Privacy Policy URL "
            "kiriting va App Mode'ni Live qiling. Keyin tokenni qayta yarating.",
            meta_code=code, subcode=sub, http_status=status)
    if code in (10, 200) or (isinstance(code, int) and 200 <= code < 300):
        return MetaPermissionError(f"Ruxsat yetarli emas: {msg}", meta_code=code, subcode=sub,
                                   http_status=status)
    retryable = code in _RATE_LIMIT_CODES or status >= 500 or bool(err.get("is_transient"))
    return MetaError(msg, meta_code=code, subcode=sub, retryable=retryable, http_status=status)


@dataclass(frozen=True, slots=True)
class DiscoveredAccount:
    ig_user_id: str
    username: str
    name: str | None
    profile_picture_url: str | None
    host: Host


class MetaGraph:
    def __init__(self, *, version: str, token: str, host: Host, timeout: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not version and host == "facebook":
            raise MetaError("META_GRAPH_API_VERSION sozlanmagan")
        # graph.instagram.com also answers unversioned calls (Instagram Login needs no version)
        self.version, self.host = version, host
        self._token = token
        self._timeout = timeout
        self._transport = transport

    def _url(self, path: str) -> str:
        prefix = f"/{self.version}" if self.version else ""  # unversioned = app's default
        return f"{HOSTS[self.host]}{prefix}/{path.lstrip('/')}"

    async def request(self, method: str, path: str, *, params: dict[str, Any] | None = None,
                      data: dict[str, Any] | None = None) -> dict[str, Any]:
        q = dict(params or {})
        q["access_token"] = self._token
        try:
            async with httpx.AsyncClient(timeout=self._timeout, transport=self._transport) as c:
                resp = await c.request(method, self._url(path), params=q, data=data)
        except httpx.TimeoutException as exc:
            raise MetaError("Meta API javob bermadi (timeout)", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise MetaError("Meta API bilan bog'lanib bo'lmadi", retryable=True) from exc
        try:
            payload: dict[str, Any] = resp.json()
        except ValueError:
            payload = {}
        if resp.status_code >= 400 or "error" in payload:
            raise classify_error(resp.status_code, payload)
        return payload

    async def get(self, path: str, **params: Any) -> dict[str, Any]:
        return await self.request("GET", path, params=params)

    async def post(self, path: str, **data: Any) -> dict[str, Any]:
        return await self.request("POST", path, data={k: v for k, v in data.items() if v is not None})

    # ---------- accounts ----------
    async def discover_accounts(self) -> list[DiscoveredAccount]:
        if self.host == "instagram":
            me = await self.get("me", fields="user_id,username,name,profile_picture_url")
            ig_id = str(me.get("user_id") or me.get("id") or "")
            if not ig_id:
                raise MetaError("Instagram akkaunt ID topilmadi")
            return [DiscoveredAccount(ig_id, str(me.get("username", "")), me.get("name"),
                                      me.get("profile_picture_url"), "instagram")]
        # 1) System user / Unified Login token: IG accounts assigned directly in Business Settings.
        ids: list[str] = []
        first_error: MetaError | None = None
        try:
            data = await self.get("me/assigned_instagram_accounts")
            ids = [str(i.get("id")) for i in data.get("data", []) if i.get("id")]
        except MetaTokenInvalid:
            raise
        except MetaError as exc:
            first_error = exc
        # 2) Facebook Login token: IG professional accounts linked to the user's Facebook Pages.
        if not ids:
            try:
                pages = await self.get("me/accounts", fields="instagram_business_account",
                                       limit=100)
                for page in pages.get("data", []):
                    iba = page.get("instagram_business_account") or {}
                    if iba.get("id") and str(iba["id"]) not in ids:
                        ids.append(str(iba["id"]))
            except MetaTokenInvalid:
                raise
            except MetaError as exc:
                first_error = first_error or exc
        if not ids and first_error is not None:
            raise first_error
        accounts: list[DiscoveredAccount] = []
        for ig_id in ids:
            info = await self.get(ig_id, fields="id,username,name,profile_picture_url")
            accounts.append(DiscoveredAccount(ig_id, str(info.get("username", "")), info.get("name"),
                                              info.get("profile_picture_url"), "facebook"))
        return accounts

    async def account_info(self, ig_user_id: str) -> dict[str, Any]:
        return await self.get(ig_user_id,
                              fields="username,name,profile_picture_url,followers_count,media_count")

    # ---------- publishing ----------
    async def publishing_quota(self, ig_user_id: str) -> tuple[int | None, int | None]:
        data = await self.get(f"{ig_user_id}/content_publishing_limit", fields="quota_usage,config")
        rows = data.get("data") or [{}]
        usage = rows[0].get("quota_usage")
        total = (rows[0].get("config") or {}).get("quota_total")
        return usage, total

    async def create_image_container(self, ig_user_id: str, *, image_url: str, caption: str,
                                     alt_text: str | None = None,
                                     ai_generated: bool = False) -> str:
        data = await self.post(
            f"{ig_user_id}/media",
            image_url=image_url,
            caption=caption,
            alt_text=alt_text or None,
            is_ai_generated="true" if ai_generated else None,
        )
        cid = str(data.get("id", ""))
        if not cid:
            raise MetaError("Media container yaratilmadi")
        return cid

    async def create_story_container(self, ig_user_id: str, *, image_url: str) -> str:
        """Image Story (business accounts). Captions are not supported on Stories."""
        data = await self.post(f"{ig_user_id}/media", image_url=image_url, media_type="STORIES")
        cid = str(data.get("id", ""))
        if not cid:
            raise MetaError("Story container yaratilmadi")
        return cid

    async def create_reel_container(self, ig_user_id: str, *, video_url: str, caption: str,
                                    share_to_feed: bool = True,
                                    thumb_offset_ms: int | None = None) -> str:
        data = await self.post(
            f"{ig_user_id}/media", media_type="REELS", video_url=video_url, caption=caption,
            share_to_feed="true" if share_to_feed else "false",
            thumb_offset=str(thumb_offset_ms) if thumb_offset_ms is not None else None,
        )
        cid = str(data.get("id", ""))
        if not cid:
            raise MetaError("Reels container yaratilmadi")
        return cid

    async def wait_container_ready(self, container_id: str, *, attempts: int = 20,
                                   delay: float = 3.0) -> None:
        for _ in range(attempts):
            data = await self.get(container_id, fields="status_code,status")
            status = data.get("status_code")
            if status == "FINISHED":
                return
            if status in ("ERROR", "EXPIRED"):
                raise MetaError(f"Instagram mediani qabul qilmadi: {data.get('status') or status}")
            await asyncio.sleep(delay)
        raise MetaError("Media tayyor bo'lishini kutish vaqti tugadi", retryable=True)

    async def publish_container(self, ig_user_id: str, container_id: str) -> str:
        data = await self.post(f"{ig_user_id}/media_publish", creation_id=container_id)
        mid = str(data.get("id", ""))
        if not mid:
            raise MetaError("Nashr javobida media ID yo'q")
        return mid

    async def container_status(self, container_id: str) -> str | None:
        data = await self.get(container_id, fields="status_code")
        return data.get("status_code")

    # ---------- analytics ----------
    async def media_insights(self, media_id: str, metrics: list[str]) -> dict[str, float]:
        """Lifetime insights of one media. Metrics Meta rejects for this media type are skipped
        (asked one by one after a combined request fails); values are never estimated."""

        def parse(payload: dict[str, Any]) -> dict[str, float]:
            out: dict[str, float] = {}
            for row in payload.get("data", []):
                name = row.get("name")
                value = (row.get("total_value") or {}).get("value")
                if value is None and row.get("values"):
                    value = (row["values"][0] or {}).get("value")
                if name and isinstance(value, int | float):
                    out[str(name)] = float(value)
            return out

        try:
            return parse(await self.get(f"{media_id}/insights", metric=",".join(metrics)))
        except MetaTokenInvalid:
            raise
        except MetaPermissionError as exc:
            if "permission" in exc.message.lower() or exc.meta_code == 10:
                raise  # no insights permission: asking metric by metric will not help
        except MetaError as exc:
            if exc.retryable:
                raise
        out: dict[str, float] = {}
        for metric in metrics:
            try:
                out.update(parse(await self.get(f"{media_id}/insights", metric=metric)))
            except MetaTokenInvalid:
                raise
            except MetaError as exc:
                if exc.retryable:
                    raise
        return out

    async def media_counts(self, media_id: str) -> dict[str, float]:
        data = await self.get(media_id, fields="like_count,comments_count")
        return {k: float(data[k]) for k in ("like_count", "comments_count")
                if isinstance(data.get(k), int | float)}

    async def account_insights(self, ig_user_id: str, *, since: int, until: int
                               ) -> dict[str, float]:
        """Account totals for [since, until) (unix seconds, at most 30 days). Metrics Meta does
        not return for this account are skipped; nothing is estimated."""
        metrics = ["reach", "views", "profile_views", "accounts_engaged", "total_interactions",
                   "likes", "comments", "saves", "shares", "website_clicks"]
        out: dict[str, float] = {}

        def parse(payload: dict[str, Any]) -> None:
            for row in payload.get("data", []):
                value = (row.get("total_value") or {}).get("value")
                if row.get("name") and isinstance(value, int | float):
                    out[str(row["name"])] = float(value)

        last: MetaError | None = None
        try:
            parse(await self.get(f"{ig_user_id}/insights", metric=",".join(metrics),
                                 period="day", metric_type="total_value", since=since,
                                 until=until))
            return out
        except MetaTokenInvalid:
            raise
        except MetaError as exc:
            if exc.retryable:
                raise
            last = exc
        if isinstance(last, MetaPermissionError):
            raise last  # no insights permission: every metric would fail the same way
        for metric in metrics:  # one unsupported metric fails the whole request: go one by one
            try:
                parse(await self.get(f"{ig_user_id}/insights", metric=metric, period="day",
                                     metric_type="total_value", since=since, until=until))
            except MetaTokenInvalid:
                raise
            except MetaError as exc:
                if exc.retryable:
                    raise
                last = exc
        if not out and last is not None:
            raise last  # say why instead of showing empty numbers
        return out

    async def reach_series(self, ig_user_id: str, *, since: int, until: int
                           ) -> list[tuple[str, float]]:
        """Daily account reach as [(ISO end_time, value)], empty if Meta does not offer it."""
        try:
            data = await self.get(f"{ig_user_id}/insights", metric="reach", period="day",
                                  since=since, until=until)
        except MetaTokenInvalid:
            raise
        except MetaError:
            return []
        rows = (data.get("data") or [{}])[0].get("values") or []
        return [(str(r.get("end_time")), float(r["value"])) for r in rows
                if isinstance(r.get("value"), int | float)]

    async def recent_media(self, ig_user_id: str, limit: int = 12) -> list[dict[str, Any]]:
        data = await self.get(f"{ig_user_id}/media",
                              fields="id,caption,media_type,media_product_type,timestamp,"
                                     "permalink,like_count,comments_count", limit=limit)
        return list(data.get("data") or [])

    # ---------- comments & Direct messages (auto-replies) ----------
    async def media_comments(self, media_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """Top-level comments of one media, newest first, with the usernames that replied."""
        data = await self.get(f"{media_id}/comments",
                              fields="id,text,timestamp,username,from,replies{id,username}",
                              limit=limit)
        return list(data.get("data") or [])

    async def reply_to_comment(self, comment_id: str, message: str) -> str:
        data = await self.post(f"{comment_id}/replies", message=message)
        return str(data.get("id") or "")

    async def messaging_page(self, ig_user_id: str) -> tuple[str, str] | None:
        """Facebook-login tokens send DMs through the Facebook Page linked to the Instagram
        account, with that Page's own token. Returns (page_id, page_token) or None."""
        data = await self.get("me/accounts", fields="id,access_token,instagram_business_account",
                              limit=100)
        for page in data.get("data") or []:
            if str((page.get("instagram_business_account") or {}).get("id")) == ig_user_id \
                    and page.get("access_token"):
                return str(page["id"]), str(page["access_token"])
        return None

    async def conversations(self, owner_id: str, limit: int = 20) -> list[dict[str, Any]]:
        """Recent Instagram conversations with their latest messages (newest first)."""
        data = await self.get(f"{owner_id}/conversations", platform="instagram", limit=limit,
                              fields="id,updated_time,"
                                     "messages.limit(10){id,created_time,from,to,message}")
        return list(data.get("data") or [])

    async def send_message(self, owner_id: str, recipient_id: str, text: str) -> str:
        data = await self.post(f"{owner_id}/messages",
                               recipient=json.dumps({"id": recipient_id}),
                               message=json.dumps({"text": text}, ensure_ascii=False))
        return str(data.get("message_id") or "")

    async def biography(self, ig_user_id: str) -> str:
        try:
            data = await self.get(ig_user_id, fields="biography,name")
        except MetaError:
            return ""
        return " ".join(str(data.get(k) or "") for k in ("name", "biography")).strip()

    async def permalink(self, media_id: str) -> str | None:
        try:
            return (await self.get(media_id, fields="permalink")).get("permalink")
        except MetaError:
            return None


async def exchange_unified_login_code(*, version: str, app_id: str, app_secret: str,
                                      redirect_uri: str, code: str,
                                      transport: httpx.AsyncBaseTransport | None = None
                                      ) -> dict[str, Any]:
    """Exchange the Unified Login ``code`` for a Business Integration System User token."""
    try:
        async with httpx.AsyncClient(timeout=20.0, transport=transport) as c:
            resp = await c.get(
                f"{HOSTS['facebook']}/{version}/oauth/access_token",
                params={"client_id": app_id, "client_secret": app_secret,
                        "redirect_uri": redirect_uri, "code": code},
            )
    except httpx.HTTPError as exc:
        raise MetaError("Meta token endpoint bilan bog'lanib bo'lmadi", retryable=True) from exc
    try:
        payload: dict[str, Any] = resp.json()
    except ValueError:
        payload = {}
    if resp.status_code >= 400 or "error" in payload or "access_token" not in payload:
        raise classify_error(resp.status_code, payload or {"error": {"message": "no access_token"}})
    return payload


async def refresh_instagram_token(token: str, *,
                                  transport: httpx.AsyncBaseTransport | None = None
                                  ) -> dict[str, Any]:
    """Refresh a long-lived Instagram User access token (graph.instagram.com).

    Meta only refreshes tokens that are at least 24 hours old and still valid; the response
    carries a new token and ``expires_in`` seconds. Unversioned endpoint per Instagram docs.
    """
    try:
        async with httpx.AsyncClient(timeout=20.0, transport=transport) as c:
            resp = await c.get(f"{HOSTS['instagram']}/refresh_access_token",
                               params={"grant_type": "ig_refresh_token", "access_token": token})
    except httpx.HTTPError as exc:
        raise MetaError("Instagram token yangilash endpointi bilan bog'lanib bo'lmadi",
                        retryable=True) from exc
    try:
        payload: dict[str, Any] = resp.json()
    except ValueError:
        payload = {}
    if resp.status_code >= 400 or "error" in payload:
        raise classify_error(resp.status_code, payload)
    if not payload.get("access_token"):
        raise MetaError("Token yangilash javobida access_token yo'q")
    return payload


# ------------------------------------------------------------------ Facebook (Unified) Login
UNIFIED_SCOPES = ("instagram_basic", "instagram_content_publish", "instagram_manage_comments",
                  "instagram_manage_messages", "instagram_manage_insights", "pages_show_list",
                  "pages_read_engagement", "business_management")


def _scope_list(scopes: str) -> str:
    chosen = [x.strip() for x in scopes.split(",") if x.strip()]
    return ",".join(dict.fromkeys(chosen or UNIFIED_SCOPES))


def unified_login_url(*, version: str, app_id: str, redirect_uri: str, state: str,
                      scopes: str = "") -> str:
    """The same dialog Meta's "Login URL" opens, built from the App ID when none is saved."""
    import json as _json
    from urllib.parse import urlencode

    return f"https://www.facebook.com/{version}/dialog/oauth?" + urlencode({
        "client_id": app_id, "redirect_uri": redirect_uri, "response_type": "code",
        "display": "page", "scope": _scope_list(scopes), "state": state,
        "extras": _json.dumps({"setup": {"channel": "IG_API_ONBOARDING"}}, separators=(",", ":"))})


# ------------------------------------------------------------------ Instagram Login
INSTAGRAM_AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
INSTAGRAM_CODE_URL = "https://api.instagram.com/oauth/access_token"
INSTAGRAM_SCOPES = ("instagram_business_basic", "instagram_business_content_publish",
                    "instagram_business_manage_comments", "instagram_business_manage_messages",
                    "instagram_business_manage_insights")


def instagram_authorize_url(*, app_id: str, redirect_uri: str, state: str) -> str:
    """Business Login for Instagram: the owner logs in on instagram.com and grants access."""
    from urllib.parse import urlencode

    return INSTAGRAM_AUTHORIZE_URL + "?" + urlencode({
        "client_id": app_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": ",".join(INSTAGRAM_SCOPES), "state": state, "enable_fb_login": "false"})


async def exchange_instagram_login_code(*, app_id: str, app_secret: str, redirect_uri: str,
                                        code: str,
                                        transport: httpx.AsyncBaseTransport | None = None
                                        ) -> dict[str, Any]:
    """code → short-lived token (api.instagram.com) → long-lived 60-day token."""
    code = code.removesuffix("#_")

    def _payload(resp: httpx.Response) -> dict[str, Any]:
        try:
            data = resp.json()
        except ValueError:
            data = {}
        if isinstance(data.get("data"), list) and data["data"]:
            data = {**data["data"][0], **{k: v for k, v in data.items() if k != "data"}}
        if "error_message" in data and "error" not in data:
            data = {"error": {"message": data["error_message"],
                              "code": data.get("code") or data.get("error_type")}}
        if resp.status_code >= 400 or "error" in data or not data.get("access_token"):
            raise classify_error(resp.status_code,
                                 data if "error" in data else {"error": {"message": "no access_token"}})
        return data

    try:
        async with httpx.AsyncClient(timeout=20.0, transport=transport) as c:
            short = _payload(await c.post(INSTAGRAM_CODE_URL, data={
                "client_id": app_id, "client_secret": app_secret,
                "grant_type": "authorization_code", "redirect_uri": redirect_uri, "code": code}))
            long = _payload(await c.get(f"{HOSTS['instagram']}/access_token", params={
                "grant_type": "ig_exchange_token", "client_secret": app_secret,
                "access_token": short["access_token"]}))
    except httpx.HTTPError as exc:
        raise MetaError("Instagram bilan bog'lanib bo'lmadi", retryable=True) from exc
    return {"access_token": long["access_token"], "expires_in": long.get("expires_in"),
            "permissions": short.get("permissions")}
