"""«Fayldan qo'shish»: a file's text is appended to «Agent biladigan ma'lumotlar»."""

from __future__ import annotations

import pytest

from tests.integration.test_dashboard_flow import _admin

pytestmark = pytest.mark.db


async def _knowledge(client) -> str:  # type: ignore[no-untyped-def]
    keys = {f["key"]: f for f in (await client.get("/api/v1/settings/keys")).json()["fields"]}
    return keys["replies_knowledge"]["value"] or ""


async def test_file_appends_to_knowledge(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    r = await client.put("/api/v1/settings/keys", headers=h,
                         json={"values": {"replies_knowledge": "Manzil: Chilonzor 5"}})
    assert r.status_code == 200, r.text

    faq = "Savol: Narxi qancha?\nJavob: 450 000 so'm <oylik>\n".encode()
    r = await client.post("/api/v1/settings/knowledge-file", headers=h,
                          files={"file": ("faq.txt", faq, "text/plain")})
    assert r.status_code == 200, r.text
    text = await _knowledge(client)
    assert text.startswith("Manzil: Chilonzor 5\n\nSavol: Narxi qancha?")
    assert "(oylik)" in text and "<" not in text

    r = await client.post("/api/v1/settings/knowledge-file", headers=h,
                          files={"file": ("x.exe", b"MZ" * 100, "application/octet-stream")})
    assert r.status_code == 400


async def test_long_knowledge_is_accepted_but_capped(app_client) -> None:  # type: ignore[no-untyped-def]
    client, google = app_client
    h = await _admin(client, google)
    big = ("Savol: Yetkazib berasizmi? Javob: Ha, butun O'zbekiston bo'ylab.\n" * 300)[:20_000]
    r = await client.put("/api/v1/settings/keys", headers=h,
                         json={"values": {"replies_knowledge": big}})
    assert r.status_code == 200, r.text
    assert len(await _knowledge(client)) > 19_000

    r = await client.post("/api/v1/settings/knowledge-file", headers=h,
                          files={"file": ("big.txt", b"a" * 15_000, "text/plain")})
    assert r.status_code == 400
    assert "chegara" in r.text
