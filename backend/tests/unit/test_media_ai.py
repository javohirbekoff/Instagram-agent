from __future__ import annotations

import base64
import io
import json

import httpx
import pytest
from PIL import Image

from app.core.config import Settings
from app.integrations import media_ai


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (64, 96), "#336699").save(out, "PNG")
    return out.getvalue()


def _settings(**kw) -> Settings:  # type: ignore[no-untyped-def]
    return Settings(_env_file=None, **kw)  # type: ignore[call-arg]


def test_provider_choice_follows_keys() -> None:
    assert media_ai.image_provider(_settings()) is None
    assert media_ai.image_provider(_settings(gemini_api_key="g")) == "gemini"
    assert media_ai.image_provider(_settings(gemini_api_key="g", openai_api_key="o")) == "openai"
    assert media_ai.image_provider(_settings(openai_api_key="o", ai_image_provider="gemini")) \
        is None
    assert not media_ai.video_ready(_settings(openai_api_key="o"))
    assert media_ai.video_ready(_settings(gemini_api_key="g"))


async def test_openai_image() -> None:
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["body"] = str(req.url), json.loads(req.content)
        seen["auth"] = req.headers["authorization"]
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(_png()).decode()}]})

    gen = await media_ai.generate_image(_settings(openai_api_key="sk-x"), "a cat", aspect="4:5",
                                        transport=httpx.MockTransport(handler))
    assert seen["url"] == media_ai.OPENAI_URL and seen["auth"] == "Bearer sk-x"
    assert seen["body"]["model"] == "gpt-image-1.5" and seen["body"]["size"] == "1024x1536"
    assert gen.data == _png() and gen.provider == "openai"


async def test_gemini_image_and_errors() -> None:
    def ok(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        assert body["generationConfig"]["imageConfig"]["aspectRatio"] == "9:16"
        assert req.headers["x-goog-api-key"] == "g"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "here"}, {"inlineData": {"mimeType": "image/png",
                                              "data": base64.b64encode(_png()).decode()}}]}}]})

    s = _settings(gemini_api_key="g")
    gen = await media_ai.generate_image(s, "x", aspect="9:16", transport=httpx.MockTransport(ok))
    assert "gemini-3.1-flash-image" in gen.model
    for status, word in ((404, "model"), (429, "limit"), (401, "kalit")):
        with pytest.raises(media_ai.MediaGenError, match=word):
            await media_ai.generate_image(s, "x", aspect="4:5", transport=httpx.MockTransport(
                lambda r, st=status: httpx.Response(st, json={"error": {"message": "secret"}})))
    with pytest.raises(media_ai.MediaGenError, match="qaytarmadi"):
        await media_ai.generate_image(s, "x", aspect="4:5", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, json={"candidates": []})))


async def test_omni_video_inline() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        assert req.url.path.endswith("/interactions")
        body = json.loads(req.content)
        assert body["model"] == "gemini-omni-1.1-flash"
        assert body["response_format"] == {"type": "video", "aspect_ratio": "9:16"}
        return httpx.Response(200, json={"steps": [{"type": "model_output", "content": [
            {"type": "video", "mime_type": "video/mp4",
             "data": base64.b64encode(b"MP4DATA").decode()}]}]})

    gen = await media_ai.generate_video(_settings(gemini_api_key="g"), "clip",
                                        transport=httpx.MockTransport(handler))
    assert gen.data == b"MP4DATA" and gen.mime == "video/mp4"


async def test_veo_video_polls_and_downloads() -> None:
    calls = []

    def handler(req: httpx.Request) -> httpx.Response:
        calls.append(req.url.path)
        if req.url.path.endswith(":predictLongRunning"):
            assert json.loads(req.content)["parameters"]["aspectRatio"] == "9:16"
            return httpx.Response(200, json={"name": "operations/op1"})
        if req.url.path.endswith("operations/op1"):
            done = sum(1 for c in calls if c.endswith("op1")) > 1
            return httpx.Response(200, json={"name": "operations/op1", "done": done, "response": {
                "generateVideoResponse": {"generatedSamples": [
                    {"video": {"uri": "https://files.example/v.mp4"}}]}}})
        assert req.headers["x-goog-api-key"] == "g"
        return httpx.Response(200, content=b"VEO")

    gen = await media_ai.generate_video(_settings(gemini_api_key="g", ai_video_model="veo-x"),
                                        "clip", transport=httpx.MockTransport(handler),
                                        poll_every=0)
    assert gen.data == b"VEO" and len([c for c in calls if c.endswith("op1")]) == 2
