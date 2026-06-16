"""Pure helper coverage for the metrics service (no DB / no event loop)."""
from __future__ import annotations

import pytest

from app.features.benchmarks.read_models import BenchmarkSeries
from app.features.metrics.service import (
    _benchmark_facts,
    _build_series,
    _compute_fund,
    _drawdown_curve,
    _rf_series,
    _wealth,
)

_BID = "00000000-0000-4000-8000-000000000009"


def _bench(returns: dict[str, float]) -> BenchmarkSeries:
    return BenchmarkSeries(benchmark_id=_BID, series="SP500TR", source="yahoo",
                           fetched_at=None, returns=returns)


def test_compute_fund_no_returns_window_is_epoch():
    drafts, window, rf_used = _compute_fund({}, None, None)
    assert [d.metric for d in drafts] == ["n_months"]
    assert window[2] == 0 and rf_used is False


def test_wealth_growth_of_1000():
    assert _wealth([0.1, -0.5]) == pytest.approx([1100.0, 550.0])


def test_drawdown_curve_tracks_running_peak():
    # rise to 1100, fall to 880 → drawdown -0.2 at the trough, 0 at peaks
    curve = _drawdown_curve([1000.0, 1100.0, 880.0, 1200.0])
    assert curve == pytest.approx([0.0, 0.0, 880 / 1100 - 1, 0.0])


def test_rf_series_partial_coverage_falls_back_to_zero():
    rf = BenchmarkSeries(benchmark_id="00000000-0000-4000-8000-000000000001",
                         series="DGS3MO", source="fred", fetched_at=None,
                         returns={"2024-01": 0.003})  # missing 2024-02
    aligned, used, note = _rf_series(["2024-01", "2024-02"], rf)
    assert aligned == [0.0, 0.0] and used is False and "rf=0" in note


def test_compute_fund_constant_series_skips_undefined_metrics():
    # a flat (zero-variance) series → Sharpe/lag1/smoothing are undefined and skipped.
    months = [f"2024-{m:02d}" for m in range(1, 7)]
    flat = dict.fromkeys(months, 0.01)
    drafts, _window, rf_used = _compute_fund(flat, None, None)
    keys = {d.metric for d in drafts}
    assert "annualized_return" in keys          # well-defined
    assert "sharpe" not in keys                 # zero-variance excess → MetricsError → skipped
    assert "lag1_autocorr" not in keys          # zero-variance → correlation MetricsError
    assert "smoothing_adj_sharpe" not in keys   # autocorr undefined → no smoothing fact
    assert rf_used is False                      # no rf supplied


def test_compute_fund_no_benchmark_skips_relative():
    months = [f"2024-{m:02d}" for m in range(1, 13)]
    series = {m: 0.01 + 0.005 * ((i % 3) - 1) for i, m in enumerate(months)}
    drafts, _w, _rf = _compute_fund(series, None, None)   # bench None → no relative facts
    keys = {d.metric for d in drafts}
    assert keys.isdisjoint({"correlation", "beta", "alpha_ann"})
    assert "annualized_return" in keys


def test_benchmark_facts_one_month_overlap_is_skipped():
    # common_window needs >= 2 months; a single overlapping month raises → all relative skipped.
    drafts: list = []
    returns = {f"2024-{m:02d}": 0.01 for m in range(1, 13)}
    _benchmark_facts(drafts, returns, _bench({"2024-01": 0.02}))  # 1-month overlap
    assert drafts == []


def test_benchmark_facts_zero_variance_benchmark_skips_correlation_beta():
    # 12-month overlap (passes suppression) but a zero benchmark → beta/correlation undefined
    # (exercises the per-metric MetricsError skip inside _benchmark_facts).
    months = [f"2024-{m:02d}" for m in range(1, 13)]
    returns = {m: 0.01 + 0.002 * i for i, m in enumerate(months)}
    drafts: list = []
    _benchmark_facts(drafts, returns, _bench(dict.fromkeys(months, 0.0)))
    keys = {d.metric for d in drafts}
    assert keys.isdisjoint({"correlation", "beta", "alpha_ann"})  # zero-variance bench → skipped
    assert "tracking_error" in keys                               # active return still varies


def test_build_series_without_benchmark():
    series = _build_series({"2024-01": 0.1, "2024-02": -0.05}, None)
    assert series.benchmark_wealth == []
    assert series.wealth[0] == pytest.approx(1100.0)


def test_build_series_benchmark_aligned_on_partial_overlap_and_interior_gap():
    # R1-F2 regression: fund spans 2024-01..2024-06 (6 months); the benchmark covers only
    # 2024-03..2024-06 AND is missing 2024-05 (interior gap). benchmark_wealth must align
    # POSITION-WISE to months: None before the benchmark starts and at the gap, real wealth
    # levels (seeded at the first overlapping month, compounding) at the covered months.
    fund = {f"2024-{m:02d}": 0.01 for m in range(1, 7)}
    bench = _bench({"2024-03": 0.02, "2024-04": 0.03, "2024-06": 0.05})  # 2024-05 absent
    series = _build_series(fund, bench)
    assert series.months == ["2024-01", "2024-02", "2024-03", "2024-04", "2024-05", "2024-06"]
    bw = series.benchmark_wealth
    assert len(bw) == len(series.months)            # aligned 1:1 with months
    assert bw[0] is None and bw[1] is None          # benchmark starts at 2024-03 → leading None
    assert bw[2] == pytest.approx(1000.0 * 1.02)    # first overlap month seeds the index
    assert bw[3] == pytest.approx(1000.0 * 1.02 * 1.03)
    assert bw[4] is None                            # interior gap month (2024-05) → None
    # the level HOLDS across the gap, then compounds the next real return at its true date
    assert bw[5] == pytest.approx(1000.0 * 1.02 * 1.03 * 1.05)


def test_build_series_benchmark_starts_before_fund_truncates_to_fund_months():
    # benchmark covers months the fund predates; alignment is over the FUND's months only, so
    # only the overlapping tail of the benchmark appears, compounding from the first shared month.
    fund = {f"2024-{m:02d}": 0.01 for m in range(4, 7)}            # 2024-04..2024-06
    bench = _bench({f"2024-{m:02d}": 0.02 for m in range(1, 7)})  # 2024-01..2024-06
    series = _build_series(fund, bench)
    assert series.months == ["2024-04", "2024-05", "2024-06"]
    bw = series.benchmark_wealth
    assert len(bw) == 3 and bw[0] == pytest.approx(1000.0 * 1.02)  # seeds at the fund's first month
