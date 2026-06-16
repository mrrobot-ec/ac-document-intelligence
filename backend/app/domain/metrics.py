"""Pure fund-performance metrics. Conventions pinned to empyrical-reloaded
and golden-tested in tests/domain/test_metrics_golden.py:
geometric compounding; sample stdev (ddof=1); Sharpe = mean(monthly excess)/stdev(excess)*sqrt(12);
all-N downside deviation; wealth-index max drawdown; full-period Calmar.

No pandas here — plain lists + numpy keeps the functions trivially testable and dependency-light.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

_MIN_N = 2  # variance needs ddof=1
_EPS = 1e-12  # float-dust floor: identical non-zero series give std ~1e-18, not exactly 0.0


class MetricsError(ValueError):
    """Series too short, mismatched, or degenerate for the requested metric."""


@dataclass(frozen=True)
class Drawdown:
    depth: float                 # negative decimal, e.g. -0.20
    peak_month: str
    trough_month: str
    recovery_month: str | None   # None = not yet recovered


@dataclass(frozen=True)
class BetaAlpha:
    beta: float
    alpha_monthly: float


def _arr(returns: list[float], name: str = "returns") -> np.ndarray:
    if len(returns) < _MIN_N:
        raise MetricsError(f"{name}: need >= {_MIN_N} months, got {len(returns)}")
    return np.asarray(returns, dtype=float)


def _paired(a: list[float], b: list[float]) -> tuple[np.ndarray, np.ndarray]:
    if len(a) != len(b):
        raise MetricsError(f"length mismatch: {len(a)} vs {len(b)}")
    return _arr(a, "series_a"), _arr(b, "series_b")


def cumulative_return(returns: list[float]) -> float:
    return float(np.prod(1.0 + _arr(returns)) - 1.0)


def annualized_return(returns: list[float]) -> float:
    arr = _arr(returns)
    total = float(np.prod(1.0 + arr))
    if total <= 0.0:
        raise MetricsError("wealth index went non-positive; CAGR undefined")
    return float(total ** (12.0 / len(arr)) - 1.0)


def annualized_vol(returns: list[float]) -> float:
    return float(np.std(_arr(returns), ddof=1) * math.sqrt(12.0))


def sharpe(returns: list[float], rf_monthly: list[float]) -> float:
    f, rf = _paired(returns, rf_monthly)
    excess = f - rf
    sd = float(np.std(excess, ddof=1))
    if sd < _EPS:
        raise MetricsError("zero-variance excess series; Sharpe undefined")
    return float(np.mean(excess)) / sd * math.sqrt(12.0)


def sortino(returns: list[float], *, mar_monthly: float = 0.0) -> float:
    arr = _arr(returns)
    downside = np.minimum(arr - mar_monthly, 0.0)
    dd = math.sqrt(float(np.sum(downside**2)) / len(arr))  # divide by ALL n
    if dd < _EPS:
        raise MetricsError("no downside observations; Sortino undefined")
    return (float(np.mean(arr)) - mar_monthly) / dd * math.sqrt(12.0)


def max_drawdown(returns: list[float], *, months: list[str]) -> Drawdown:
    arr = _arr(returns)
    if len(months) != len(arr):
        raise MetricsError("months/returns length mismatch")
    wealth = np.cumprod(1.0 + arr)
    peaks = np.maximum.accumulate(wealth)
    dd_series = wealth / peaks - 1.0
    trough_i = int(np.argmin(dd_series))
    depth = float(dd_series[trough_i])
    if depth > -_EPS:  # no dip (or float-dust dip): treat as zero drawdown
        return Drawdown(0.0, months[0], months[0], months[0])
    peak_i = int(np.argmax(wealth[: trough_i + 1]))
    recovery: str | None = None
    for j in range(trough_i + 1, len(arr)):
        if wealth[j] >= wealth[peak_i]:
            recovery = months[j]
            break
    return Drawdown(depth, months[peak_i], months[trough_i], recovery)


def calmar(returns: list[float], *, months: list[str]) -> float:
    dd = max_drawdown(returns, months=months)
    if abs(dd.depth) < _EPS:
        raise MetricsError("no drawdown; Calmar undefined")
    return annualized_return(returns) / abs(dd.depth)


def correlation(a: list[float], b: list[float]) -> float:
    x, y = _paired(a, b)
    if float(np.std(x, ddof=1)) < _EPS or float(np.std(y, ddof=1)) < _EPS:
        raise MetricsError("zero-variance series; correlation undefined")
    return float(np.corrcoef(x, y)[0, 1])


def beta_alpha(fund: list[float], bench: list[float]) -> BetaAlpha:
    f, b = _paired(fund, bench)
    varb = float(np.var(b, ddof=1))
    if varb < _EPS:
        raise MetricsError("zero-variance benchmark; beta undefined")
    cov = float(np.cov(f, b, ddof=1)[0, 1])
    beta = cov / varb
    return BetaAlpha(beta=beta, alpha_monthly=float(np.mean(f)) - beta * float(np.mean(b)))


def tracking_error(fund: list[float], bench: list[float]) -> float:
    f, b = _paired(fund, bench)
    return float(np.std(f - b, ddof=1) * math.sqrt(12.0))


def information_ratio(fund: list[float], bench: list[float]) -> float:
    f, b = _paired(fund, bench)
    te = tracking_error(fund, bench)
    if te < _EPS:
        raise MetricsError("zero tracking error; IR undefined")
    return float(np.mean(f - b)) * 12.0 / te


def pct_positive_months(returns: list[float]) -> float:
    arr = _arr(returns)
    return float(np.mean(arr > 0.0))


def lag1_autocorr(returns: list[float]) -> float:
    arr = _arr(returns)
    if len(arr) < 3:
        raise MetricsError("need >= 3 months for lag-1 autocorrelation")
    return correlation(list(arr[:-1]), list(arr[1:]))


def smoothing_adjusted_sharpe(returns: list[float], rf_monthly: list[float]) -> float:
    """Lo (2002) autocorrelation-adjusted annualization factor, first-order (only the
    lag-1 rho is surfaced). The raw Sharpe assumes IID monthly returns and annualizes
    by sqrt(12); positive return-smoothing autocorrelation makes that overstate the true
    annual Sharpe, so we replace sqrt(q) with sqrt(q + 2*rho*(q-1)) in the denominator.
    For rho > 0 that denominator exceeds sqrt(q), so the factor shrinks the Sharpe below
    raw; for rho <= 0 (no smoothing benefit to remove) we fall back to the raw Sharpe.
    """
    rho = lag1_autocorr(returns)
    raw = sharpe(returns, rf_monthly)
    if rho <= 0.0:
        return raw
    q = 12.0
    return raw * (math.sqrt(q) / math.sqrt(q + 2.0 * rho * (q - 1.0)))


def common_window(
    a: dict[str, float], b: dict[str, float]
) -> tuple[list[str], list[float], list[float]]:
    """Inner-join two month->return maps on shared months (chronological by ISO
    'YYYY-MM' key order). Returns (months, values_a, values_b) aligned position-wise.
    Comparative analytics (correlation/beta/IR) must run on this overlapping window only.
    """
    months = sorted(set(a) & set(b))
    if len(months) < _MIN_N:
        raise MetricsError(f"common window too short: {len(months)} months")
    return months, [a[m] for m in months], [b[m] for m in months]
