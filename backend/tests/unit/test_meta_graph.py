"""Meta Graph client against a fake HTTP server (httpx.MockTransport). No real Meta calls."""

from __future__ import annotations

import pytest

httpx = pytest.importorskip("httpx")

from app.integrations.meta.graph import (  # noqa: E402
    MetaError,
    MetaGraph,
    MetaPermissionError,
    MetaTokenInvalid,
    classify_error,
    exchange_unified_login_code,
)


def transport(routes: dict[tuple[str, str], object], calls: list[httpx.Request]):  # type: ignore[no-untyped-def]
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        key = (request.method, request.url.host + request.url.path)
        body = routes.get(key)
        if body is None:
            return httpx.Response(404, json={"error": {"message": f"no route {key}", "code": 100}})
        if isinstance(body, list):
            body = body.pop(0)
        status, payload = body if isinstance(body, tuple) else (200, body)
        return httpx.Response(status, json=payload)

    return httpx.MockTransport(handler)


async def test_discover_unified_login_accounts() -> None:
    calls: list[httpx.Request] = []
    t = transport({
        ("GET", "graph.facebook.com/v26.0/me/assigned_instagram_accounts"): {"data": [{"id": "178"}]},
        ("GET", "graph.facebook.com/v26.0/178"): {"id": "178", "username": "xasan", "name": "X"},
    }, calls)
    g = MetaGraph(version="v26.0", token="T" * 30, host="facebook", transport=t)
    accs = await g.discover_accounts()
    assert [(a.ig_user_id, a.username, a.host) for a in accs] == [("178", "xasan", "facebook")]
    assert calls[0].url.params["access_token"] == "T" * 30


async def test_discover_instagram_login_token() -> None:
    t = transport({("GET", "graph.instagram.com/v26.0/me"): {"user_id": "999", "username": "ig"}}, [])
    g = MetaGraph(version="v26.0", token="T" * 30, host="instagram", transport=t)
    accs = await g.discover_accounts()
    assert accs[0].ig_user_id == "999" and accs[0].host == "instagram"


async def test_publish_flow_waits_for_container() -> None:
    calls: list[httpx.Request] = []
    t = transport({
        ("GET", "graph.facebook.com/v26.0/178/content_publishing_limit"):
            {"data": [{"quota_usage": 3, "config": {"quota_total": 100}}]},
        ("POST", "graph.facebook.com/v26.0/178/media"): {"id": "C1"},
        ("GET", "graph.facebook.com/v26.0/C1"): [{"status_code": "IN_PROGRESS"}, {"status_code": "FINISHED"}],
        ("POST", "graph.facebook.com/v26.0/178/media_publish"): {"id": "M1"},
    }, calls)
    g = MetaGraph(version="v26.0", token="T" * 30, host="facebook", transport=t)
    assert await g.publishing_quota("178") == (3, 100)
    cid = await g.create_image_container("178", image_url="https://cdn/x.jpg", caption="hi #a",
                                         alt_text="alt", ai_generated=False)
    await g.wait_container_ready(cid, attempts=3, delay=0)
    assert await g.publish_container("178", cid) == "M1"
    form = dict(httpx.QueryParams(calls[1].content.decode()))
    assert form["image_url"] == "https://cdn/x.jpg" and form["caption"] == "hi #a"
    assert "is_ai_generated" not in form  # only sent when media is AI-generated


async def test_container_error_raises() -> None:
    t = transport({("GET", "graph.facebook.com/v26.0/C1"): {"status_code": "ERROR", "status": "bad"}}, [])
    g = MetaGraph(version="v26.0", token="T" * 30, host="facebook", transport=t)
    with pytest.raises(MetaError):
        await g.wait_container_ready("C1", attempts=2, delay=0)


def test_error_classification() -> None:
    assert isinstance(classify_error(400, {"error": {"code": 190, "message": "expired"}}), MetaTokenInvalid)
    assert isinstance(classify_error(403, {"error": {"code": 10, "message": "perm"}}), MetaPermissionError)
    rl = classify_error(400, {"error": {"code": 4, "message": "rate"}})
    assert rl.retryable
    assert not classify_error(400, {"error": {"code": 100, "message": "bad param"}}).retryable
    assert classify_error(500, {}).retryable


async def test_exchange_code() -> None:
    calls: list[httpx.Request] = []
    t = transport({("GET", "graph.facebook.com/v26.0/oauth/access_token"):
                   {"access_token": "TOKEN", "token_type": "bearer"}}, calls)
    out = await exchange_unified_login_code(version="v26.0", app_id="1", app_secret="s",
                                            redirect_uri="https://x/cb", code="c", transport=t)
    assert out["access_token"] == "TOKEN"
    assert calls[0].url.params["redirect_uri"] == "https://x/cb"


async def test_exchange_code_error() -> None:
    t = transport({("GET", "graph.facebook.com/v26.0/oauth/access_token"):
                   (400, {"error": {"code": 100, "message": "Invalid verification code"}})}, [])
    with pytest.raises(MetaError):
        await exchange_unified_login_code(version="v26.0", app_id="1", app_secret="s",
                                          redirect_uri="https://x/cb", code="c", transport=t)


async def test_refresh_instagram_token_ok_and_invalid() -> None:
    from app.integrations.meta.graph import MetaTokenInvalid, refresh_instagram_token

    seen: list[httpx.Request] = []

    def ok(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"access_token": "IGAAnew", "token_type": "bearer",
                                         "expires_in": 5183944})

    data = await refresh_instagram_token("IGAAold", transport=httpx.MockTransport(ok))
    assert data["access_token"] == "IGAAnew"
    url = seen[0].url
    assert url.host == "graph.instagram.com" and url.path == "/refresh_access_token"
    assert url.params["grant_type"] == "ig_refresh_token"

    def bad(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": 190, "message": "expired"}})

    with pytest.raises(MetaTokenInvalid):
        await refresh_instagram_token("IGAAold", transport=httpx.MockTransport(bad))


async def test_discover_falls_back_to_page_linked_accounts() -> None:
    t = transport({
        ("GET", "graph.facebook.com/v26.0/me/assigned_instagram_accounts"): {"data": []},
        ("GET", "graph.facebook.com/v26.0/me/accounts"):
            {"data": [{"id": "P1", "instagram_business_account": {"id": "555"}}, {"id": "P2"}]},
        ("GET", "graph.facebook.com/v26.0/555"): {"id": "555", "username": "page_ig"},
    }, [])
    g = MetaGraph(version="v26.0", token="EAA" + "T" * 30, host="facebook", transport=t)
    accs = await g.discover_accounts()
    assert [(a.ig_user_id, a.username) for a in accs] == [("555", "page_ig")]


async def test_discover_empty_when_nothing_assigned() -> None:
    t = transport({
        ("GET", "graph.facebook.com/v26.0/me/assigned_instagram_accounts"): {"data": []},
        ("GET", "graph.facebook.com/v26.0/me/accounts"): {"data": []},
    }, [])
    g = MetaGraph(version="v26.0", token="EAA" + "T" * 30, host="facebook", transport=t)
    assert await g.discover_accounts() == []


async def test_discover_invalid_token_raises_immediately() -> None:
    t = transport({("GET", "graph.facebook.com/v26.0/me/assigned_instagram_accounts"):
                   (400, {"error": {"code": 190, "message": "Invalid OAuth access token"}})}, [])
    g = MetaGraph(version="v26.0", token="EAA" + "T" * 30, host="facebook", transport=t)
    with pytest.raises(MetaTokenInvalid):
        await g.discover_accounts()


def test_blocked_app_gets_a_clear_explanation() -> None:
    err = classify_error(400, {"error": {"code": 200, "message": "API access blocked."}})
    assert isinstance(err, MetaPermissionError)
    assert "bloklangan" in err.message and "Live" in err.message
async def test_instagram_login_code_becomes_a_long_lived_token() -> None:
    import httpx

    from app.integrations.meta.graph import exchange_instagram_login_code

    calls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(str(req.url.host) + req.url.path)
        if req.url.host == "api.instagram.com":
            body = dict(x.split("=", 1) for x in req.content.decode().split("&"))
            assert body["code"] == "abc" and body["grant_type"] == "authorization_code"
            return httpx.Response(200, json={"data": [{"access_token": "SHORT", "user_id": "1",
                                                       "permissions": "instagram_business_basic"}]})
        assert req.url.params["grant_type"] == "ig_exchange_token"
        assert req.url.params["access_token"] == "SHORT"
        return httpx.Response(200, json={"access_token": "IGAALONG", "token_type": "bearer",
                                         "expires_in": 5184000})

    tok = await exchange_instagram_login_code(app_id="1", app_secret="s", redirect_uri="https://x/cb",
                                              code="abc#_", transport=httpx.MockTransport(handler))
    assert tok["access_token"] == "IGAALONG" and tok["expires_in"] == 5184000
    assert calls == ["api.instagram.com/oauth/access_token", "graph.instagram.com/access_token"]

    def bad(req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error_type": "OAuthException", "code": 400,
                                         "error_message": "Invalid redirect_uri"})

    with pytest.raises(MetaError, match="Invalid redirect_uri"):
        await exchange_instagram_login_code(app_id="1", app_secret="s", redirect_uri="https://x/cb",
                                            code="abc", transport=httpx.MockTransport(bad))


async def test_account_insights_says_why_when_nothing_comes_back() -> None:
    import httpx

    def no_perm(req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"code": 10, "message": "(#10) Application does "
                                                   "not have permission for this action"}})

    g = MetaGraph(version="v26.0", token="t", host="facebook", transport=httpx.MockTransport(no_perm))
    with pytest.raises(MetaPermissionError):
        await g.account_insights("1", since=0, until=1)

    def odd(req: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": 100, "message": "metric not supported"}})

    g = MetaGraph(version="v26.0", token="t", host="facebook", transport=httpx.MockTransport(odd))
    with pytest.raises(MetaError, match="not supported"):
        await g.account_insights("1", since=0, until=1)
