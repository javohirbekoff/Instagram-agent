"""Provider-agnostic OAuth helpers (state, nonce, PKCE, safe redirects). Standard library only."""

from __future__ import annotations

import base64
import hashlib
import secrets
from urllib.parse import urlsplit


def random_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def pkce_pair() -> tuple[str, str]:
    """Return (code_verifier, code_challenge) for S256 PKCE (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)[:128]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def safe_next_path(value: str | None, default: str = "/") -> str:
    """Allow only same-site relative paths ("/x"), rejecting open redirects like //evil or /\\evil."""
    if not value:
        return default
    if not value.startswith("/") or value.startswith("//") or value.startswith("/\\"):
        return default
    parts = urlsplit(value)
    if parts.scheme or parts.netloc:
        return default
    if any(ch in value for ch in ("\r", "\n", "\t")):
        return default
    return value


def hash_token(value: str) -> str:
    """Store only hashes of bearer-like identifiers (session IDs) in Redis."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
