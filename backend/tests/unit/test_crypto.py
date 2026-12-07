import pytest

from app.core.crypto import CryptoError, TokenCipher


def test_roundtrip_and_ciphertext_is_not_plaintext() -> None:
    cipher = TokenCipher(TokenCipher.generate_key())
    token = "IGQVJ-very-secret-token"
    encrypted = cipher.encrypt(token)
    assert token.encode() not in encrypted
    assert cipher.decrypt(encrypted) == token


def test_key_rotation() -> None:
    old, new = TokenCipher.generate_key(), TokenCipher.generate_key()
    old_cipher = TokenCipher(old)
    blob = old_cipher.encrypt("abc")

    rotated_cipher = TokenCipher(f"{new},{old}")
    assert rotated_cipher.decrypt(blob) == "abc"
    rotated = rotated_cipher.rotate(blob)
    assert TokenCipher(new).decrypt(rotated) == "abc"
    with pytest.raises(CryptoError):
        old_cipher.decrypt(rotated)


def test_wrong_key_raises() -> None:
    blob = TokenCipher(TokenCipher.generate_key()).encrypt("abc")
    with pytest.raises(CryptoError):
        TokenCipher(TokenCipher.generate_key()).decrypt(blob)


@pytest.mark.parametrize("keys", ["", " , ", "not-a-fernet-key"])
def test_invalid_key_config(keys: str) -> None:
    with pytest.raises(CryptoError):
        TokenCipher(keys)
