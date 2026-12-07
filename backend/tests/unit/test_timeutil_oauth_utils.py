import base64
import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from app.core.oauth_utils import hash_token, pkce_pair, random_token, safe_next_path
from app.core.timeutil import is_due, to_local, to_utc


def test_tashkent_conversion() -> None:
    local = datetime(2026, 12, 7, 18, 0)  # naive -> Asia/Tashkent (UTC+5)
    utc = to_utc(local)
    assert utc == datetime(2026, 12, 7, 13, 0, tzinfo=UTC)
    assert to_local(utc).hour == 18


def test_never_due_early() -> None:
    at = datetime(2026, 12, 7, 13, 0, tzinfo=UTC)
    assert not is_due(at, now=at - timedelta(seconds=1))
    assert is_due(at, now=at)
    with pytest.raises(ValueError):
        is_due(datetime(2026, 12, 7))


def test_pkce_s256() -> None:
    verifier, challenge = pkce_pair()
    assert 43 <= len(verifier) <= 128
    expected = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge == expected.decode()


def test_random_tokens_unique() -> None:
    assert len({random_token() for _ in range(100)}) == 100


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/calendar?d=1", "/calendar?d=1"),
        (None, "/"),
        ("", "/"),
        ("https://evil.com", "/"),
        ("//evil.com", "/"),
        ("/\\evil.com", "/"),
        ("javascript:alert(1)", "/"),
        ("/ok\r\nSet-Cookie:x", "/"),
    ],
)
def test_safe_next_path(value: str | None, expected: str) -> None:
    assert safe_next_path(value) == expected


def test_hash_token_is_stable_and_not_identity() -> None:
    assert hash_token("abc") == hash_token("abc") != "abc"
