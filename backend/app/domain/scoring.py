"""Deterministic manager screening + scoring (the code layer between hard filters and the LLM).

Pure functions, hand-computed-testable:
* ``effective_days_to_cash`` — notice + worst-case time-to-next-redemption + gate-induced delay,
  degraded by lockup, bucketed on the CFA time-to-cash scale. The worked demo case (quarterly +
  90-day notice + 25% gate) lands in ``illiquid`` and fails a "quarterly liquidity" mandate.
* ``hard_filters`` — pass/fail mandate constraints with a per-rule reason + fact reference.
* ``peer_zscores`` — None-safe peer z-scores (ddof=1) on a metric across the eligible peers.
* ``composite_score`` — weighted blend of metric z-scores → 0..100, with renormalization when a
  metric is missing.
* ``red_flags`` — smoothing / short-track / AUM-outlier deductions (transparent, each itemized).

Nothing here touches the DB; the mandates service assembles the inputs and persists the output.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

# CFA time-to-cash buckets: thresholds in days.
_BUCKET_WEEK = 7
_BUCKET_QUARTER = 90
_BUCKET_YEAR = 365

# redemption frequency → worst-case window length (days to the next redemption date).
_FREQ_WINDOW = {"monthly": 30, "quarterly": 90, "semiannual": 182, "annual": 365}
_DEFAULT_WINDOW = 365  # unknown frequency → treat as illiquid-ish + flag


@dataclass(frozen=True)
class EffectiveLiquidity:
    days: int
    bucket: str  # liquid_week | liquid_quarter | semi_liquid | illiquid
    gated_quarters: int
    explanation: str


@dataclass(frozen=True)
class FailedFilter:
    rule: str
    detail: str
    fact_ref: str  # metric name or term key the failure is grounded in


@dataclass(frozen=True)
class RedFlag:
    kind: str       # smoothing | short_track | aum_outlier
    detail: str
    deduction: int  # points removed from the composite (applied with a floor of 0)


@dataclass
class MandateParams:
    """Screening constraints. Optional bands are None when unconstrained."""

    max_liquidity_bucket: str = "illiquid"
    target_vol_min: float | None = None
    target_vol_max: float | None = None
    max_drawdown: float | None = None  # tolerance as a NEGATIVE depth, e.g. -0.25
    strategies_include: list[str] = field(default_factory=list)
    strategies_exclude: list[str] = field(default_factory=list)
    min_track_months: int = 0


# bucket ordering for "<=" comparisons (lower index = more liquid).
_BUCKET_ORDER = ["liquid_week", "liquid_quarter", "semi_liquid", "illiquid"]


def _bucket_for(days: int) -> str:
    if days < _BUCKET_WEEK:
        return "liquid_week"
    if days < _BUCKET_QUARTER:
        return "liquid_quarter"
    if days < _BUCKET_YEAR:
        return "semi_liquid"
    return "illiquid"


def effective_days_to_cash(
    redemption_frequency: str | None,
    notice_days: float | None,
    gate_pct: float | None,
    lockup_months: float | None,
    *,
    as_of_month_offset: int = 0,
) -> EffectiveLiquidity:
    """Worst-case days to fully exit a position.

    ``effective = notice + gated_quarters × window (+ lockup if still inside)``, where the gate
    forces sequential redemption windows: a 25% gate caps each window at 25% of the position, so
    a full exit needs ceil(1 / 0.25) = 4 windows. ``as_of_month_offset`` shifts the assumed
    lockup remaining (0 = today); we assume the worst case (inside lockup) when a lockup exists.
    """
    freq = (redemption_frequency or "").strip().lower()
    window = _FREQ_WINDOW.get(freq, _DEFAULT_WINDOW)
    unknown_freq = freq not in _FREQ_WINDOW
    notice = int(notice_days) if notice_days is not None else 0
    gate = gate_pct if gate_pct is not None else 0.0
    # gate may arrive as a percent (25.0) or a fraction (0.25) — normalize to a fraction in (0, 1].
    gate_frac = gate / 100.0 if gate > 1.0 else gate
    gated_quarters = math.ceil(1.0 / gate_frac) if gate_frac > 0.0 else 1

    days = notice + gated_quarters * window
    parts = [f"notice {notice}d", f"{gated_quarters}×{window}d redemption window(s)"]

    lock = int(lockup_months) if lockup_months is not None else 0
    lock_remaining = max(0, lock - as_of_month_offset)
    if lock_remaining > 0:
        lock_days = lock_remaining * 30
        days += lock_days
        parts.append(f"lockup {lock_remaining}mo (+{lock_days}d)")

    bucket = _bucket_for(days)
    freq_note = " (frequency unknown → assumed annual)" if unknown_freq else ""
    explanation = (
        f"{' + '.join(parts)} = {days}d → {bucket}"
        + (f"; gate {gate_frac:.0%} → {gated_quarters} sequential windows" if gate_frac > 0 else "")
        + freq_note
    )
    return EffectiveLiquidity(days=days, bucket=bucket, gated_quarters=gated_quarters,
                              explanation=explanation)


def bucket_at_most(bucket: str, ceiling: str) -> bool:
    """True if ``bucket`` is at least as liquid as ``ceiling`` (<= on the CFA scale)."""
    return _BUCKET_ORDER.index(bucket) <= _BUCKET_ORDER.index(ceiling)


@dataclass
class FundRow:
    """The screening view of one fund: identity + the computed facts hard filters read."""

    fund_id: str
    name: str
    strategy: str | None
    n_months: int
    vol: float | None
    max_drawdown: float | None  # negative depth
    liquidity: EffectiveLiquidity


def hard_filters(mandate: MandateParams, fund: FundRow) -> list[FailedFilter]:
    """Every binding mandate constraint the fund fails, each with a grounded reason."""
    fails: list[FailedFilter] = []
    if not bucket_at_most(fund.liquidity.bucket, mandate.max_liquidity_bucket):
        fails.append(FailedFilter(
            rule="liquidity", fact_ref="effective_liquidity",
            detail=(f"effective liquidity {fund.liquidity.bucket} "
                    f"({fund.liquidity.days}d) exceeds mandate max {mandate.max_liquidity_bucket}"),
        ))
    if mandate.target_vol_min is not None and fund.vol is not None \
            and fund.vol < mandate.target_vol_min:
        fails.append(FailedFilter(
            rule="vol_min", fact_ref="annualized_vol",
            detail=f"vol {fund.vol:.2%} below mandate floor {mandate.target_vol_min:.2%}"))
    if mandate.target_vol_max is not None and fund.vol is not None \
            and fund.vol > mandate.target_vol_max:
        fails.append(FailedFilter(
            rule="vol_max", fact_ref="annualized_vol",
            detail=f"vol {fund.vol:.2%} above mandate ceiling {mandate.target_vol_max:.2%}"))
    if mandate.max_drawdown is not None and fund.max_drawdown is not None \
            and fund.max_drawdown < mandate.max_drawdown:
        fails.append(FailedFilter(
            rule="max_drawdown", fact_ref="max_drawdown",
            detail=(f"max drawdown {fund.max_drawdown:.2%} worse than mandate "
                    f"tolerance {mandate.max_drawdown:.2%}")))
    strat = fund.strategy or ""
    if mandate.strategies_include and strat not in mandate.strategies_include:
        fails.append(FailedFilter(
            rule="strategy_include", fact_ref="strategy",
            detail=f"strategy {strat!r} not in include-list {mandate.strategies_include}"))
    if strat in mandate.strategies_exclude:
        fails.append(FailedFilter(
            rule="strategy_exclude", fact_ref="strategy",
            detail=f"strategy {strat!r} is excluded by mandate"))
    if fund.n_months < mandate.min_track_months:
        fails.append(FailedFilter(
            rule="min_track", fact_ref="n_months",
            detail=f"track {fund.n_months}m below mandate minimum {mandate.min_track_months}m"))
    return fails


# Variance at or below this is treated as zero (degenerate / all-peers-identical). An exact
# ``== 0.0`` test misses the float dust left by identical *decimal* peers (e.g. 0.10×3 leaves a
# residual variance ~1e-34), which would otherwise divide dust-by-dust into garbage z-scores.
_VARIANCE_EPS = 1e-12


def peer_zscores(values: dict[str, float | None]) -> dict[str, float | None]:
    """Per-peer z-score (ddof=1) of a single metric. None for peers without a value, and None
    for everyone when < 3 peers have values or the peer variance is effectively zero
    (degenerate — all peers identical, including identical decimals that leave float dust)."""
    present = {k: v for k, v in values.items() if v is not None}
    out: dict[str, float | None] = dict.fromkeys(values, None)
    if len(present) < 3:
        return out
    xs = list(present.values())
    mean = sum(xs) / len(xs)
    var = sum((x - mean) ** 2 for x in xs) / (len(xs) - 1)
    if var <= _VARIANCE_EPS:
        return out
    sd = math.sqrt(var)
    for k, v in present.items():
        out[k] = (v - mean) / sd
    return out


# composite weights. Only ``vol`` is sign-flipped: it is a positive magnitude where
# lower-is-better. ``maxdd`` is stored as a NEGATIVE depth (e.g. -0.25) where higher (closer to
# 0) is better — i.e. already "higher is better" like cagr/sharpe — so it must NOT be flipped.
DEFAULT_WEIGHTS: dict[str, float] = {
    "cagr": 0.30, "sharpe": 0.30, "maxdd": 0.20, "vol": 0.10, "pct_positive": 0.10,
}
_FLIPPED = {"vol"}


@dataclass(frozen=True)
class CompositeScore:
    score: float  # 0..100
    contributions: dict[str, float]  # metric -> weighted z contribution (post-renormalization)


def composite_score(
    z: dict[str, float | None], weights: dict[str, float] | None = None
) -> CompositeScore:
    """Weighted blend of metric z-scores → a 0..100 score (50 + 15·weighted_z, clamped).

    Missing z-scores drop out and the remaining weights renormalize to sum to 1, so a fund with
    partial metrics is scored fairly rather than penalized for the gap. Only ``vol`` is
    sign-flipped (a positive magnitude, lower is better); ``maxdd`` is a negative depth where
    higher is already better, so it is left unflipped."""
    w = weights if weights is not None else DEFAULT_WEIGHTS
    usable = {k: w[k] for k in w if z.get(k) is not None}
    total_w = sum(usable.values())
    contributions: dict[str, float] = {}
    if total_w == 0.0:
        return CompositeScore(score=50.0, contributions={})
    weighted_z = 0.0
    for k, wk in usable.items():
        zv = z[k]
        assert zv is not None  # filtered above (keeps mypy happy)
        signed = -zv if k in _FLIPPED else zv
        contribution = (wk / total_w) * signed
        contributions[k] = contribution
        weighted_z += contribution
    score = 50.0 + 15.0 * weighted_z
    return CompositeScore(score=_clamp(score, 0.0, 100.0), contributions=contributions)


@dataclass
class RedFlagInputs:
    lag1_autocorr: float | None
    smoothing_adj_sharpe: float | None
    sharpe: float | None
    n_months: int
    aum_musd: float | None
    peer_median_aum: float | None


_DEDUCTIONS = {"smoothing": 10, "short_track": 5, "aum_outlier": 5}


def red_flags(fund: RedFlagInputs) -> list[RedFlag]:
    """Transparent red-flag deductions: smoothing (Lo 2002), short track, AUM
    outlier (>3× or <0.1× peer median)."""
    flags: list[RedFlag] = []
    if fund.lag1_autocorr is not None and fund.lag1_autocorr > 0.30:
        delta = ""
        if fund.smoothing_adj_sharpe is not None and fund.sharpe is not None:
            delta = (f"; Sharpe {fund.sharpe:.2f} → smoothing-adjusted "
                     f"{fund.smoothing_adj_sharpe:.2f}")
        flags.append(RedFlag(
            kind="smoothing", deduction=_DEDUCTIONS["smoothing"],
            detail=f"lag-1 autocorrelation {fund.lag1_autocorr:.2f} > 0.30 (return smoothing){delta}",
        ))
    if fund.n_months < 36:
        flags.append(RedFlag(
            kind="short_track", deduction=_DEDUCTIONS["short_track"],
            detail=f"track record {fund.n_months}m < 36m (estimates unreliable)"))
    if fund.aum_musd is not None and fund.peer_median_aum is not None \
            and fund.peer_median_aum > 0:
        ratio = fund.aum_musd / fund.peer_median_aum
        if ratio > 3.0 or ratio < 0.1:
            flags.append(RedFlag(
                kind="aum_outlier", deduction=_DEDUCTIONS["aum_outlier"],
                detail=(f"AUM ${fund.aum_musd:.0f}mm is {ratio:.1f}× the peer median "
                        f"${fund.peer_median_aum:.0f}mm")))
    return flags


def apply_red_flags(score: float, flags: list[RedFlag]) -> float:
    """Subtract the flag deductions from a composite score, floored at 0."""
    return max(0.0, score - sum(f.deduction for f in flags))


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))
