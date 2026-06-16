"""Pydantic read models for the benchmarks slice (the UI source-badge + refresh)."""
from __future__ import annotations

import uuid

from pydantic import BaseModel


class BenchmarkSeries(BaseModel):
    """One ensured series: which Benchmark row it loaded/persisted + its monthly returns."""

    benchmark_id: uuid.UUID
    series: str
    source: str  # fred | yahoo | snapshot
    fetched_at: str | None
    returns: dict[str, float]  # YYYY-MM -> decimal monthly return


class BenchmarkStatus(BaseModel):
    series: str
    source: str
    fetched_at: str | None
    n_months: int
    window: list[str | None]  # [first_month, last_month] or [None, None] when empty


class BenchmarkStatusList(BaseModel):
    items: list[BenchmarkStatus]
