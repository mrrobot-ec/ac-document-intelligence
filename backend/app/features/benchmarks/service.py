"""Benchmarks: ensure each global series is fresh (live fetch with a committed-snapshot
fail-safe), persisted append-only under a new ``Benchmark`` row per fetch.

Benchmarks are GLOBAL (not per-dataset), fetched once and reused;
every row carries ``source`` (fred|yahoo|snapshot) surfaced as a UI badge. Fail-closed never
applies here — a benchmark fetch must never crash the compute chain, so ANY live-fetch error
falls back to the snapshot; a series in neither live nor snapshot is simply omitted (callers
handle absence, e.g. metrics computes Sharpe with rf=0 when DGS3MO is missing).
"""
from __future__ import annotations

import json
import pathlib
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Benchmark, BenchmarkReturn
from app.adapters.protocols import Clock, MarketDataClient
from app.features.benchmarks.read_models import (
    BenchmarkSeries,
    BenchmarkStatus,
    BenchmarkStatusList,
)

# series -> (fetch kind, identifier). DGS3MO/SP500 from FRED; SP500TR/AGG total-return via Yahoo.
SERIES: dict[str, tuple[str, str]] = {
    "SP500TR": ("yahoo", "^SP500TR"),
    "AGG": ("yahoo", "AGG"),
    "DGS3MO": ("fred", "DGS3MO"),
    "SP500": ("fred", "SP500"),
}

_SNAPSHOT = pathlib.Path(__file__).resolve().parents[3] / "fixtures" / "benchmarks_snapshot.json"


def _yield_to_monthly(annual_pct: float) -> float:
    """Annualized T-bill yield (percent) → monthly risk-free decimal (geometric)."""
    return float((1.0 + annual_pct / 100.0) ** (1.0 / 12.0) - 1.0)


class BenchmarksService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        market_data: MarketDataClient,
        clock: Clock,
        stale_hours: int = 24,
    ) -> None:
        self._sf = session_factory
        self._md = market_data
        self._clock = clock
        self._stale = stale_hours

    async def ensure_fresh(self, series: list[str]) -> dict[str, BenchmarkSeries]:
        out: dict[str, BenchmarkSeries] = {}
        for name in series:
            ensured = await self._ensure_one(name)
            if ensured is not None:
                out[name] = ensured
        return out

    async def _ensure_one(self, name: str) -> BenchmarkSeries | None:
        async with self._sf() as s:
            fresh = await self._load_fresh(s, name)
            if fresh is not None:
                return fresh
        returns, source = await self._fetch_or_snapshot(name)
        if returns is None:
            return None  # neither live nor snapshot has it → omit (callers handle absence)
        return await self._persist(name, source, returns)

    async def _load_fresh(self, s: AsyncSession, name: str) -> BenchmarkSeries | None:
        """Return the latest row for ``name`` if its fetched_at is within the stale window."""
        row = (await s.execute(
            select(Benchmark).where(Benchmark.series == name)
            .order_by(Benchmark.fetched_at.desc().nulls_last(),
                      Benchmark.created_at.desc()).limit(1)
        )).scalars().first()
        if row is None or row.fetched_at is None:
            return None
        cutoff = self._clock.now() - timedelta(hours=self._stale)
        if row.fetched_at < cutoff:
            return None
        returns = await self._load_returns(s, row.id)
        return BenchmarkSeries(
            benchmark_id=row.id, series=name, source=row.source,
            fetched_at=row.fetched_at.isoformat(), returns=returns,
        )

    async def _fetch_or_snapshot(self, name: str) -> tuple[dict[str, float] | None, str]:
        kind, ident = SERIES[name]
        try:
            if kind == "fred":
                raw = await self._md.fred_monthly(ident)
                if name == "DGS3MO":
                    returns = {m: _yield_to_monthly(v) for m, v in raw.items()}
                    return returns, "fred"
                return _levels_to_returns(raw), "fred"
            yahoo = await self._md.yahoo_monthly_returns(ident)
            return yahoo, "yahoo"
        except Exception:  # noqa: BLE001 — ANY failure → snapshot (benchmarks never crash compute)
            snap = self._snapshot_series(name)
            return (snap, "snapshot") if snap is not None else (None, "snapshot")

    def _snapshot_series(self, name: str) -> dict[str, float] | None:
        # The snapshot is the live-fetch fail-safe, so it must itself never crash the compute
        # chain: a missing/unreadable/malformed snapshot file degrades to "series absent" (None),
        # which callers already handle (metrics computes Sharpe with rf=0, suppresses bench stats).
        try:
            data = json.loads(_SNAPSHOT.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        series = data.get("series", {}).get(name)
        if not isinstance(series, dict):
            return None
        try:
            return {m: float(v) for m, v in series.items()}
        except (TypeError, ValueError):
            return None

    async def _persist(
        self, name: str, source: str, returns: dict[str, float]
    ) -> BenchmarkSeries:
        now = self._clock.now()
        async with self._sf() as s:
            bench = Benchmark(series=name, source=source, fetched_at=now)
            s.add(bench)
            await s.flush()
            for month, value in returns.items():
                s.add(BenchmarkReturn(
                    benchmark_id=bench.id, month=_month_date(month), return_decimal=value,
                ))
            await s.commit()
            return BenchmarkSeries(
                benchmark_id=bench.id, series=name, source=source,
                fetched_at=now.isoformat(), returns=returns,
            )

    async def status(self) -> BenchmarkStatusList:
        """Latest row per series: source, fetch time, month count, window — the UI badge."""
        async with self._sf() as s:
            rows = (await s.execute(
                select(Benchmark).order_by(
                    Benchmark.series, Benchmark.fetched_at.desc().nulls_last(),
                    Benchmark.created_at.desc(),
                )
            )).scalars().all()
            latest: dict[str, Benchmark] = {}
            for row in rows:
                latest.setdefault(row.series, row)  # first seen per series = newest (desc order)
            items: list[BenchmarkStatus] = []
            for name in sorted(latest):
                row = latest[name]
                months = sorted(await self._return_months(s, row.id))
                items.append(BenchmarkStatus(
                    series=name, source=row.source,
                    fetched_at=row.fetched_at.isoformat() if row.fetched_at else None,
                    n_months=len(months),
                    window=[months[0], months[-1]] if months else [None, None],
                ))
        return BenchmarkStatusList(items=items)

    async def _load_returns(self, s: AsyncSession, benchmark_id: object) -> dict[str, float]:
        rows = (await s.execute(
            select(BenchmarkReturn).where(BenchmarkReturn.benchmark_id == benchmark_id)
        )).scalars().all()
        return {_month_key(r.month): float(r.return_decimal) for r in rows}

    async def _return_months(self, s: AsyncSession, benchmark_id: object) -> list[str]:
        rows = (await s.execute(
            select(BenchmarkReturn.month).where(BenchmarkReturn.benchmark_id == benchmark_id)
        )).scalars().all()
        return [_month_key(m) for m in rows]


def _month_date(month: str) -> date:
    return date.fromisoformat(month + "-01")


def _month_key(month: object) -> str:
    return str(month)[:7]


def _levels_to_returns(levels: dict[str, float]) -> dict[str, float]:
    """Month-end index levels → monthly returns r_t = L_t/L_{t-1} − 1 (chronological)."""
    months = sorted(levels)
    out: dict[str, float] = {}
    for prev, cur in zip(months, months[1:], strict=False):
        if levels[prev] != 0.0:
            out[cur] = levels[cur] / levels[prev] - 1.0
    return out
