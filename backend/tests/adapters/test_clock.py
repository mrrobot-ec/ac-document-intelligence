"""SystemClock returns a timezone-aware UTC instant."""
from __future__ import annotations

from datetime import UTC, datetime

from app.adapters.clock import SystemClock


def test_now_is_timezone_aware() -> None:
    now = SystemClock().now()
    assert now.tzinfo is not None
    assert now.utcoffset() == UTC.utcoffset(None)


def test_now_is_recent() -> None:
    before = datetime.now(UTC)
    now = SystemClock().now()
    after = datetime.now(UTC)
    assert before <= now <= after
