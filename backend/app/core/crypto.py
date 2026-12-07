"""Symmetric encryption for OAuth tokens and secret settings (MultiFernet, key rotation)."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class CryptoError(Exception):
    pass


class TokenCipher:
    """``keys`` = comma separated Fernet keys. The first key encrypts; all keys decrypt."""

    def __init__(self, keys: str) -> None:
        parsed = [k.strip() for k in keys.split(",") if k.strip()]
        if not parsed:
            raise CryptoError("TOKEN_ENCRYPTION_KEYS is empty")
        try:
            self._fernets = [Fernet(k.encode()) for k in parsed]
        except (ValueError, TypeError) as exc:
            raise CryptoError("TOKEN_ENCRYPTION_KEYS contains an invalid Fernet key") from exc
        self._multi = MultiFernet(self._fernets)

    @property
    def active_key_version(self) -> int:
        """Version stored with each ciphertext; equals number of configured keys (newest first)."""
        return len(self._fernets)

    def encrypt(self, plaintext: str) -> bytes:
        return self._multi.encrypt(plaintext.encode("utf-8"))

    def decrypt(self, ciphertext: bytes) -> str:
        try:
            return self._multi.decrypt(ciphertext).decode("utf-8")
        except InvalidToken as exc:
            raise CryptoError("Unable to decrypt value (wrong or rotated-out key)") from exc

    def rotate(self, ciphertext: bytes) -> bytes:
        """Re-encrypt with the current primary key."""
        try:
            return self._multi.rotate(ciphertext)
        except InvalidToken as exc:
            raise CryptoError("Unable to rotate value") from exc

    @staticmethod
    def generate_key() -> str:
        return Fernet.generate_key().decode()
