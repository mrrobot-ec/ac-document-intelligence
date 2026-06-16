"""Token-at-rest encryption — AES-256-GCM, layout: nonce(12) || ciphertext || tag(16).

The demo keeps the 32-byte key in env (hex); prod would use a KMS. Authenticated
encryption means a tampered blob or wrong key raises rather than returning garbage.
"""
from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.errors import InvalidInputError

_NONCE_BYTES = 12
_KEY_BYTES = 32  # AES-256


def _load_key(key_hex: str) -> bytes:
    try:
        key = bytes.fromhex(key_hex)
    except ValueError as exc:
        raise InvalidInputError("token_encryption_key is not valid hex") from exc
    if len(key) != _KEY_BYTES:
        raise InvalidInputError(
            f"token_encryption_key must be {_KEY_BYTES} bytes ({_KEY_BYTES * 2} hex chars)"
        )
    return key


def encrypt_token(plain: str, key_hex: str) -> bytes:
    """Encrypt ``plain`` to ``nonce || ciphertext || tag``.

    ``cryptography``'s AESGCM appends the 16-byte tag to the ciphertext, so the
    returned blob is exactly nonce(12) || ciphertext || tag(16).
    """
    key = _load_key(key_hex)
    nonce = os.urandom(_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, plain.encode("utf-8"), None)
    return nonce + ciphertext


def decrypt_token(blob: bytes, key_hex: str) -> str:
    """Reverse :func:`encrypt_token`. Tamper or wrong key raises ``InvalidInputError``."""
    key = _load_key(key_hex)
    if len(blob) <= _NONCE_BYTES:
        raise InvalidInputError("encrypted token blob is too short")
    nonce, ciphertext = blob[:_NONCE_BYTES], blob[_NONCE_BYTES:]
    try:
        plain = AESGCM(key).decrypt(nonce, ciphertext, None)
    except InvalidTag as exc:
        raise InvalidInputError("token decryption failed: bad key or corrupted data") from exc
    return plain.decode("utf-8")
