"""«Ovozimni yuklash»: the owner's recording becomes the Reels narrator."""

from __future__ import annotations

import pytest

from app.integrations import tts
from tests.integration.test_dashboard_flow import _admin

pytestmark = pytest.mark.db


async def test_upload_clones_voice_and_switches_narrator(app_client, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    seen = {}

    async def fake_clone(settings, sample, filename, kind, **kw):  # type: ignore[no-untyped-def]
        seen.update(size=len(sample), kind=kind)
        return "clonedVoice123"

    monkeypatch.setattr(tts, "clone_voice", fake_clone)
    files = {"file": ("men.m4a", b"a" * 30_000, "audio/mp4")}
    r = await client.post("/api/v1/settings/voice-sample", headers=h, files=files)
    assert r.status_code == 200, r.text
    assert seen == {"size": 30_000, "kind": "audio/mp4"}
    keys = {f["key"]: f for f in (await client.get("/api/v1/settings/keys")).json()["fields"]}
    assert keys["elevenlabs_voice_id"]["value"] == "clonedVoice123"
    assert keys["reels_voice"]["value"] == "mine"

    r = await client.post("/api/v1/settings/voice-sample", headers=h,
                          files={"file": ("x.txt", b"a" * 30_000, "text/plain")})
    assert r.status_code == 400
