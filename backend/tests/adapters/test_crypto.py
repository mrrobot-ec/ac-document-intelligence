"""AES-256-GCM token encryption: roundtrip, tamper detection, wrong-key rejection."""
from __future__ import annotations

import pytest

from app.adapters.crypto import decrypt_token, encrypt_token
from app.core.errors import InvalidInputError

KEY = "11" * 32
OTHER_KEY = "22" * 32


def test_roundtrip_recovers_plaintext() -> None:
    plain = "ya29.super-secret-refresh-token"
    blob = encrypt_token(plain, KEY)
    assert isinstance(blob, bytes)
    assert decrypt_token(blob, KEY) == plain


def test_roundtrip_unicode() -> None:
    plain = "tökën-ünïcodé-😀"
    assert decrypt_token(encrypt_token(plain, KEY), KEY) == plain


def test_layout_is_nonce_ciphertext_tag() -> None:
    # nonce(12) || ciphertext || tag(16); for plaintext of length N the blob is 12+N+16.
    plain = "abcdef"  # 6 bytes
    blob = encrypt_token(plain, KEY)
    assert len(blob) == 12 + len(plain.encode()) + 16


def test_nonce_is_random_per_call() -> None:
    plain = "same-plaintext"
    a = encrypt_token(plain, KEY)
    b = encrypt_token(plain, KEY)
    assert a != b  # random nonce ⇒ distinct ciphertexts
    assert decrypt_token(a, KEY) == decrypt_token(b, KEY) == plain


def test_tamper_raises() -> None:
    blob = bytearray(encrypt_token("secret", KEY))
    blob[-1] ^= 0x01  # flip a bit in the auth tag
    with pytest.raises(InvalidInputError):
        decrypt_token(bytes(blob), KEY)


def test_tamper_ciphertext_raises() -> None:
    blob = bytearray(encrypt_token("secret-data-here", KEY))
    blob[15] ^= 0xFF  # flip a ciphertext byte
    with pytest.raises(InvalidInputError):
        decrypt_token(bytes(blob), KEY)


def test_wrong_key_fails() -> None:
    blob = encrypt_token("secret", KEY)
    with pytest.raises(InvalidInputError):
        decrypt_token(blob, OTHER_KEY)


def test_bad_key_hex_raises() -> None:
    with pytest.raises(InvalidInputError):
        encrypt_token("x", "not-hex-zz")


def test_short_key_raises() -> None:
    with pytest.raises(InvalidInputError):
        encrypt_token("x", "1234")


def test_truncated_blob_raises() -> None:
    with pytest.raises(InvalidInputError):
        decrypt_token(b"short", KEY)
