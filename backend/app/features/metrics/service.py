"""MetricsService — compute allocator-grade metric facts per dataset under an immutable run_id,
and read them back for the Dashboard.

Compute: load each fund's live monthly returns, ensure the
SP500TR + DGS3MO benchmarks are fresh, compute the standard conventions via
``app.domain.metrics`` (golden-tested), and write every output as a ``metric_facts`` row under
one fresh ``run_id`` (append-only — superseded runs are never deleted, so memo claims never
dangle). Then point ``datasets.current_metrics_run_id`` at the run and move the dataset to
``ready`` (from ``validated``; a recompute on ``ready`` just swaps the pointer).

A ``MetricsError`` from any single metric skips that fact (the dashboard shows "—") — a run
never crashes on one degenerate fund. Benchmark-relative facts are suppressed entirely when the
common window has < 12 months and flagged ("short common window") when < 36.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.adapters.orm import Dataset, MetricFact, UniverseFund, UniverseReturn
from app.core.errors import AppError, NotFoundError
from app.domain import metrics as M
from app.features.benchmarks.read_models import BenchmarkSeries
from app.features.benchmarks.service import BenchmarksService
from app.features.metrics.read_models import (
    BenchmarkInfo,
    FundSeries,
    MetricFlags,
    MetricRow,
    MetricsTable,
    MetricValue,
)

_BENCH = "SP500TR"
_RF = "DGS3MO"
_SHORT_WINDOW = 36
_MIN_BENCH_WINDOW = 12
_SMOOTHING_RHO = 0.30

# Display order for the dashboard columns (fund-level then benchmark-relative).
COLUMNS = [
    "cumulative_return", "annualized_return", "annualized_vol", "sharpe", "sortino",
    "max_drawdown", "calmar", "pct_positive_months", "lag1_autocorr", "smoothing_adj_sharpe",
    "correlation", "beta", "alpha_ann", "tracking_error", "information_ratio",
]

# convention_note strings.
_NOTES = {
    "cumulative_return": "geometric: ∏(1+r)−1",
    "annualized_return": "CAGR: (∏(1+r))^(12/n)−1",
    "annualized_vol": "σ(monthly, ddof=1)×√12",
    "sharpe": "monthly excess over 3M T-bill, ×√12, ddof=1",
    "sortino": "all-N downside deviation (MAR=0), ×√12",
    "max_drawdown": "wealth-index running-peak depth (decimal)",
    "calmar": "CAGR/|maxDD|, full-period",
    "pct_positive_months": "fraction of months with r>0",
    "lag1_autocorr": "Pearson ρ₁ of consecutive months (smoothing proxy)",
    "smoothing_adj_sharpe": "Lo-2002 √(q+2ρ(q−1)) denominator (only when ρ₁>0.30)",
    "correlation": "Pearson on the common window",
    "beta": "Cov(fund,bench)/Var(bench) on the common window",
    "alpha_ann": "(1+monthly α)^12−1, geometric annualization",
    "tracking_error": "σ(active, ddof=1)×√12",
    "information_ratio": "mean(active)×12 / TE",
}
_BENCH_RELATIVE = {"correlation", "beta", "alpha_ann", "tracking_error", "information_ratio"}


class _MetricsConflict(AppError):
    status_code = 409
    code = "invalid_state"


@dataclass
class _FactDraft:
    metric: str
    value: float
    note: str
    benchmark_id: uuid.UUID | None = None
    # Benchmark-relative facts (correlation/beta/alpha/TE/IR) are computed on the fund∩benchmark
    # COMMON window, not the fund's full span. When set, this (start, end, n_months) overrides the
    # fund-level window at persist time so the stored provenance n_months/window match the data
    # actually used (R1-F3). None for fund-level facts → they keep the fund window.
    window: tuple[date, date, int] | None = None


class MetricsService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        benchmarks: BenchmarksService,
    ) -> None:
        self._sf = session_factory
        self._benchmarks = benchmarks

    # ── compute ───────────────────────────────────────────────────────────────
    async def compute(self, dataset_id: uuid.UUID) -> uuid.UUID:
        async with self._sf() as s:
            ds = await self._get_dataset(s, dataset_id)
            if ds.status not in ("validated", "ready"):
                raise _MetricsConflict(f"dataset is {ds.status}; compute needs validated|ready")
            funds = (await s.execute(
                select(UniverseFund).where(UniverseFund.dataset_id == dataset_id)
                .order_by(UniverseFund.source_row)
            )).scalars().all()
            fund_returns: dict[uuid.UUID, dict[str, float]] = {}
            for f in funds:
                rows = (await s.execute(
                    select(UniverseReturn).where(UniverseReturn.universe_fund_id == f.id)
                )).scalars().all()
                fund_returns[f.id] = {_mk(r.month): float(r.return_decimal) for r in rows}

        ensured = await self._benchmarks.ensure_fresh([_BENCH, _RF])
        bench = _nonempty(ensured.get(_BENCH))   # an empty series is effectively absent
        rf = _nonempty(ensured.get(_RF))
        run_id = uuid.uuid4()

        async with self._sf() as s:
            for f in funds:
                drafts, window, rf_used = _compute_fund(fund_returns[f.id], bench, rf)
                for d in drafts:
                    # Benchmark-relative drafts carry their own COMMON window; fund-level drafts
                    # fall back to the fund window. Stamp provenance with the window actually used.
                    w = d.window or window
                    s.add(MetricFact(
                        run_id=run_id, universe_fund_id=f.id, metric=d.metric,
                        window_start=w[0], window_end=w[1], n_months=w[2],
                        value=d.value, convention_note=d.note, benchmark_id=d.benchmark_id,
                        inputs_json={
                            "window": [_mk(w[0]), _mk(w[1])],
                            "rf_source": _RF if rf_used else "zero",
                            "benchmark_source": bench.source if bench is not None else None,
                        },
                    ))
            ds = await self._get_dataset(s, dataset_id)
            ds.current_metrics_run_id = run_id
            if ds.status == "validated":
                ds.status = "ready"
            await s.commit()
        return run_id

    # ── reads ─────────────────────────────────────────────────────────────────
    async def metrics_table(self, dataset_id: uuid.UUID) -> MetricsTable:
        async with self._sf() as s:
            ds = await self._get_dataset(s, dataset_id)
            run_id = ds.current_metrics_run_id
            if run_id is None:
                raise NotFoundError("no metrics run for dataset", dataset_id=str(dataset_id))
            funds = (await s.execute(
                select(UniverseFund).where(UniverseFund.dataset_id == dataset_id)
                .order_by(UniverseFund.source_row)
            )).scalars().all()
            facts = (await s.execute(
                select(MetricFact).where(MetricFact.run_id == run_id)
            )).scalars().all()

        by_fund: dict[uuid.UUID, dict[str, MetricFact]] = {}
        computed_at: str | None = None
        rf_source = "zero"
        bench_info: BenchmarkInfo | None = None
        for fact in facts:
            by_fund.setdefault(fact.universe_fund_id, {})[fact.metric] = fact
            computed_at = fact.created_at.isoformat()
            inputs = fact.inputs_json or {}
            rf_source = str(inputs.get("rf_source", rf_source))
            if fact.benchmark_id is not None:
                bench_info = BenchmarkInfo(
                    series=_BENCH, source=str(inputs.get("benchmark_source")),
                    window=list(inputs.get("window", [None, None])),
                )

        rows: list[MetricRow] = []
        for f in funds:
            fmap = by_fund.get(f.id, {})
            values: dict[str, MetricValue | None] = {}
            for col in COLUMNS:
                mf = fmap.get(col)
                values[col] = (MetricValue(value=float(mf.value), note=mf.convention_note)
                               if mf is not None else None)
            smoothing = "smoothing_adj_sharpe" in fmap
            short = any(col in fmap and "short common window" in fmap[col].convention_note
                        for col in _BENCH_RELATIVE)
            rows.append(MetricRow(
                fund_id=f.id, name=f.name, strategy=f.strategy,
                n_months=fmap["n_months"].n_months if "n_months" in fmap else 0,
                flags=MetricFlags(smoothing=smoothing, short_track=short), values=values,
            ))
        return MetricsTable(
            run_id=run_id, computed_at=computed_at, benchmark=bench_info,
            rf_source=rf_source, columns=COLUMNS, rows=rows,
        )

    async def fund_series(self, dataset_id: uuid.UUID, fund_id: uuid.UUID) -> FundSeries:
        async with self._sf() as s:
            await self._get_dataset(s, dataset_id)
            fund = (await s.execute(
                select(UniverseFund).where(
                    UniverseFund.id == fund_id, UniverseFund.dataset_id == dataset_id)
            )).scalars().first()
            if fund is None:
                raise NotFoundError("fund not found in dataset",
                                    dataset_id=str(dataset_id), fund_id=str(fund_id))
            rows = (await s.execute(
                select(UniverseReturn).where(UniverseReturn.universe_fund_id == fund_id)
            )).scalars().all()
        returns = {_mk(r.month): float(r.return_decimal) for r in rows}
        ensured = await self._benchmarks.ensure_fresh([_BENCH])
        bench = ensured.get(_BENCH)
        return _build_series(returns, bench)

    # ── internals ─────────────────────────────────────────────────────────────
    async def _get_dataset(self, s: AsyncSession, dataset_id: uuid.UUID) -> Dataset:
        ds = await s.get(Dataset, dataset_id)
        if ds is None:
            raise NotFoundError("dataset not found", dataset_id=str(dataset_id))
        return ds


# ── pure compute helpers (unit-tested through the service) ───────────────────
def _mk(month: object) -> str:
    return str(month)[:7]


def _safe(drafts: list[_FactDraft], metric: str, note: str, fn) -> None:  # type: ignore[no-untyped-def]
    """Append a fact from ``fn()``; a MetricsError just skips it (dashboard shows '—')."""
    try:
        drafts.append(_FactDraft(metric=metric, value=float(fn()), note=note))
    except M.MetricsError:
        pass


def _compute_fund(
    returns: dict[str, float], bench: BenchmarkSeries | None, rf: BenchmarkSeries | None
) -> tuple[list[_FactDraft], tuple[date, date, int], bool]:
    months = sorted(returns)
    n = len(months)
    window = (_d(months[0]), _d(months[-1]), n) if months else (_EPOCH, _EPOCH, 0)
    drafts: list[_FactDraft] = [
        _FactDraft(metric="n_months", value=float(n), note="months of return history")
    ]
    if n < 2:
        return drafts, window, False
    series = [returns[m] for m in months]

    _safe(drafts, "cumulative_return", _NOTES["cumulative_return"],
          lambda: M.cumulative_return(series))
    _safe(drafts, "annualized_return", _NOTES["annualized_return"],
          lambda: M.annualized_return(series))
    _safe(drafts, "annualized_vol", _NOTES["annualized_vol"], lambda: M.annualized_vol(series))
    _safe(drafts, "sortino", _NOTES["sortino"], lambda: M.sortino(series))
    _safe(drafts, "pct_positive_months", _NOTES["pct_positive_months"],
          lambda: M.pct_positive_months(series))

    rf_aligned, rf_used, rf_note = _rf_series(months, rf)
    _safe(drafts, "sharpe", _NOTES["sharpe"] + rf_note, lambda: M.sharpe(series, rf_aligned))

    _drawdown_facts(drafts, series, months)

    _safe(drafts, "lag1_autocorr", _NOTES["lag1_autocorr"], lambda: M.lag1_autocorr(series))
    _smoothing_fact(drafts, series, rf_aligned, rf_note)

    if bench is not None:
        _benchmark_facts(drafts, returns, bench)
    return drafts, window, rf_used


def _rf_series(months: list[str], rf: BenchmarkSeries | None) -> tuple[list[float], bool, str]:
    """Inner-join the DGS3MO monthly rf onto the fund's months; rf=0 when DGS3MO is absent.
    Returns (aligned_rf, rf_used, convention_note_suffix). ``rf_used`` is True only when every
    fund month has a DGS3MO value (a clean inner join); partial/absent coverage → zeros."""
    if rf is None:
        return [0.0] * len(months), False, ""
    if all(m in rf.returns for m in months):
        return [rf.returns[m] for m in months], True, ""
    # partial coverage: fall back to 0 for the whole series (honest, disclosed in the note)
    return [0.0] * len(months), False, " — rf=0 (DGS3MO missing months)"


def _nonempty(series: BenchmarkSeries | None) -> BenchmarkSeries | None:
    """Treat a benchmark with no returns as absent (an empty fetch shouldn't claim a source)."""
    return series if series is not None and series.returns else None


def _drawdown_facts(drafts: list[_FactDraft], series: list[float], months: list[str]) -> None:
    # max_drawdown can't raise here (n >= 2 by the caller's guard, lengths aligned), so it
    # always yields a depth (0.0 when the series only rises). calmar raises on a 0 depth, which
    # _safe skips (dashboard shows "—").
    dd = M.max_drawdown(series, months=months)
    drafts.append(_FactDraft(metric="max_drawdown", value=dd.depth,
                             note=_NOTES["max_drawdown"]))
    _safe(drafts, "calmar", _NOTES["calmar"], lambda: M.calmar(series, months=months))


def _smoothing_fact(drafts: list[_FactDraft], series: list[float],
                    rf_aligned: list[float], rf_note: str) -> None:
    """Emit smoothing_adj_sharpe ONLY when lag-1 autocorr > 0.30 (the Lo-2002 flag fires)."""
    try:
        rho = M.lag1_autocorr(series)
    except M.MetricsError:
        return
    if rho <= _SMOOTHING_RHO:
        return
    _safe(drafts, "smoothing_adj_sharpe", _NOTES["smoothing_adj_sharpe"] + rf_note,
          lambda: M.smoothing_adjusted_sharpe(series, rf_aligned))


def _benchmark_facts(drafts: list[_FactDraft], returns: dict[str, float],
                     bench: BenchmarkSeries) -> None:
    """Correlation/beta/alpha/TE/IR on the fund∩benchmark common window. Suppressed entirely
    when the common window has < 12 months; every fact flags '<36m' when < 36."""
    try:
        months, fund_w, bench_w = M.common_window(returns, bench.returns)
    except M.MetricsError:
        return
    cn = len(months)
    if cn < _MIN_BENCH_WINDOW:
        return
    flag = f" — short common window ({cn}m < 36m)" if cn < _SHORT_WINDOW else ""
    bid = bench.benchmark_id
    # The provenance window for every benchmark-relative fact is the COMMON window these stats
    # were computed on (NOT the fund's full span), so memos cite the right n_months/window (R1-F3).
    common_w = (_d(months[0]), _d(months[-1]), cn)

    def _add(metric: str, fn) -> None:  # type: ignore[no-untyped-def]
        try:
            drafts.append(_FactDraft(metric=metric, value=float(fn()),
                                     note=_NOTES[metric] + flag, benchmark_id=bid,
                                     window=common_w))
        except M.MetricsError:
            pass

    _add("correlation", lambda: M.correlation(fund_w, bench_w))
    _add("beta", lambda: M.beta_alpha(fund_w, bench_w).beta)
    _add("alpha_ann", lambda: (1.0 + M.beta_alpha(fund_w, bench_w).alpha_monthly) ** 12 - 1.0)
    _add("tracking_error", lambda: M.tracking_error(fund_w, bench_w))
    _add("information_ratio", lambda: M.information_ratio(fund_w, bench_w))


def _build_series(returns: dict[str, float], bench: BenchmarkSeries | None) -> FundSeries:
    months = sorted(returns)
    series = [returns[m] for m in months]
    wealth = _wealth(series)
    drawdown = _drawdown_curve(wealth)
    bench_wealth = _aligned_benchmark_wealth(months, bench)
    return FundSeries(months=months, returns=series, wealth=wealth, drawdown=drawdown,
                      benchmark_wealth=bench_wealth)


def _aligned_benchmark_wealth(
    months: list[str], bench: BenchmarkSeries | None
) -> list[float | None]:
    """Benchmark growth-of-$1000 wealth aligned POSITION-WISE to ``months``.

    ``benchmark_wealth[i]`` is the benchmark's compounded wealth level at ``months[i]`` (the
    index is seeded at the first overlapping month, mirroring the fund's base), or ``None`` for
    a month the benchmark does not cover (fund extends past the benchmark, a stale benchmark
    missing recent months, or an interior gap). This lets the overlay chart align the benchmark
    by date instead of by raw position — the previous shorter, unmapped array silently plotted
    the benchmark against the wrong months on any partial overlap (R1-F2).

    Returns ``[]`` when there is NO overlapping month at all (no benchmark line to draw).
    """
    if bench is None or not any(m in bench.returns for m in months):
        return []
    out: list[float | None] = []
    level = 1000.0
    for m in months:
        r = bench.returns.get(m)
        if r is None:
            out.append(None)        # gap month: hold the level, emit nothing for this date
            continue
        level *= 1.0 + r
        out.append(level)
    return out


def _wealth(series: list[float], *, base: float = 1000.0) -> list[float]:
    out: list[float] = []
    level = base
    for r in series:
        level *= 1.0 + r
        out.append(level)
    return out


def _drawdown_curve(wealth: list[float]) -> list[float]:
    out: list[float] = []
    peak = float("-inf")
    for v in wealth:
        peak = max(peak, v)
        out.append(v / peak - 1.0)
    return out


def _d(month: str) -> date:
    return date.fromisoformat(month + "-01")


_EPOCH = date(1970, 1, 1)
