"""AI image and video generation.

* **Claude (no API key)**: the connected Claude (Pro/Max subscription via Claude Code) draws a
  vector illustration as SVG; we sanitise it and rasterise it with CairoSVG. For Reels it draws
  3 scenes that FFmpeg animates (slow zoom + cross-fades). This is the default when no image
  API key is set.

The paid services below are optional (plain REST via httpx, no vendor SDKs):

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
from pydantic import BaseModel, Field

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


def claude_ready(settings: Settings) -> bool:
    """True when an AI writer is connected (Claude subscription first) to draw SVG art."""
    from app.integrations.llm.registry import provider_statuses

    return any(st.connected for st in provider_statuses(settings))


def image_provider(settings: Settings) -> str | None:
    """Which image maker to use: the explicit choice, else a paid key if one is set, else
    Claude drawing (no key needed)."""
    choice = str(getattr(settings, "ai_image_provider", "auto") or "auto")
    has = {"openai": bool(_secret(settings.openai_api_key)),
           "gemini": bool(_secret(settings.gemini_api_key))}
    if choice in has:
        return choice if has[choice] else None
    if choice == "claude":
        return "claude" if claude_ready(settings) else None
    return next((p for p in ("openai", "gemini") if has[p]), None) or (
        "claude" if claude_ready(settings) else None)


def video_provider(settings: Settings) -> str | None:
    from app.services.media_render import ffmpeg_path

    if ffmpeg_path() is None:
        return None
    choice = str(getattr(settings, "ai_image_provider", "auto") or "auto")
    if choice != "claude" and _secret(settings.gemini_api_key) and settings.ai_video_model.strip():
        return "gemini"
    return "claude" if claude_ready(settings) else None


def video_ready(settings: Settings) -> bool:
    return video_provider(settings) is not None


# ------------------------------------------------------------------ Claude draws SVG
SVG_RULES = (
    "You are a top illustrator. Draw ONE complete, beautiful SVG illustration for Instagram.\n"
    "Requirements:\n"
    "- Root <svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 {w} {h}\">, fill the whole "
    "canvas (background first).\n"
    "- Modern flat/semi-flat vector style like premium editorial illustrations: rich linear and "
    "radial gradients, layered shapes for depth, soft shadows (opacity), a harmonious palette of "
    "4-6 colours, stylised people/objects/places that clearly show the scene. At least 40 "
    "shapes; smooth <path> curves, not just rectangles.\n"
    "- The lower 40% is covered by a headline later: keep it calmer (background, floor, soft "
    "shapes), put the main subject in the upper/middle part.\n"
    "- ABSOLUTELY NO text, letters, numbers or <text> elements. No <image>, <script>, "
    "<foreignObject>, <style> with @import, external URLs or fonts. Only inline SVG shapes, "
    "gradients, <defs>, <g>, <use href=\"#id\">, filters (feGaussianBlur, feDropShadow).\n"
    "- Keep it under 60 KB.\n"
)


class SvgArt(BaseModel):
    svg: str = Field(min_length=100, max_length=150_000, description="the complete <svg> document")


class SvgScenes(BaseModel):
    scenes: list[str] = Field(min_length=2, max_length=4,
                              description="2-4 complete <svg> documents, one per scene, same style")


_BAD_TAGS = {"script", "foreignobject", "image", "iframe", "audio", "video", "object", "embed"}


def sanitize_svg(svg: str, size: tuple[int, int]) -> bytes:
    """Keep only safe, self-contained SVG: no scripts, external references or entities."""
    import xml.etree.ElementTree as ET

    text = svg.strip()
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise MediaGenError("SVG ichida ruxsat etilmagan DOCTYPE bor")
    start = text.find("<svg")
    end = text.rfind("</svg>")
    if start < 0 or end < 0:
        raise MediaGenError("Claude to'liq SVG rasm qaytarmadi")
    text = text[start:end + 6]
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise MediaGenError("Claude chizgan SVG buzilgan (XML xatosi)") from exc

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower()

    if local(root.tag) != "svg":
        raise MediaGenError("SVG ildiz elementi topilmadi")
    for parent in list(root.iter()):
        for child in list(parent):
            if local(child.tag) in _BAD_TAGS:
                parent.remove(child)
        for attr in list(parent.attrib):
            name, value = local(attr), parent.attrib[attr].strip()
            external_url = "url(" in value and "url(#" not in value.replace(" ", "")
            if name.startswith("on") or (name == "href" and not value.startswith("#")) \
                    or external_url or "javascript:" in value.lower():
                del parent.attrib[attr]
        if local(parent.tag) == "style" and parent.text and ("@import" in parent.text
                                                              or "url(http" in parent.text):
            parent.text = ""
    w, h = size
    root.set("width", str(w))
    root.set("height", str(h))
    if "viewBox" not in root.attrib:
        root.set("viewBox", f"0 0 {w} {h}")
    root.set("preserveAspectRatio", "xMidYMid slice")
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    return ET.tostring(root, encoding="utf-8")


def rasterize_svg(svg: bytes, size: tuple[int, int]) -> bytes:
    try:
        from cairosvg.surface import PNGSurface
    except (ImportError, OSError) as exc:  # missing libcairo
        raise MediaGenError("Serverda SVG chizish kutubxonasi (cairo) yo'q") from exc

    def no_fetch(url: str, *args: Any, **kw: Any) -> dict[str, Any]:
        raise ValueError(f"external resource blocked: {url[:60]}")

    try:
        # sanitize_svg already drops external references; the fetcher is a second lock
        out = PNGSurface.convert(bytestring=svg, output_width=size[0], output_height=size[1],
                                 url_fetcher=no_fetch, unsafe=False)
        return bytes(out)
    except Exception as exc:
        raise MediaGenError(f"SVG rasmga aylantirilmadi ({type(exc).__name__})") from exc


async def claude_art(settings: Settings, prompt: str, *, size: tuple[int, int],
                     llm: Any = None) -> Generated:
    from app.integrations.llm.registry import get_llm
    from app.integrations.llm.structured import generate_structured

    model = llm or get_llm(settings)
    out = (await generate_structured(
        model, schema=SvgArt, system=SVG_RULES.format(w=size[0], h=size[1]),
        user="SCENE BRIEF (draw it as an illustration, not a photo):\n" + prompt,
        max_tokens=32000, max_retries=settings.ai_max_retries)).value
    png = await asyncio.to_thread(rasterize_svg, sanitize_svg(out.svg, size), size)
    return Generated(png, "image/png", "claude", str(getattr(model, "model", "claude")))


async def claude_scenes(settings: Settings, prompt: str, *, llm: Any = None) -> list[bytes]:
    from app.integrations.llm.registry import get_llm
    from app.integrations.llm.structured import generate_structured

    size = (1080, 1920)
    model = llm or get_llm(settings)
    out = (await generate_structured(
        model, schema=SvgScenes, system=SVG_RULES.format(w=size[0], h=size[1])
        + "- Return 3 scenes that tell a tiny story in order, same characters, palette and style."
          "\n",
        user="VIDEO BRIEF (draw it as illustrated scenes, not photos):\n" + prompt,
        max_tokens=48000, max_retries=settings.ai_max_retries)).value
    pngs = []
    for svg in out.scenes[:4]:
        try:
            pngs.append(await asyncio.to_thread(rasterize_svg, sanitize_svg(svg, size), size))
        except MediaGenError:
            continue  # one broken scene is skipped, not fatal
    if len(pngs) < 2:
        raise MediaGenError("Claude video uchun yetarli sahna chizmadi")
    return pngs


async def generate_image(settings: Settings, prompt: str, *, aspect: Aspect,
                         transport: httpx.AsyncBaseTransport | None = None) -> Generated:
    provider = image_provider(settings)
    if provider is None:
        raise MediaGenError("AI rasm uchun Claude obunasi yoki OpenAI/Gemini kaliti kerak")
    if provider == "claude":
        return await claude_art(settings, prompt,
                                size=(1080, 1920) if aspect == "9:16" else (1080, 1350))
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
    if video_provider(settings) == "claude":
        from app.services.media_render import RenderError, render_slideshow

        try:
            clip = await render_slideshow(await claude_scenes(settings, prompt))
        except RenderError as exc:
            raise MediaGenError(exc.message) from exc
        return Generated(clip, "video/mp4", "claude", "svg-scenes")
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


__all__ = ["Generated", "MediaGenError", "claude_art", "claude_ready", "claude_scenes",
           "generate_image", "generate_video", "image_provider", "rasterize_svg", "sanitize_svg",
           "video_provider", "video_ready"]
