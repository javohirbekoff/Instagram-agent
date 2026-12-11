"""Reels/Story containers and insights parsing against a fake Graph API (no real Meta calls)."""

from __future__ import annotations

from urllib.parse import parse_qs

import pytest

httpx = pytest.importorskip("httpx")

from app.integrations.meta.graph import MetaGraph, MetaTokenInvalid  # noqa: E402

BASE = "graph.facebook.com/v26.0"


def _graph(handler) -> MetaGraph:  # type: ignore[no-untyped-def]
    return MetaGraph(version="v26.0", token="T" * 30, host="facebook",
                     transport=httpx.MockTransport(handler))


async def test_reel_container_sends_video_and_share_to_feed() -> None:
    seen: list[dict[str, list[str]]] = []

    def h(req: httpx.Request) -> httpx.Response:
        assert req.url.host + req.url.path == f"{BASE}/178/media"
        seen.append(parse_qs(req.content.decode()))
        return httpx.Response(200, json={"id": "C9"})

    cid = await _graph(h).create_reel_container("178", video_url="https://x/v.mp4", caption="Hi")
    assert cid == "C9"
    body = seen[0]
    assert body["media_type"] == ["REELS"] and body["video_url"] == ["https://x/v.mp4"]
    assert body["share_to_feed"] == ["true"] and body["caption"] == ["Hi"]


async def test_story_container_has_no_caption() -> None:
    seen: list[dict[str, list[str]]] = []

    def h(req: httpx.Request) -> httpx.Response:
        seen.append(parse_qs(req.content.decode()))
        return httpx.Response(200, json={"id": "S1"})

    assert await _graph(h).create_story_container("178", image_url="https://x/s.jpg") == "S1"
    assert seen[0]["media_type"] == ["STORIES"] and "caption" not in seen[0]


async def test_insights_parse_both_shapes() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"data": [
            {"name": "reach", "values": [{"value": 120}]},
            {"name": "views", "total_value": {"value": 300}},
            {"name": "saved", "values": [{"value": None}]},
        ]})

    out = await _graph(h).media_insights("M1", ["reach", "views", "saved"])
    assert out == {"reach": 120.0, "views": 300.0}  # missing values are never invented


async def test_insights_skip_metric_meta_rejects() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        metric = req.url.params["metric"]
        if "," in metric or metric == "views":
            return httpx.Response(400, json={"error": {"code": 100, "message": "bad metric"}})
        return httpx.Response(200, json={"data": [{"name": metric, "values": [{"value": 5}]}]})

    out = await _graph(h).media_insights("M1", ["reach", "views", "likes"])
    assert out == {"reach": 5.0, "likes": 5.0}


async def test_insights_token_invalid_raises() -> None:
    def h(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": 190, "message": "expired"}})

    with pytest.raises(MetaTokenInvalid):
        await _graph(h).media_insights("M1", ["reach"])
