"""connect_with_token picks the Graph host from the token prefix and keeps the meaningful error."""

from __future__ import annotations

import pytest

from app.core.errors import ValidationFailed
from app.integrations.meta.graph import MetaGraph, MetaTokenInvalid
from app.services import instagram_service as svc


class _S:
    meta_graph_api_version = "v24.0"


def test_hosts_for_token() -> None:
    assert svc._hosts_for_token("EAAB123") == ("facebook", "instagram")
    assert svc._hosts_for_token("IGAA123") == ("instagram",)
    assert svc._hosts_for_token("xyz") == ("facebook", "instagram")


async def test_facebook_token_with_no_instagram_gives_clear_message(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    hosts: list[str] = []

    async def discover(self: MetaGraph):  # type: ignore[no-untyped-def]
        hosts.append(self.host)
        if self.host == "instagram":
            raise MetaTokenInvalid("Cannot parse access token")
        return []

    monkeypatch.setattr(MetaGraph, "discover_accounts", discover)
    with pytest.raises(ValidationFailed, match="biriktirilmagan"):
        await svc.connect_with_token(None, _S(), " EAA" + "x" * 40 + "\r\n  yy ")  # type: ignore[arg-type]
    assert hosts == ["facebook", "instagram"]


async def test_whitespace_is_removed_and_first_error_kept(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    seen: list[tuple[str, str]] = []

    async def discover(self: MetaGraph):  # type: ignore[no-untyped-def]
        seen.append((self.host, self._token))
        raise MetaTokenInvalid(f"bad on {self.host}")

    monkeypatch.setattr(MetaGraph, "discover_accounts", discover)
    with pytest.raises(MetaTokenInvalid, match="bad on facebook"):
        await svc.connect_with_token(None, _S(), "abc def\n" + "z" * 30)  # type: ignore[arg-type]
    assert [h for h, _ in seen] == ["facebook", "instagram"]
    assert all(" " not in t and "\n" not in t for _, t in seen)
