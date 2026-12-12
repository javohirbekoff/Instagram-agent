"""Uzbek narration for Reels: Azure AI Speech neural voices (uz-UZ-MadinaNeural / SardorNeural).

Claude writes the words (the post's hook, points and call to action); this only reads them out.
Returns 24 kHz mono 16-bit WAV. No key = no narrator (the Reel keeps its music).
"""

from __future__ import annotations

import re
from typing import Any
from xml.sax.saxutils import escape

import httpx

from app.core.errors import AppError

VOICES = {"madina": "uz-UZ-MadinaNeural", "sardor": "uz-UZ-SardorNeural"}
OUTPUT_FORMAT = "riff-24khz-16bit-mono-pcm"

_EMOJI = re.compile("[\U0001f000-\U0001faff☀-➿️‍]")


class TTSError(AppError):
    code, status_code = "TTS_ERROR", 502


def voice_ready(settings: Any) -> bool:
    return (str(getattr(settings, "reels_voice", "off")) in VOICES
            and bool(settings.azure_speech_key.get_secret_value())
            and bool(settings.azure_speech_region))


def speakable(text: str) -> str:
    """What the narrator should say: no emoji, hashtags, @handles or links."""
    t = _EMOJI.sub(" ", text)
    t = re.sub(r"https?://\S+|[#@][\w.]+", " ", t)
    t = t.replace("→", ",").replace("•", ",").replace("—", ", ")
    t = re.sub(r"\s+", " ", t)
    return re.sub(r"\s+([,.!?])", r"\1", t).strip(" ,")


def ssml(text: str, voice: str) -> str:
    return ("<speak version='1.0' xml:lang='uz-UZ'>"
            f"<voice name='{voice}'><prosody rate='+5%'>{escape(text)}</prosody></voice></speak>")


async def synthesize(settings: Any, text: str, *,
                     transport: httpx.AsyncBaseTransport | None = None) -> bytes:
    """One line of narration as WAV bytes."""
    words = speakable(text)
    if not words:
        raise TTSError("Diktor uchun matn bo'sh")
    voice = VOICES.get(str(settings.reels_voice), VOICES["madina"])
    region = str(settings.azure_speech_region).strip().lower()
    url = f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"
    headers = {"Ocp-Apim-Subscription-Key": settings.azure_speech_key.get_secret_value(),
               "Content-Type": "application/ssml+xml", "X-Microsoft-OutputFormat": OUTPUT_FORMAT,
               "User-Agent": "xasan-ai"}
    try:
        async with httpx.AsyncClient(timeout=30.0, transport=transport) as c:
            resp = await c.post(url, content=ssml(words[:1500], voice).encode(), headers=headers)
    except httpx.HTTPError as exc:
        raise TTSError("Azure Speech bilan bog'lanib bo'lmadi. Region nomini tekshiring "
                       f"({region}).") from exc
    if resp.status_code in (401, 403):
        raise TTSError("Azure Speech kaliti yoki region noto'g'ri: API kalitlar → «Azure Speech "
                       "kaliti» va «Azure Speech region» ni tekshiring.")
    if resp.status_code == 429:
        raise TTSError("Azure Speech limiti tugadi (bepul tarif: oyiga 500 000 belgi).")
    if resp.status_code >= 400 or not resp.content.startswith(b"RIFF"):
        raise TTSError(f"Azure Speech xatosi ({resp.status_code})")
    return resp.content


__all__ = ["OUTPUT_FORMAT", "TTSError", "VOICES", "speakable", "ssml", "synthesize",
           "voice_ready"]
