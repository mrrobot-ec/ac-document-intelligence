"""Pydantic read models for the metrics dashboard + the per-fund drill-in series."""
from __future__ import annotations

import uuid

from pydantic import BaseModel


class MetricValue(BaseModel):
    value: float
    note: str  # convention_note — rendered as a footnote in the UI


class MetricFlags(BaseModel):
    smoothing: bool       # lag-1 autocorr > 0.30 → return-smoothing flag (Lo 2002)
    short_track: bool     # common window < 36 months → benchmark-relative stats unreliable


class MetricRow(BaseModel):
    fund_id: uuid.UUID
    name: str
    strategy: str | None
    n_months: int
    flags: MetricFlags
    values: dict[str, MetricValue | None]  # metric key -> value+note, or null ("—" in the UI)


class BenchmarkInfo(BaseModel):
    series: str
    source: str
    window: list[str | None]  # [first_month, last_month]


class MetricsTable(BaseModel):
    run_id: uuid.UUID
    computed_at: str | None
    benchmark: BenchmarkInfo | None
    rf_source: str  # DGS3MO | zero
    columns: list[str]  # metric keys in display order
    rows: list[MetricRow]


class FundSeries(BaseModel):
    months: list[str]
    returns: list[float]
    wealth: list[float]            # growth of $1000
    drawdown: list[float]          # running drawdown (<= 0)
    # Benchmark growth of $1000 aligned POSITION-WISE to ``months``: entry i is the benchmark
    # wealth at months[i], or None for a month the benchmark lacks (partial overlap / interior
    # gap). ``[]`` when there is no overlap at all. Align by date, never by raw position.
    benchmark_wealth: list[float | None]
