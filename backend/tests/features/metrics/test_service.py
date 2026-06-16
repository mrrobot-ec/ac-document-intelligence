"""MetricsService.compute + reads against real Postgres (rolled-back tx)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.adapters.orm import MetricFact
from app.core.errors import AppError, NotFoundError
from app.features.metrics.service import COLUMNS
from tests.features.metrics.conftest import make_service, months_from, seed_benchmark
from tests.features.universe.seeding import (
    seed_dataset,
    seed_universe_fund,
    seed_universe_returns,
)

pytestmark = pytest.mark.asyncio(loop_scope="session")


def _ramp(months: list[str], base: float, step: float) -> dict[str, float]:
    """A deterministic, varied (non-degenerate) monthly series."""
    return {m: base + step * ((i % 5) - 2) for i, m in enumerate(months)}


# ── full compute ──────────────────────────────────────────────────────────────
async def test_full_compute_emits_facts_and_marks_ready(session_factory, seed):
    months = months_from("2022-01", 24)
    bench = await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    await seed_benchmark(seed, "DGS3MO", {m: 0.003 for m in months})
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Alpha")
    await seed_universe_returns(seed, f.id, _ramp(months, 0.012, 0.015))

    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)

    detail = (await seed.execute(select(MetricFact).where(MetricFact.run_id == run_id))).scalars()
    facts = {row.metric: row for row in detail}
    # core fund-level facts present
    for key in ("n_months", "cumulative_return", "annualized_return", "annualized_vol",
                "sharpe", "sortino", "max_drawdown", "calmar", "pct_positive_months",
                "lag1_autocorr"):
        assert key in facts, f"missing {key}"
    # benchmark-relative facts present (24 >= 12) and flagged short (24 < 36)
    for key in ("correlation", "beta", "alpha_ann", "tracking_error", "information_ratio"):
        assert key in facts
        assert facts[key].benchmark_id == bench.id
        assert "short common window" in facts[key].convention_note
    # rf came from DGS3MO → inputs_json says so
    assert facts["sharpe"].inputs_json["rf_source"] == "DGS3MO"
    assert facts["sharpe"].inputs_json["benchmark_source"] == "yahoo"
    # dataset is ready + repointed
    await seed.refresh(ds)
    assert ds.status == "ready"
    assert ds.current_metrics_run_id == run_id


async def test_rf_zero_when_dgs3mo_absent(session_factory, seed):
    months = months_from("2022-01", 18)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    # NO DGS3MO seeded + FakeMarketData empty + AGG/DGS3MO not in snapshot → rf absent
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Beta")
    await seed_universe_returns(seed, f.id, _ramp(months, 0.012, 0.01))

    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)
    facts = {r.metric: r for r in (await seed.execute(
        select(MetricFact).where(MetricFact.run_id == run_id))).scalars()}
    assert "sharpe" in facts
    assert facts["sharpe"].inputs_json["rf_source"] == "zero"


async def test_benchmark_stats_suppressed_when_common_window_under_12(session_factory, seed):
    # benchmark has only 8 months overlapping the fund → suppress correlation/beta/etc entirely
    fund_months = months_from("2022-01", 24)
    bench_months = months_from("2022-01", 8)
    await seed_benchmark(seed, "SP500TR", _ramp(bench_months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Gamma")
    await seed_universe_returns(seed, f.id, _ramp(fund_months, 0.012, 0.01))

    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)
    metrics = {r.metric for r in (await seed.execute(
        select(MetricFact).where(MetricFact.run_id == run_id))).scalars()}
    assert metrics.isdisjoint({"correlation", "beta", "alpha_ann", "tracking_error",
                               "information_ratio"})
    assert "annualized_return" in metrics  # fund-level still computed


async def test_benchmark_facts_stamped_with_common_window_not_fund_window(session_factory, seed):
    # R1-F3 regression: fund spans 24 months (2022-01..2023-12); the benchmark spans 14 months
    # (2023-01..2024-02), so the COMMON window is the 12-month overlap 2023-01..2023-12 (>= 12, so
    # bench-relative facts are emitted). beta/correlation/etc must be stamped with that 12-month
    # common window, NOT the fund's full 24-month span — so memo provenance cites the data actually
    # used. Fund-level facts keep the fund window (24).
    fund_months = months_from("2022-01", 24)          # 2022-01 .. 2023-12
    bench_months = months_from("2023-01", 14)         # 2023-01 .. 2024-02
    await seed_benchmark(seed, "SP500TR", _ramp(bench_months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Indigo")
    await seed_universe_returns(seed, f.id, _ramp(fund_months, 0.012, 0.01))

    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)
    facts = {r.metric: r for r in (await seed.execute(
        select(MetricFact).where(MetricFact.run_id == run_id))).scalars()}

    overlap = sorted(set(fund_months) & set(bench_months))  # the true common window
    beta = facts["beta"]
    assert beta.n_months == len(overlap)                         # NOT 24
    assert beta.window_start.isoformat()[:7] == overlap[0]
    assert beta.window_end.isoformat()[:7] == overlap[-1]
    assert beta.inputs_json["window"] == [overlap[0], overlap[-1]]
    # every benchmark-relative fact carries the common window
    for key in ("correlation", "beta", "alpha_ann", "tracking_error", "information_ratio"):
        assert facts[key].n_months == len(overlap)
    # fund-level facts still carry the FULL fund window (24 months)
    assert facts["annualized_return"].n_months == len(fund_months)
    assert facts["n_months"].n_months == len(fund_months)


async def test_long_window_not_flagged_short(session_factory, seed):
    months = months_from("2020-01", 40)  # >= 36 common window → no short-window note
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Delta")
    await seed_universe_returns(seed, f.id, _ramp(months, 0.012, 0.01))

    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)
    facts = {r.metric: r for r in (await seed.execute(
        select(MetricFact).where(MetricFact.run_id == run_id))).scalars()}
    assert "short common window" not in facts["beta"].convention_note


async def test_smoothing_fact_only_when_autocorr_high(session_factory, seed):
    months = months_from("2022-01", 24)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    await seed_benchmark(seed, "DGS3MO", {m: 0.002 for m in months})
    ds = await seed_dataset(seed, status="validated")
    # smoothed fund: a moving average of an underlying noisy series → high lag-1 autocorr
    smooth = await seed_universe_fund(seed, ds.id, name="Smoothed", source_row=1)
    raw = _ramp(months, 0.0, 0.03)
    vals = [raw[m] for m in months]
    ma = {months[i]: (vals[i] + (vals[i - 1] if i else vals[i])) / 2 for i in range(len(months))}
    await seed_universe_returns(seed, smooth.id, ma, source_row=1)
    # a low-autocorr fund: alternating sign → negative lag-1 autocorr, no smoothing fact
    choppy = await seed_universe_fund(seed, ds.id, name="Choppy", source_row=2)
    alt = {m: (0.03 if i % 2 == 0 else -0.02) for i, m in enumerate(months)}
    await seed_universe_returns(seed, choppy.id, alt, source_row=2)

    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)
    by_fund: dict[uuid.UUID, set[str]] = {}
    for r in (await seed.execute(select(MetricFact).where(MetricFact.run_id == run_id))).scalars():
        by_fund.setdefault(r.universe_fund_id, set()).add(r.metric)
    assert "smoothing_adj_sharpe" in by_fund[smooth.id]
    assert "smoothing_adj_sharpe" not in by_fund[choppy.id]


async def test_short_fund_only_n_months(session_factory, seed):
    # a fund with a single month → only the n_months fact (everything else needs >= 2)
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Stub")
    await seed_universe_returns(seed, f.id, {"2024-01": 0.01})
    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)
    metrics = [r.metric for r in (await seed.execute(
        select(MetricFact).where(MetricFact.run_id == run_id))).scalars()
        if r.universe_fund_id == f.id]
    assert metrics == ["n_months"]


# ── recompute immutability ──────────────────────────────────────────────────────
async def test_recompute_creates_new_run_keeps_old_facts(session_factory, seed):
    months = months_from("2022-01", 18)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Echo")
    await seed_universe_returns(seed, f.id, _ramp(months, 0.012, 0.01))

    svc = make_service(session_factory)
    run1 = await svc.compute(ds.id)
    n1 = (await seed.execute(select(func.count(MetricFact.id))
                             .where(MetricFact.run_id == run1))).scalar_one()
    await seed.refresh(ds)
    assert ds.status == "ready"
    run2 = await svc.compute(ds.id)   # recompute on a ready dataset
    assert run2 != run1
    await seed.refresh(ds)
    assert ds.current_metrics_run_id == run2
    # OLD facts survive (append-only)
    surviving = (await seed.execute(select(func.count(MetricFact.id))
                                    .where(MetricFact.run_id == run1))).scalar_one()
    assert surviving == n1 and n1 > 0


async def test_compute_conflicts_when_not_validated(session_factory, seed):
    ds = await seed_dataset(seed, status="needs_review")
    svc = make_service(session_factory)
    with pytest.raises(AppError) as ei:
        await svc.compute(ds.id)
    assert ei.value.status_code == 409


async def test_compute_missing_dataset_raises_not_found(session_factory):
    svc = make_service(session_factory)
    with pytest.raises(NotFoundError):
        await svc.compute(uuid.uuid4())


# ── reads ───────────────────────────────────────────────────────────────────────
async def test_metrics_table_shape(session_factory, seed):
    months = months_from("2022-01", 24)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    await seed_benchmark(seed, "DGS3MO", {m: 0.003 for m in months})
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Foxtrot")
    await seed_universe_returns(seed, f.id, _ramp(months, 0.012, 0.01))
    svc = make_service(session_factory)
    run_id = await svc.compute(ds.id)

    table = await svc.metrics_table(ds.id)
    assert table.run_id == run_id
    assert table.columns == COLUMNS
    assert table.rf_source == "DGS3MO"
    assert table.benchmark is not None and table.benchmark.series == "SP500TR"
    row = table.rows[0]
    assert row.name == "Foxtrot" and row.n_months == 24
    assert row.flags.short_track is True   # 24 < 36 common window
    assert row.values["annualized_return"] is not None
    assert table.computed_at is not None


async def test_metrics_table_404_when_no_run(session_factory, seed):
    ds = await seed_dataset(seed, status="validated")
    svc = make_service(session_factory)
    with pytest.raises(NotFoundError):
        await svc.metrics_table(ds.id)


async def test_metrics_table_missing_dataset_404(session_factory):
    svc = make_service(session_factory)
    with pytest.raises(NotFoundError):
        await svc.metrics_table(uuid.uuid4())


async def test_fund_series_on_common_window(session_factory, seed):
    months = months_from("2022-01", 12)
    await seed_benchmark(seed, "SP500TR", _ramp(months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Golf")
    await seed_universe_returns(seed, f.id, _ramp(months, 0.012, 0.01))
    svc = make_service(session_factory)
    series = await svc.fund_series(ds.id, f.id)
    assert series.months == months
    assert len(series.wealth) == 12 and series.wealth[0] == pytest.approx(1000 * (1 + series.returns[0]))
    assert len(series.drawdown) == 12 and all(d <= 1e-9 for d in series.drawdown)
    assert len(series.benchmark_wealth) == 12


async def test_fund_series_no_benchmark_overlap(session_factory, seed):
    fund_months = months_from("2030-01", 6)        # no overlap with the seeded benchmark
    bench_months = months_from("2022-01", 6)
    await seed_benchmark(seed, "SP500TR", _ramp(bench_months, 0.01, 0.02))
    ds = await seed_dataset(seed, status="validated")
    f = await seed_universe_fund(seed, ds.id, name="Hotel")
    await seed_universe_returns(seed, f.id, _ramp(fund_months, 0.01, 0.01))
    svc = make_service(session_factory)
    series = await svc.fund_series(ds.id, f.id)
    assert series.benchmark_wealth == []           # disjoint → no benchmark line


async def test_fund_series_404s(session_factory, seed):
    ds = await seed_dataset(seed, status="validated")
    svc = make_service(session_factory)
    with pytest.raises(NotFoundError):
        await svc.fund_series(ds.id, uuid.uuid4())
    with pytest.raises(NotFoundError):
        await svc.fund_series(uuid.uuid4(), uuid.uuid4())
