"""Uzbek narration for Reels with the uz-UZ neural voices (Madina / Sardor): free through
edge-tts with no key, or through Azure AI Speech when a key is set; or the owner's own voice
cloned on ElevenLabs (``reels_voice = "mine"``).

Claude writes the words (the post's hook, points and call to action); this only reads them out.
Returns 24 kHz mono 16-bit WAV. If a line fails, that scene just keeps its music.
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


ELEVEN_URL = "https://api.elevenlabs.io/v1"
PCM_RATE = 24000


def voice_ready(settings: Any) -> bool:
    choice = str(getattr(settings, "reels_voice", "off"))
    if choice == "gemini":
        return True  # without a Gemini key it falls back to the free Madina voice
    if choice == "mine":
        return (bool(settings.elevenlabs_api_key.get_secret_value())
                and bool(settings.elevenlabs_voice_id))
    return choice in VOICES  # Azure key if set, otherwise the free Edge voices (no key)


def _azure_ready(settings: Any) -> bool:
    return bool(settings.azure_speech_key.get_secret_value()) and bool(
        settings.azure_speech_region)


async def _to_wav(audio: bytes) -> bytes:
    """Any audio (MP3 from Edge) -> 24 kHz mono 16-bit WAV, the format the Reel mixer takes."""
    import asyncio

    from app.services.media_render import ffmpeg_path

    exe = ffmpeg_path()
    if exe is None:
        raise TTSError("Serverda FFmpeg yo'q")
    proc = await asyncio.create_subprocess_exec(
        exe, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-ac", "1", "-ar",
        str(PCM_RATE), "-sample_fmt", "s16", "-f", "wav", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(proc.communicate(audio), timeout=60)
    if proc.returncode != 0 or not out.startswith(b"RIFF"):
        raise TTSError("Diktor ovozini o'girib bo'lmadi")
    return out


async def _edge_speak(words: str, voice: str) -> bytes:
    """Free narrator, no key: the same uz-UZ neural voices through Microsoft Edge's read-aloud
    service (edge-tts). Unofficial, so it may stop working; an Azure key is the steady path."""
    try:
        import edge_tts
    except ImportError as exc:  # pragma: no cover - installed with the app
        raise TTSError("edge-tts o'rnatilmagan") from exc
    audio = bytearray()
    try:
        async for chunk in edge_tts.Communicate(words, voice, rate="+5%").stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                audio += chunk["data"]
    except Exception as exc:  # network / service change: the Reel keeps its music
        raise TTSError("Bepul diktor xizmati javob bermadi. Keyinroq yana urinadi; doimiy "
                       "ishlashi uchun Azure Speech kalitini kiritish mumkin.") from exc
    if not audio:
        raise TTSError("Bepul diktor ovoz qaytarmadi")
    return await _to_wav(bytes(audio))


def _pcm_to_wav(pcm: bytes, rate: int = PCM_RATE) -> bytes:
    import io
    import wave

    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) - len(pcm) % 2])
    return out.getvalue()


def _eleven_error(status: int, body: str) -> TTSError:
    low = body.lower()
    if "can_not_use_instant_voice_cloning" in low or "subscription" in low:
        return TTSError("Ovoz klonlash ElevenLabs'ning bepul tarifida yo'q: Starter yoki "
                        "undan yuqori tarif kerak.")
    if status == 401 or "invalid_api_key" in low:
        return TTSError("ElevenLabs API kaliti noto'g'ri: API kalitlar → «ElevenLabs API kaliti».")
    if "quota" in low or "credits" in low or status == 429:
        return TTSError("ElevenLabs limiti tugadi (oylik belgilar). Tarifni tekshiring.")
    if "voice_not_found" in low:
        return TTSError("ElevenLabs'da bu ovoz topilmadi: ovozingizni qayta yuklang.")
    return TTSError(f"ElevenLabs xatosi ({status})")


async def _eleven_speak(settings: Any, words: str,
                        transport: httpx.AsyncBaseTransport | None) -> bytes:
    url = f"{ELEVEN_URL}/text-to-speech/{settings.elevenlabs_voice_id}"
    body = {"text": words[:2000], "model_id": settings.elevenlabs_model or "eleven_v3"}
    try:
        async with httpx.AsyncClient(timeout=60.0, transport=transport) as c:
            resp = await c.post(url, params={"output_format": f"pcm_{PCM_RATE}"}, json=body,
                                headers={"xi-api-key": settings.elevenlabs_api_key
                                         .get_secret_value()})
    except httpx.HTTPError as exc:
        raise TTSError("ElevenLabs bilan bog'lanib bo'lmadi") from exc
    if resp.status_code >= 400 or not resp.content:
        raise _eleven_error(resp.status_code, resp.text[:500])
    return _pcm_to_wav(resp.content)


GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"


async def _gemini_speak(settings: Any, words: str,
                        transport: httpx.AsyncBaseTransport | None) -> bytes:
    """Gemini speech generation (Gemini API key from aistudio.google.com)."""
    import base64

    model = (settings.gemini_tts_model or "gemini-3.8-flash-tts").strip()
    body = {
        "contents": [{"parts": [{"text": "O'zbek tilida, iliq va jonli ohangda, aniq talaffuz "
                                          f"bilan o'qing: {words[:1500]}"}]}],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {
                "voiceName": (settings.gemini_tts_voice or "Kore").strip()}}}},
    }
    try:
        async with httpx.AsyncClient(timeout=60.0, transport=transport) as c:
            resp = await c.post(GEMINI_URL.format(model=model), json=body, headers={
                "x-goog-api-key": settings.gemini_api_key.get_secret_value()})
    except httpx.HTTPError as exc:
        raise TTSError("Gemini bilan bog'lanib bo'lmadi") from exc
    if resp.status_code >= 400:
        raise TTSError(f"Gemini ovoz xatosi ({resp.status_code})")
    try:
        part = resp.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
        audio = base64.b64decode(part["data"])
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise TTSError("Gemini ovoz qaytarmadi") from exc
    if audio.startswith(b"RIFF"):
        return audio
    rate = PCM_RATE
    m = re.search(r"rate=(\d+)", str(part.get("mimeType") or ""))
    if m:
        rate = int(m.group(1))
    return _pcm_to_wav(audio, rate)


async def clone_voice(settings: Any, sample: bytes, filename: str, content_type: str, *,
                      transport: httpx.AsyncBaseTransport | None = None) -> str:
    """The owner's recording -> an ElevenLabs voice id (Instant Voice Cloning)."""
    key = settings.elevenlabs_api_key.get_secret_value()
    if not key:
        raise TTSError("Avval API kalitlar → «ElevenLabs API kaliti» ni kiriting va saqlang.")
    try:
        async with httpx.AsyncClient(timeout=120.0, transport=transport) as c:
            resp = await c.post(f"{ELEVEN_URL}/voices/add", headers={"xi-api-key": key},
                                data={"name": "Xasan AI diktor", "remove_background_noise": "true",
                                      "description": "Reels narrator (owner's own voice)"},
                                files={"files": (filename or "voice", sample,
                                                 content_type or "application/octet-stream")})
    except httpx.HTTPError as exc:
        raise TTSError("ElevenLabs bilan bog'lanib bo'lmadi") from exc
    if resp.status_code >= 400:
        raise _eleven_error(resp.status_code, resp.text[:500])
    voice_id = str((resp.json() or {}).get("voice_id") or "")
    if not voice_id:
        raise TTSError("ElevenLabs ovoz ID qaytarmadi")
    return voice_id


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
    if str(settings.reels_voice) == "mine":
        return await _eleven_speak(settings, words, transport)
    if str(settings.reels_voice) == "gemini":
        if settings.gemini_api_key.get_secret_value():
            try:
                return await _gemini_speak(settings, words, transport)
            except TTSError:
                pass  # quota / model change: the free voice still reads the line
        return await _edge_speak(words[:1500], VOICES["madina"])
    voice = VOICES.get(str(settings.reels_voice), VOICES["madina"])
    if not _azure_ready(settings):
        return await _edge_speak(words[:1500], voice)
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


__all__ = ["OUTPUT_FORMAT", "TTSError", "VOICES", "clone_voice", "speakable", "ssml",
           "synthesize", "voice_ready"]
