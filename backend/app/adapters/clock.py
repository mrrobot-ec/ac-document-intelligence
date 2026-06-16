"""System clock — the only source of wall-clock time the app trusts (Clock protocol)."""
from __future__ import annotations

from datetime import UTC, datetime


class SystemClock:
    """Real clock returning timezone-aware UTC instants."""

    def now(self) -> datetime:
        return datetime.now(UTC)
