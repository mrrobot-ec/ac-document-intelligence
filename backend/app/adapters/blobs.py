"""Filesystem blob store (BlobStore protocol) — content-addressed with dedup.

Refs are the basename ``<sha256>[suffix]``; identical bytes map to one file on disk,
so re-saving the same PDF is idempotent. Good enough for the demo; prod would swap in S3.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from app.core.errors import NotFoundError


class FsBlobStore:
    """Stores blobs under ``root``, keyed by SHA-256 of their content."""

    def __init__(self, root: str) -> None:
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, ref: str) -> Path:
        return self._root / ref

    def save(self, data: bytes, suffix: str = "") -> str:
        ref = f"{hashlib.sha256(data).hexdigest()}{suffix}"
        path = self._path(ref)
        if not path.exists():  # content-addressed: identical bytes dedup to one file
            path.write_bytes(data)
        return ref

    def load(self, ref: str) -> bytes:
        path = self._path(ref)
        try:
            return path.read_bytes()
        except FileNotFoundError as exc:
            raise NotFoundError(f"blob not found: {ref}") from exc
