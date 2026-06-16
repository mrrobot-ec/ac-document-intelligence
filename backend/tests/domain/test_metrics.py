"""Hand-computable cases pin each convention BEFORE the golden fixtures exist.
Series values chosen so expected numbers are exactly derivable."""
from __future__ import annotations

import math

import pytest

from app.domain.metrics import (
    MetricsError,
    annualized_return,
    annualized_vol,
    beta_alpha,
    calmar,
    common_window,
    correlation,
    cumulative_return,
    information_ratio,
    lag1_autocorr,
    max_drawdown,
    pct_positive_months,
    sharpe,
    smoothing_adjusted_sharpe,
    sortino,
    tracking_error,
)

R3 = [0.10, -0.05, 0.02]                      # 3 months
RF3 = [0.001, 0.001, 0.001]


def test_cumulative_return_is_geometric():
    assert cumulative_return(R3) == pytest.approx(1.10 * 0.95 * 1.02 - 1, abs=1e-12)


def test_annualized_return_is_cagr():
    total = 1.10 * 0.95 * 1.02
    assert annualized_return(R3) == pytest.approx(total ** (12 / 3) - 1, abs=1e-12)


def test_annualized_vol_uses_sample_stdev():
    mean = sum(R3) / 3
    var = sum((x - mean) ** 2 for x in R3) / 2          # ddof=1
    assert annualized_vol(R3) == pytest.approx(math.sqrt(var) * math.sqrt(12), abs=1e-12)


def test_sharpe_monthly_excess_times_sqrt12():
    ex = [r - f for r, f in zip(R3, RF3, strict=True)]
    mean = sum(ex) / 3
    sd = math.sqrt(sum((x - mean) ** 2 for x in ex) / 2)
    assert sharpe(R3, RF3) == pytest.approx(mean / sd * math.sqrt(12), abs=1e-12)


def test_sortino_downside_divides_by_all_n():
    # MAR = 0: downside deviations are min(r, 0); divide by N=3 not count(neg)=1
    dd = math.sqrt((0.05**2) / 3)
    mean = sum(R3) / 3
    assert sortino(R3, mar_monthly=0.0) == pytest.approx(mean / dd * math.sqrt(12), abs=1e-12)


def test_max_drawdown_wealth_index_and_dates():
    months = ["2024-01", "2024-02", "2024-03", "2024-04"]
    rets = [0.10, -0.20, 0.05, 0.30]
    dd = max_drawdown(rets, months=months)
    assert dd.depth == pytest.approx(-0.20, abs=1e-12)
    assert dd.peak_month == "2024-01" and dd.trough_month == "2024-02"
    assert dd.recovery_month == "2024-04"      # 1.1*0.8*1.05*1.3 = 1.2012 > 1.10 peak


def test_max_drawdown_no_recovery_is_none():
    dd = max_drawdown([0.10, -0.20], months=["2024-01", "2024-02"])
    assert dd.recovery_month is None


def test_calmar_is_cagr_over_abs_maxdd():
    rets = [0.10, -0.20, 0.05, 0.30]
    expected = annualized_return(rets) / 0.20
    assert calmar(rets, months=["2024-01", "2024-02", "2024-03", "2024-04"]) == pytest.approx(
        expected, abs=1e-12
    )


def test_correlation_beta_alpha_on_paired_series():
    f = [0.02, -0.01, 0.03, 0.00]
    b = [0.01, -0.02, 0.02, 0.01]
    rho = correlation(f, b)
    ba = beta_alpha(f, b)
    # beta = cov(f,b)/var(b) with ddof=1; alpha = mean(f) - beta*mean(b), monthly
    mf, mb = sum(f) / 4, sum(b) / 4
    cov = sum((x - mf) * (y - mb) for x, y in zip(f, b, strict=True)) / 3
    varb = sum((y - mb) ** 2 for y in b) / 3
    assert ba.beta == pytest.approx(cov / varb, abs=1e-12)
    assert ba.alpha_monthly == pytest.approx(mf - (cov / varb) * mb, abs=1e-12)
    assert -1.0 <= rho <= 1.0


def test_tracking_error_and_information_ratio():
    f = [0.02, -0.01, 0.03, 0.00]
    b = [0.01, -0.02, 0.02, 0.01]
    act = [x - y for x, y in zip(f, b, strict=True)]
    mean = sum(act) / 4
    te_m = math.sqrt(sum((a - mean) ** 2 for a in act) / 3)
    assert tracking_error(f, b) == pytest.approx(te_m * math.sqrt(12), abs=1e-12)
    assert information_ratio(f, b) == pytest.approx(
        (mean * 12) / (te_m * math.sqrt(12)), abs=1e-12
    )


def test_pct_positive_months():
    assert pct_positive_months([0.01, -0.01, 0.0, 0.02]) == pytest.approx(0.5)


def test_lag1_autocorr_of_alternating_series_is_negative():
    assert lag1_autocorr([0.01, -0.01, 0.01, -0.01, 0.01, -0.01]) < -0.9


def test_smoothing_adjusted_sharpe_shrinks_when_autocorr_positive():
    # A genuinely smoothed (positively autocorrelated) series: persistent upward drift
    # gives lag-1 rho > 0, which is the regime the Lo adjustment shrinks. (The original
    # plan fixture was a sawtooth with rho < 0, hitting the raw fallback — see metrics
    # docstring; the negative-rho fallback branch is covered separately below.)
    smoothed = [0.010, 0.012, 0.013, 0.014, 0.015, 0.016, 0.017, 0.018]
    rf = [0.0] * 8
    assert lag1_autocorr(smoothed) > 0.0
    assert smoothing_adjusted_sharpe(smoothed, rf) < sharpe(smoothed, rf)


def test_smoothing_adjusted_sharpe_falls_back_to_raw_when_autocorr_not_positive():
    # Sawtooth -> lag-1 rho < 0: no smoothing premium to remove, so return raw Sharpe.
    sawtooth = [0.01, -0.01, 0.01, -0.01, 0.01, -0.01]
    rf = [0.0] * 6
    assert lag1_autocorr(sawtooth) < 0.0
    assert smoothing_adjusted_sharpe(sawtooth, rf) == sharpe(sawtooth, rf)


def test_common_window_inner_joins_by_month():
    a = {"2024-01": 0.01, "2024-02": 0.02, "2024-03": 0.03}
    b = {"2024-02": 0.05, "2024-03": 0.06, "2024-04": 0.07}
    months, fa, fb = common_window(a, b)
    assert months == ["2024-02", "2024-03"]
    assert fa == [0.02, 0.03] and fb == [0.05, 0.06]


def test_common_window_too_short_raises() -> None:
    with pytest.raises(MetricsError):
        common_window({"2024-01": 0.01}, {"2024-01": 0.02})


@pytest.mark.parametrize("bad", [[], [0.01]])
def test_too_short_series_raises(bad):
    with pytest.raises(MetricsError):
        annualized_vol(bad)
    with pytest.raises(MetricsError):
        sharpe(bad, [0.0] * len(bad))


def test_mismatched_lengths_raise():
    with pytest.raises(MetricsError):
        sharpe([0.01, 0.02], [0.0])


def test_zero_variance_sharpe_raises():
    with pytest.raises(MetricsError):
        sharpe([0.01, 0.01, 0.01], [0.0, 0.0, 0.0])


# ── branch-coverage micro-tests (edge/error paths) ────────────────────────────


def test_cumulative_return_short_series_raises():
    with pytest.raises(MetricsError):
        cumulative_return([0.01])


def test_annualized_return_non_positive_wealth_raises():
    # 1 + (-1.0) = 0 -> total wealth 0 -> CAGR undefined
    with pytest.raises(MetricsError):
        annualized_return([-1.0, 0.05])


def test_sortino_no_downside_raises():
    # all returns >= MAR -> zero downside deviation -> undefined
    with pytest.raises(MetricsError):
        sortino([0.01, 0.02, 0.03], mar_monthly=0.0)


def test_max_drawdown_months_length_mismatch_raises():
    with pytest.raises(MetricsError):
        max_drawdown([0.01, 0.02], months=["2024-01"])


def test_max_drawdown_all_positive_has_zero_depth():
    dd = max_drawdown([0.01, 0.02, 0.03], months=["2024-01", "2024-02", "2024-03"])
    assert dd.depth == 0.0
    assert dd.peak_month == dd.trough_month == dd.recovery_month == "2024-01"


def test_calmar_no_drawdown_raises():
    with pytest.raises(MetricsError):
        calmar([0.01, 0.02, 0.03], months=["2024-01", "2024-02", "2024-03"])


def test_correlation_zero_variance_raises():
    with pytest.raises(MetricsError):
        correlation([0.01, 0.01, 0.01], [0.02, 0.03, 0.04])


def test_beta_alpha_zero_variance_benchmark_raises():
    # constant benchmark -> zero variance; use exactly-representable 1.0 so np.var is
    # exactly 0.0 (e.g. 0.05 leaves a ~1e-35 float residual that dodges the == 0 guard).
    with pytest.raises(MetricsError):
        beta_alpha([0.01, 0.02, 0.03], [1.0, 1.0, 1.0])


def test_information_ratio_zero_tracking_error_raises():
    # fund == bench -> active returns all zero -> TE == 0 -> undefined
    with pytest.raises(MetricsError):
        information_ratio([0.01, 0.02, 0.03], [0.01, 0.02, 0.03])


def test_lag1_autocorr_too_short_raises():
    with pytest.raises(MetricsError):
        lag1_autocorr([0.01, 0.02])


# ── float-dust variance guards (identical NON-zero series) ────────────────────
# A series of identical non-zero values (e.g. [0.1]*6) has a sample stdev of
# ~1.5e-17 — genuine float dust, NOT exactly 0.0 — so the old `== 0.0` guards let
# garbage corrcoef/huge Sharpe through. The `< _EPS` guards must raise instead.
# (Sanity-checked below: float(np.std([0.1]*6, ddof=1)) != 0.0 yet < 1e-12.)
_DUST = [0.1] * 6  # identical non-zero values → std ~1.5e-17, dodges `== 0.0`


def test_dust_series_has_nonzero_but_subepsilon_variance():
    # Documents WHY the epsilon guard is needed: this std is non-zero (so the old
    # exact-zero guard would NOT fire) yet far below _EPS (so the new guard does).
    sd = math.sqrt(sum((x - sum(_DUST) / len(_DUST)) ** 2 for x in _DUST) / (len(_DUST) - 1))
    assert sd != 0.0
    assert sd < 1e-12


def test_sharpe_identical_nonzero_series_raises():
    with pytest.raises(MetricsError):
        sharpe(_DUST, [0.0] * len(_DUST))


def test_correlation_identical_nonzero_series_raises():
    # constant x (dust variance), genuinely varying y → corrcoef would be garbage NaN
    with pytest.raises(MetricsError):
        correlation(_DUST, [0.01, -0.02, 0.03, 0.00, 0.02, -0.01])


def test_beta_alpha_identical_nonzero_benchmark_raises():
    with pytest.raises(MetricsError):
        beta_alpha([0.01, -0.02, 0.03, 0.00, 0.02, -0.01], _DUST)


def test_information_ratio_identical_active_series_raises():
    # fund and bench each constant but offset → identical non-zero active returns
    # ([0.1]*6), so tracking error is float dust (~1.5e-17), not exactly 0.0.
    fund = [0.2] * 6
    bench = [0.1] * 6
    with pytest.raises(MetricsError):
        information_ratio(fund, bench)


def test_sortino_identical_positive_series_no_downside_raises():
    # Identical positive returns have zero downside → Sortino undefined. (Downside
    # is structurally exact-zero here, but the `< _EPS` guard covers it too.)
    with pytest.raises(MetricsError):
        sortino(_DUST, mar_monthly=0.0)
