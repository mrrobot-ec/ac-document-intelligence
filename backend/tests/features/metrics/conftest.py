"""Shared builders for metrics tests: seed fresh benchmarks + a MetricsService."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Benchmark, BenchmarkReturn
from app.features.benchmarks.service import BenchmarksService
from app.features.metrics.service import MetricsService
from tests.fakes import FakeClock, FakeMarketData

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)


def months_from(start: str, n: int) -> list[str]:
    """n consecutive 'YYYY-MM' keys starting at start (inclusive)."""
    y, m = int(start[:4]), int(start[5:7])
    out: list[str] = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return out


async def seed_benchmark(s: AsyncSession, series: str, returns: dict[str, float],
                         *, source: str = "yahoo") -> Benchmark:
    """A fresh benchmark row (fetched_at within the stale window) + its returns."""
    bench = Benchmark(series=series, source=source, fetched_at=NOW - timedelta(hours=1))
    s.add(bench)
    await s.flush()
    for month in sorted(returns):
        s.add(BenchmarkReturn(benchmark_id=bench.id, month=date.fromisoformat(month + "-01"),
                              return_decimal=returns[month]))
    await s.flush()
    return bench


def make_service(session_factory: async_sessionmaker[AsyncSession],
                 *, market_data: FakeMarketData | None = None) -> MetricsService:
    benchmarks = BenchmarksService(
        session_factory=session_factory, market_data=market_data or FakeMarketData(),
        clock=FakeClock(now=NOW), stale_hours=24,
    )
    return MetricsService(session_factory=session_factory, benchmarks=benchmarks)
