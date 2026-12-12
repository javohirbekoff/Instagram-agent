"""Uzbek Reels narrator: Azure AI Speech request, text cleanup, errors."""

from __future__ import annotations

import io
import math
import wave
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from app.integrations import tts


def _settings(**kw):  # type: ignore[no-untyped-def]
    base = {"reels_voice": "madina", "azure_speech_key": SecretStr("k-123"),
            "azure_speech_region": "eastus"}
    base.update(kw)
    return SimpleNamespace(**base)


def _wav(seconds: float, rate: int = 24000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(int(8000 * math.sin(i / 10)).to_bytes(2, "little", signed=True)
                               for i in range(int(seconds * rate))))
    return out.getvalue()


def test_speakable_drops_emoji_tags_and_links() -> None:
    assert tts.speakable("🔥 Ertalab #odat @brand https://x.uz uchun — 3 qadam") == \
        "Ertalab uchun, 3 qadam"
    assert "&lt;" in tts.ssml("a < b", "uz-UZ-SardorNeural")


def test_voice_ready_needs_key_region_and_voice() -> None:
    assert tts.voice_ready(_settings())
    assert not tts.voice_ready(_settings(reels_voice="off"))
    assert not tts.voice_ready(_settings(azure_speech_key=SecretStr("")))
    assert not tts.voice_ready(_settings(azure_speech_region=""))


async def test_synthesize_sends_uzbek_ssml() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(url=str(request.url), key=request.headers["Ocp-Apim-Subscription-Key"],
                    fmt=request.headers["X-Microsoft-OutputFormat"], body=request.content.decode())
        return httpx.Response(200, content=_wav(0.5))

    data = await tts.synthesize(_settings(reels_voice="sardor"), "Salom, do'stlar! 👋",
                                transport=httpx.MockTransport(handler))
    assert data.startswith(b"RIFF")
    assert seen["url"] == "https://eastus.tts.speech.microsoft.com/cognitiveservices/v1"
    assert seen["key"] == "k-123" and seen["fmt"] == tts.OUTPUT_FORMAT
    assert "uz-UZ-SardorNeural" in seen["body"] and "Salom, do'stlar!" in seen["body"]
    assert "👋" not in seen["body"]


async def test_wrong_key_says_where_to_fix() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(401))
    with pytest.raises(tts.TTSError, match="Azure Speech kaliti"):
        await tts.synthesize(_settings(), "Salom", transport=transport)


async def test_no_key_means_music_only() -> None:
    from app.services.autopilot import narrate

    voices, err = await narrate(_settings(azure_speech_key=SecretStr("")), ["a", "b"])  # type: ignore[arg-type]
    assert voices == [None, None] and err is None


async def test_one_failed_line_does_not_stop_the_reel(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.services.autopilot import narrate

    async def fake(settings, text, **kw):  # type: ignore[no-untyped-def]
        if text == "bad":
            raise tts.TTSError("Azure Speech limiti tugadi")
        return _wav(0.4)

    monkeypatch.setattr(tts, "synthesize", fake)
    voices, err = await narrate(_settings(), ["ok", "bad"])  # type: ignore[arg-type]
    assert voices[0] and voices[1] is None and err and "limiti" in err


def _mine(**kw):  # type: ignore[no-untyped-def]
    return _settings(reels_voice="mine", elevenlabs_api_key=SecretStr("el-key"),
                     elevenlabs_voice_id="abcDEF123456", elevenlabs_model="eleven_v3", **kw)


async def test_own_voice_reads_through_elevenlabs() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json as _json

        seen.update(url=str(request.url), key=request.headers["xi-api-key"],
                    body=_json.loads(request.content))
        return httpx.Response(200, content=b"\x01\x00" * 2400)  # 0.1 s of raw PCM

    assert tts.voice_ready(_mine())
    data = await tts.synthesize(_mine(), "Salom #tag", transport=httpx.MockTransport(handler))
    assert data.startswith(b"RIFF")
    assert seen["url"].startswith("https://api.elevenlabs.io/v1/text-to-speech/abcDEF123456")
    assert "output_format=pcm_24000" in seen["url"] and seen["key"] == "el-key"
    assert seen["body"] == {"text": "Salom", "model_id": "eleven_v3"}


async def test_clone_voice_returns_id_and_explains_plan_errors() -> None:
    def ok(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/voices/add" and b"multipart" in \
            request.headers["content-type"].encode()
        return httpx.Response(200, json={"voice_id": "newVoice12345"})

    assert await tts.clone_voice(_mine(), b"x" * 100, "me.m4a", "audio/mp4",
                                 transport=httpx.MockTransport(ok)) == "newVoice12345"

    def free(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"detail": {"status": "can_not_use_instant_voice_cloning"}})

    with pytest.raises(tts.TTSError, match="Starter"):
        await tts.clone_voice(_mine(), b"x", "a.mp3", "audio/mpeg",
                              transport=httpx.MockTransport(free))
    with pytest.raises(tts.TTSError, match="ElevenLabs API kaliti"):
        await tts.clone_voice(_settings(elevenlabs_api_key=SecretStr("")), b"x", "a", "audio/mpeg")
