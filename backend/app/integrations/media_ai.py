"""AI image and video generation (plain REST via httpx, no vendor SDKs).

* Images: OpenAI Images API (``POST /v1/images/generations``, ``b64_json``) or Gemini image
  models (``generateContent`` with ``responseModalities: ["IMAGE"]``).
* Video: Gemini Omni Flash (``/interactions``, one call) or Veo (``:predictLongRunning`` -> poll
  the operation -> download).

Model ids change often, so every model is a setting (API kalitlar page). Errors never include
response bodies (they can echo prompts); the status code is enough to act on.

Docs:
- https://developers.openai.com/api/docs/guides/image-generation
- https://ai.google.dev/gemini-api/docs/image-generation
- https://ai.google.dev/gemini-api/docs/omni (Gemini Omni Flash video)
- https://ai.google.dev/gemini-api/docs/veo
"""

from __future__ import annotations

import asyncio
import base64
import time
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from app.core.config import Settings
from app.core.errors import AppError

Aspect = Literal["4:5", "9:16"]
OPENAI_URL = "https://api.openai.com/v1/images/generations"
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
_OPENAI_SIZE = {"4:5": "1024x1536", "9:16": "1024x1536"}  # portrait; we crop to the format
MAX_BYTES = 200 * 1024 * 1024


class MediaGenError(AppError):
    code, status_code = "MEDIA_GENERATION_FAILED", 502


@dataclass(frozen=True, slots=True)
class Generated:
    data: bytes
    mime: str
    provider: str
    model: str


def _secret(v: Any) -> str:
    return (v.get_secret_value() if hasattr(v, "get_secret_value") else str(v or "")).strip()


def _check(resp: httpx.Response, what: str) -> None:
    if resp.status_code < 400:
        return
    if resp.status_code in (401, 403):
        raise MediaGenError(f"{what}: API kalit rad etildi yoki ruxsat yo'q (HTTP "
                            f"{resp.status_code})")
    if resp.status_code == 404:
        raise MediaGenError(f"{what}: model topilmadi — API kalitlar sahifasida model nomini "
                            "tekshiring (HTTP 404)")
    if resp.status_code == 429:
        raise MediaGenError(f"{what}: limit yoki balans tugagan (HTTP 429)")
    if resp.status_code == 400:
        raise MediaGenError(f"{what}: so'rov rad etildi — mavzu xavfsizlik filtridan o'tmagan "
                            "bo'lishi mumkin (HTTP 400)")
    raise MediaGenError(f"{what}: xizmat xatosi (HTTP {resp.status_code})")


def image_provider(settings: Settings) -> str | None:
    """Which image provider to use: explicit choice, else the first key that is set."""
    choice = str(getattr(settings, "ai_image_provider", "auto") or "auto")
    has = {"openai": bool(_secret(settings.openai_api_key)),
           "gemini": bool(_secret(settings.gemini_api_key))}
    if choice in has:
        return choice if has[choice] else None
    return next((p for p in ("openai", "gemini") if has[p]), None)


def video_ready(settings: Settings) -> bool:
    return bool(_secret(settings.gemini_api_key)) and bool(settings.ai_video_model.strip())


async def generate_image(settings: Settings, prompt: str, *, aspect: Aspect,
                         transport: httpx.AsyncBaseTransport | None = None) -> Generated:
    provider = image_provider(settings)
    if provider is None:
        raise MediaGenError("AI rasm uchun OpenAI yoki Gemini API kaliti kerak")
    async with httpx.AsyncClient(timeout=180, transport=transport) as c:
        try:
            if provider == "openai":
                model = settings.ai_image_model_openai.strip()
                resp = await c.post(OPENAI_URL, headers={
                    "Authorization": f"Bearer {_secret(settings.openai_api_key)}"}, json={
                    "model": model, "prompt": prompt, "n": 1, "size": _OPENAI_SIZE[aspect]})
                _check(resp, "OpenAI rasm")
                b64 = ((resp.json().get("data") or [{}])[0]).get("b64_json")
            else:
                model = settings.ai_image_model_gemini.strip()
                resp = await c.post(
                    f"{GEMINI_BASE}/models/{model}:generateContent",
                    headers={"x-goog-api-key": _secret(settings.gemini_api_key)},
                    json={"contents": [{"parts": [{"text": prompt}]}],
                          "generationConfig": {"responseModalities": ["IMAGE"],
                                               "imageConfig": {"aspectRatio": aspect}}})
                _check(resp, "Gemini rasm")
                b64 = None
                for cand in resp.json().get("candidates") or []:
                    for part in (cand.get("content") or {}).get("parts") or []:
                        inline = part.get("inlineData") or part.get("inline_data")
                        if inline and inline.get("data"):
                            b64 = inline["data"]
                            break
                    if b64:
                        break
        except httpx.HTTPError as exc:
            raise MediaGenError(f"AI rasm xizmatiga ulanib bo'lmadi ({type(exc).__name__})") \
                from exc
    if not b64:
        raise MediaGenError("AI rasm qaytarmadi (xavfsizlik filtri yoki bo'sh javob)")
    try:
        data = base64.b64decode(b64)
    except ValueError as exc:
        raise MediaGenError("AI noto'g'ri rasm qaytardi") from exc
    return Generated(data, "image/png", provider, model)


def _find_video(node: Any) -> dict[str, Any] | None:
    """First {"type": "video", "data"|"uri": ...} anywhere in an interactions response."""
    if isinstance(node, dict):
        if node.get("type") == "video" and (node.get("data") or node.get("uri")):
            return node
        for v in node.values():
            found = _find_video(v)
            if found:
                return found
    elif isinstance(node, list):
        for v in node:
            found = _find_video(v)
            if found:
                return found
    return None


async def generate_video(settings: Settings, prompt: str, *, seconds: int = 8,
                         transport: httpx.AsyncBaseTransport | None = None,
                         poll_every: float = 10.0, max_wait: float = 600.0) -> Generated:
    """Vertical (9:16) clip from a text prompt. Gemini Omni models answer in one call
    (``/interactions``); Veo models are long-running (``:predictLongRunning`` + polling)."""
    key = _secret(settings.gemini_api_key)
    model = settings.ai_video_model.strip()
    if not key or not model:
        raise MediaGenError("AI video uchun Gemini API kaliti kerak")
    headers = {"x-goog-api-key": key}
    started = time.monotonic()
    async with httpx.AsyncClient(timeout=max_wait, transport=transport,
                                 follow_redirects=True) as c:
        try:
            if model.startswith("gemini-"):
                resp = await c.post(f"{GEMINI_BASE}/interactions", headers=headers, json={
                    "model": model, "input": prompt,
                    "response_format": {"type": "video", "aspect_ratio": "9:16"}})
                _check(resp, "AI video")
                video = _find_video(resp.json())
                if not video:
                    raise MediaGenError("AI video qaytarmadi (xavfsizlik filtri bo'lishi mumkin)")
                if video.get("data"):
                    try:
                        data = base64.b64decode(video["data"])
                    except ValueError as exc:
                        raise MediaGenError("AI noto'g'ri video qaytardi") from exc
                    return _video(data, model)
                uri = str(video["uri"])
            else:
                resp = await c.post(f"{GEMINI_BASE}/models/{model}:predictLongRunning",
                                    headers=headers, json={
                                        "instances": [{"prompt": prompt}],
                                        "parameters": {"aspectRatio": "9:16",
                                                       "durationSeconds": str(seconds),
                                                       "numberOfVideos": 1}})
                _check(resp, "AI video")
                op = resp.json()
                name = str(op.get("name") or "")
                while not op.get("done"):
                    if not name or time.monotonic() - started > max_wait:
                        raise MediaGenError("AI video juda uzoq tayyorlandi — keyinroq qayta "
                                            "uriniladi")
                    await asyncio.sleep(poll_every)
                    resp = await c.get(f"{GEMINI_BASE}/{name}", headers=headers)
                    _check(resp, "AI video")
                    op = resp.json()
                if op.get("error"):
                    raise MediaGenError("AI video yaratilmadi (xizmat xatosi yoki xavfsizlik "
                                        "filtri)")
                samples = (((op.get("response") or {}).get("generateVideoResponse") or {})
                           .get("generatedSamples") or [])
                uri = ((samples[0] if samples else {}).get("video") or {}).get("uri")
                if not uri:
                    raise MediaGenError("AI video qaytarmadi (xavfsizlik filtri bo'lishi mumkin)")
            dl = await c.get(uri, headers=headers)
            _check(dl, "AI video yuklab olish")
        except httpx.HTTPError as exc:
            raise MediaGenError(f"AI video xizmatiga ulanib bo'lmadi ({type(exc).__name__})") \
                from exc
    return _video(dl.content, model)


def _video(data: bytes, model: str) -> Generated:
    if not data or len(data) > MAX_BYTES:
        raise MediaGenError("AI video fayli bo'sh yoki juda katta")
    return Generated(data, "video/mp4", "gemini", model)


__all__ = ["Generated", "MediaGenError", "generate_image", "generate_video", "image_provider",
           "video_ready"]
