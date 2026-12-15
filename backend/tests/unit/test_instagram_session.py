"""Cookie (browser session) connection: parsing, error mapping and the MetaGraph-compatible
adapter, against a fake instagrapi client. No real Instagram calls."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace as NS

import httpx
import pytest

from app.integrations.instagram_session import (
    CookieFormatError,
    SessionGraph,
    login_with_cookies,
    map_error,
    parse_account_insights,
    parse_cookies,
    parse_media_insights,
)
from app.integrations.meta.graph import MetaError, MetaPermissionError, MetaTokenInvalid

SID = "1234567890%3AAbCdEfGhIjKlMn%3A12%3AAYfQ-some-long-session-value"
SID_PLAIN = "1234567890:AbCdEfGhIjKlMn:12:AYfQ-some-long-session-value"


def test_parse_cookie_editor_json() -> None:
    data = [{"domain": ".instagram.com", "name": "sessionid", "value": SID},
            {"domain": ".instagram.com", "name": "csrftoken", "value": "csrf1"},
            {"domain": ".instagram.com", "name": "ds_user_id", "value": "1234567890"},
            {"domain": ".google.com", "name": "sessionid", "value": "other"}]
    c = parse_cookies(json.dumps(data))
    assert c.sessionid == SID_PLAIN and c.csrftoken == "csrf1" and c.ds_user_id == "1234567890"


def test_parse_netscape_header_and_plain_value() -> None:
    netscape = ("# Netscape HTTP Cookie File\n"
                f"#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\t{SID}\n"
                ".instagram.com\tTRUE\t/\tTRUE\t0\tcsrftoken\tc2\n")
    assert parse_cookies(netscape).sessionid == SID_PLAIN
    assert parse_cookies(f"Cookie: csrftoken=c3; sessionid={SID}; mid=x").csrftoken == "c3"
    assert parse_cookies(SID).sessionid == SID_PLAIN
    assert parse_cookies(json.dumps({"sessionid": SID})).ds_user_id == "1234567890"


@pytest.mark.parametrize("bad", ["", "hello world", json.dumps([{"name": "mid", "value": "x"}]),
                                 "sessionid=notvalid"])
def test_parse_rejects_without_sessionid(bad: str) -> None:
    with pytest.raises(CookieFormatError):
        parse_cookies(bad)


def _exc(name: str) -> Exception:
    return type(name, (Exception,), {})("boom")


def test_error_mapping() -> None:
    assert isinstance(map_error(_exc("LoginRequired")), MetaTokenInvalid)
    assert isinstance(map_error(_exc("ChallengeRequired")), MetaTokenInvalid)
    pw = map_error(_exc("PleaseWaitFewMinutes"))
    assert pw.retryable and not isinstance(pw, MetaTokenInvalid)
    assert isinstance(map_error(_exc("FeedbackRequired")), MetaPermissionError)
    assert type(map_error(_exc("Whatever"))) is MetaError


class FakeClient:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.settings: dict = {}
        self.user_id = "1234567890"
        self.private = NS(cookies=NS(set=lambda k, v: self.calls.append(("cookie", k))))

    def login_by_sessionid(self, sid: str) -> bool:
        self.calls.append(("login", sid))
        self.settings = {"cookies": {"sessionid": sid}}
        return True

    def get_settings(self) -> dict:
        return self.settings

    def set_settings(self, s: dict) -> bool:
        self.settings = s
        return True

    def user_info_v1(self, pk: str) -> NS:
        return NS(pk=pk, username="xasan_shop", full_name="Xasan", biography="Do'kon",
                  profile_pic_url="https://cdn/p.jpg", follower_count=120, media_count=7)

    def photo_upload(self, path: Path, caption: str) -> NS:
        assert Path(path).read_bytes() == b"JPEGDATA"
        self.calls.append(("photo", caption))
        return NS(id="111_1234567890", code="ABC")

    def photo_upload_to_story(self, path: Path) -> NS:
        self.calls.append(("story",))
        return NS(id="222_1234567890")

    def clip_upload(self, path: Path, caption: str, thumbnail: Path | None = None) -> NS:
        assert thumbnail is not None and Path(thumbnail).exists()
        self.calls.append(("clip", caption))
        return NS(id="333_1234567890")

    def media_info(self, pk: str) -> NS:
        return NS(code="ABC", like_count=5, comment_count=2, play_count=40)

    def user_medias(self, uid: str, amount: int = 0) -> list[NS]:
        return [NS(id="111_1", code="ABC", caption_text="Salom", media_type=1, product_type="feed",
                   taken_at=datetime(2026, 12, 12, tzinfo=UTC), like_count=5, comment_count=2)]

    def media_comments(self, media_id: str, amount: int = 20) -> list[NS]:
        return [NS(pk="900", text="Narxi?", created_at_utc=datetime(2026, 12, 12, 10),
                   user=NS(pk="55", username="mijoz"))]

    def media_comment(self, media_id: str, text: str, replied_to_comment_id: int | None = None
                      ) -> NS:
        self.calls.append(("reply", media_id, replied_to_comment_id, text))
        return NS(pk="901")

    def direct_threads(self, amount: int = 20, thread_message_limit: int | None = None
                       ) -> list[NS]:
        return [NS(id="t1", last_activity_at=datetime(2026, 12, 12, 11, tzinfo=UTC),
                   users=[NS(pk="55", username="mijoz")],
                   messages=[NS(id="m2", user_id="55", timestamp=datetime(2026, 12, 12, 11),
                                text="Salom")])]

    def direct_send(self, text: str, user_ids: list[int]) -> NS:
        self.calls.append(("dm", user_ids, text))
        return NS(id="m3")


def test_login_with_cookies_returns_state_and_account() -> None:
    fake = FakeClient()
    state, acc = login_with_cookies(parse_cookies(f"csrftoken=c; sessionid={SID}"),
                                    client_factory=lambda: fake)
    assert acc.ig_user_id == "1234567890" and acc.username == "xasan_shop" and acc.host == "session"
    assert state["settings"]["cookies"]["sessionid"] == SID_PLAIN
    assert ("cookie", "csrftoken") in fake.calls


def test_login_failure_is_token_invalid() -> None:
    class Bad(FakeClient):
        def login_by_sessionid(self, sid: str) -> bool:
            raise type("LoginRequired", (Exception,), {})("x")

    with pytest.raises(MetaTokenInvalid):
        login_with_cookies(parse_cookies(SID), client_factory=Bad)


def _media_transport() -> httpx.MockTransport:
    return httpx.MockTransport(lambda req: httpx.Response(200, content=b"JPEGDATA"))


async def test_session_graph_publish_comments_and_dms() -> None:
    fake = FakeClient()
    g = SessionGraph({"settings": {"cookies": {}}, "user_id": "1234567890",
                      "username": "xasan_shop"}, client_factory=lambda: fake,
                     http_transport=_media_transport())
    cid = await g.create_image_container("1234567890", image_url="https://x/a.jpg",
                                         caption="Salom #uz")
    assert cid == "111_1234567890" and ("photo", "Salom #uz") in fake.calls
    await g.wait_container_ready(cid)
    assert await g.publish_container("1234567890", cid) == cid
    assert await g.container_status(cid) == "PUBLISHED"  # never uploaded twice on a retry
    assert await g.permalink(cid) == "https://www.instagram.com/p/ABC/"
    assert await g.create_story_container("1", image_url="https://x/s.jpg") == "222_1234567890"
    assert await g.create_reel_container("1", video_url="https://x/v.mp4",
                                         caption="R") == "333_1234567890"
    assert await g.publishing_quota("1") == (None, None)

    info = await g.account_info("1234567890")
    assert info["followers_count"] == 120 and info["username"] == "xasan_shop"
    media = await g.recent_media("1234567890")
    assert media[0]["comments_count"] == 2 and media[0]["permalink"].endswith("/ABC/")
    comments = await g.media_comments("111_1")
    assert comments[0]["id"] == "111_1:900" and comments[0]["username"] == "mijoz"
    assert await g.reply_to_comment("111_1:900", "Rahmat!") == "901"
    assert ("reply", "111_1", 900, "Rahmat!") in fake.calls

    convs = await g.conversations("me")
    msg = convs[0]["messages"]["data"][0]
    assert msg["from"] == {"id": "55", "username": "mijoz"} and msg["message"] == "Salom"
    assert await g.send_message("me", "55", "Assalomu alaykum") == "m3"
    assert ("dm", [55], "Assalomu alaykum") in fake.calls
    # personal account: no Instagram insights, numbers come from the posts themselves
    since = int(datetime(2026, 12, 6, tzinfo=UTC).timestamp())
    until = int(datetime(2026, 12, 13, tzinfo=UTC).timestamp())
    ins = await g.account_insights("1", since=since, until=until)
    assert ins == {"posts": 1.0, "likes": 5.0, "comments": 2.0, "total_interactions": 7.0}
    series = await g.reach_series("1", since=since, until=until)
    assert g.series_metric == "interactions" and len(series) == 8
    assert ("2026-12-12", 7.0) in series and not g.insights_available
    assert await g.media_counts("111_1") == {"like_count": 5.0, "comments_count": 2.0}


async def test_session_graph_maps_client_errors() -> None:
    class Blocked(FakeClient):
        def media_comments(self, media_id: str, amount: int = 20) -> list[NS]:
            raise type("ChallengeRequired", (Exception,), {})("challenge")

    g = SessionGraph({"settings": {}}, client_factory=Blocked)
    with pytest.raises(MetaTokenInvalid):
        await g.media_comments("1")


def test_comment_items_and_dm_items_accept_session_shapes() -> None:
    from app.services.replies import comment_items, dm_items

    now = datetime(2026, 12, 12, 12, tzinfo=UTC)
    media = [{"id": "111_1", "caption": "Salom", "comments_count": 1,
              "timestamp": "2026-12-12T09:00:00+00:00"}]
    comments = {"111_1": [{"id": "111_1:900", "text": "Narxi?", "username": "mijoz",
                           "timestamp": "2026-12-12T10:00:00+00:00",
                           "from": {"id": "55", "username": "mijoz"}, "replies": {"data": []}}]}
    items = comment_items(media, comments, username="xasan_shop", now=now)
    assert items[0].external_id == "111_1:900"
    convs = [{"id": "t1", "messages": {"data": [
        {"id": "m2", "created_time": "2026-12-12T11:00:00+00:00",
         "from": {"id": "55", "username": "mijoz"}, "message": "Salom"}]}}]
    dms = dm_items(convs, ig_user_id="1234567890", username="xasan_shop", now=now)
    assert dms[0].author_id == "55"


def test_parse_media_insights_reads_known_fields() -> None:
    payload = {"like_count": 10, "comment_count": 3, "save_count": 2,
               "inline_insights_node": {"state": "AVAILABLE", "metrics": {
                   "reach_count": {"value": 400}, "impression_count": 520,
                   "owner_profile_views_count": {"value": 12},
                   "share_count": {"post": {"value": 3}, "tray": {"value": 1}},
                   "unknown_thing": 99}}}
    assert parse_media_insights(payload) == {
        "likes": 10.0, "comments": 3.0, "saved": 2.0, "reach": 400.0, "views": 520.0,
        "profile_views": 12.0, "shares": 4.0}


def test_parse_account_insights_totals_and_series() -> None:
    payload = {"account_insights_unit": {
        "reach_metric_count": 1500, "impressions_metric_count": 4000,
        "profile_visits_metric_count": 80, "website_visits_metric_count": 4,
        "reach_metric_graph": {"data_points": [{"label": "2026-12-11", "value": 600},
                                               {"label": "2026-12-12", "value": 900}]}},
        "followers_unit": {"followers_count": 98}}
    totals, series = parse_account_insights(payload)
    assert totals == {"reach": 1500.0, "views": 4000.0, "profile_views": 80.0,
                      "website_clicks": 4.0}
    assert series == [("2026-12-11", 600.0), ("2026-12-12", 900.0)]
    assert parse_account_insights({"x": 1}) == ({}, [])


async def test_session_insights_for_professional_account() -> None:
    class Pro(FakeClient):
        def insights_media(self, pk: str) -> dict:
            return {"inline_insights_node": {"metrics": {
                "reach_count": {"value": 300}, "owner_profile_views_count": 9,
                "share_count": 2, "save_count": 1}}}

        def insights_account(self) -> dict:
            raise type("UserError", (Exception,), {})("Account is not business account")

    g = SessionGraph({"settings": {}}, client_factory=Pro)
    since = int(datetime(2026, 12, 6, tzinfo=UTC).timestamp())
    until = int(datetime(2026, 12, 13, tzinfo=UTC).timestamp())
    ins = await g.account_insights("1", since=since, until=until)
    assert ins["reach"] == 300.0 and ins["profile_views"] == 9.0
    assert ins["total_interactions"] == 10.0  # 5 likes + 2 comments + 1 save + 2 shares
    assert await g.reach_series("1", since=since, until=until) == [("2026-12-12", 300.0)]
    assert g.series_metric == "reach" and g.insights_available
    m = await g.media_insights("111_1", ["reach", "views", "likes", "comments", "shares"])
    assert m["reach"] == 300.0 and m["views"] == 40.0 and m["shares"] == 2.0


async def test_session_insights_stop_after_login_loss() -> None:
    class Lost(FakeClient):
        def insights_media(self, pk: str) -> dict:
            raise type("LoginRequired", (Exception,), {})("login_required")

    g = SessionGraph({"settings": {}}, client_factory=Lost)
    with pytest.raises(MetaTokenInvalid):
        await g.account_insights("1", since=0, until=int(datetime(2026, 12, 13,
                                                                     tzinfo=UTC).timestamp()))


def test_http_401_means_cookies_expired() -> None:
    err = map_error(_exc("ClientUnauthorizedError"))
    assert isinstance(err, MetaTokenInvalid)
    plain = map_error(Exception("401 Client Error: Unauthorized for url: https://x/graphql/query/"))
    assert isinstance(plain, MetaTokenInvalid)
