"""Pure scoring/screening domain tests — hand-computed cases incl. the spec's gate worked case."""
from __future__ import annotations

import pytest

from app.domain.scoring import (
    DEFAULT_WEIGHTS,
    EffectiveLiquidity,
    FundRow,
    MandateParams,
    RedFlagInputs,
    apply_red_flags,
    bucket_at_most,
    composite_score,
    effective_days_to_cash,
    hard_filters,
    peer_zscores,
    red_flags,
)


# ── effective_days_to_cash ────────────────────────────────────────────────────
def test_gate_worked_case_lands_illiquid():
    # spec: quarterly + 90-day notice + 25% gate → 4 gated quarters → fails "quarterly liquidity".
    el = effective_days_to_cash("quarterly", 90, 25, 0)
    assert el.gated_quarters == 4
    assert el.days == 90 + 4 * 90          # 450
    assert el.bucket == "illiquid"
    assert "4 sequential windows" in el.explanation


def test_monthly_no_gate_is_liquid_quarter():
    el = effective_days_to_cash("monthly", 30, 0, 0)
    assert el.gated_quarters == 1
    assert el.days == 30 + 30              # 60 → < 90
    assert el.bucket == "liquid_quarter"


def test_very_fast_redemption_is_liquid_week():
    el = effective_days_to_cash("monthly", 0, 0, 0)
    # window for monthly is 30 → 30 days, still liquid_quarter; force a sub-7 path via daily-ish
    # (no daily freq, so this checks the boundary stays liquid_quarter, not week)
    assert el.bucket == "liquid_quarter"


def test_unknown_frequency_flags_and_assumes_annual():
    el = effective_days_to_cash("biweekly", 10, 0, 0)
    assert el.days == 10 + 365
    assert el.bucket == "illiquid"
    assert "frequency unknown" in el.explanation


def test_lockup_inside_adds_days():
    el = effective_days_to_cash("monthly", 30, 0, 12)
    assert el.days == 30 + 30 + 12 * 30   # 420
    assert "lockup 12mo" in el.explanation


def test_lockup_expired_via_offset():
    # offset past the lockup → no lockup penalty
    el = effective_days_to_cash("monthly", 30, 0, 12, as_of_month_offset=12)
    assert el.days == 60
    assert "lockup" not in el.explanation


def test_gate_as_fraction_normalizes():
    # a gate given as a fraction (0.25) must behave identically to 25
    el = effective_days_to_cash("quarterly", 90, 0.25, 0)
    assert el.gated_quarters == 4


def test_none_terms_default_to_zero():
    el = effective_days_to_cash(None, None, None, None)
    assert el.days == 365                  # unknown freq window, no notice/gate/lockup
    assert el.gated_quarters == 1


def test_bucket_boundaries():
    assert effective_days_to_cash("monthly", 0, 50, 0).gated_quarters == 2  # ceil(1/0.5)


def test_liquid_week_bucket():
    # a hand-built 6-day liquidity → liquid_week (exercises the < 7 branch)
    from app.domain.scoring import _bucket_for

    assert _bucket_for(6) == "liquid_week"
    assert _bucket_for(7) == "liquid_quarter"
    assert _bucket_for(89) == "liquid_quarter"
    assert _bucket_for(90) == "semi_liquid"
    assert _bucket_for(364) == "semi_liquid"
    assert _bucket_for(365) == "illiquid"


def test_bucket_at_most():
    assert bucket_at_most("liquid_quarter", "semi_liquid") is True
    assert bucket_at_most("illiquid", "liquid_quarter") is False
    assert bucket_at_most("semi_liquid", "semi_liquid") is True


# ── hard_filters ──────────────────────────────────────────────────────────────
def _liq(bucket: str = "liquid_quarter", days: int = 60) -> EffectiveLiquidity:
    return EffectiveLiquidity(days=days, bucket=bucket, gated_quarters=1, explanation="x")


def _fund(**kw) -> FundRow:
    base = dict(fund_id="f1", name="F", strategy="Credit", n_months=24, vol=0.08,
                max_drawdown=-0.10, liquidity=_liq())
    base.update(kw)
    return FundRow(**base)  # type: ignore[arg-type]


def test_gate_fund_fails_quarterly_mandate_end_to_end():
    gate_liq = effective_days_to_cash("quarterly", 90, 25, 12)
    fund = _fund(liquidity=gate_liq)
    mandate = MandateParams(max_liquidity_bucket="liquid_quarter")
    fails = hard_filters(mandate, fund)
    assert any(f.rule == "liquidity" and f.fact_ref == "effective_liquidity" for f in fails)


def test_vol_band_filters():
    m = MandateParams(target_vol_min=0.05, target_vol_max=0.10)
    assert hard_filters(m, _fund(vol=0.03))[0].rule == "vol_min"
    assert hard_filters(m, _fund(vol=0.20))[0].rule == "vol_max"
    assert hard_filters(m, _fund(vol=0.08)) == []


def test_drawdown_tolerance():
    m = MandateParams(max_drawdown=-0.15)
    assert hard_filters(m, _fund(max_drawdown=-0.25))[0].rule == "max_drawdown"
    assert hard_filters(m, _fund(max_drawdown=-0.10)) == []


def test_strategy_include_exclude():
    inc = MandateParams(strategies_include=["Credit", "CTA"])
    assert hard_filters(inc, _fund(strategy="Global Macro"))[0].rule == "strategy_include"
    assert hard_filters(inc, _fund(strategy="Credit")) == []
    exc = MandateParams(strategies_exclude=["Credit"])
    assert hard_filters(exc, _fund(strategy="Credit"))[0].rule == "strategy_exclude"


def test_min_track_filter():
    m = MandateParams(min_track_months=36)
    assert hard_filters(m, _fund(n_months=24))[0].rule == "min_track"
    assert hard_filters(m, _fund(n_months=48)) == []


def test_none_metrics_skip_band_filters():
    # a fund missing vol/maxdd is not failed on those bands (the data simply isn't there)
    m = MandateParams(target_vol_min=0.05, max_drawdown=-0.15)
    assert hard_filters(m, _fund(vol=None, max_drawdown=None)) == []


def test_no_strategy_treated_as_empty():
    inc = MandateParams(strategies_include=["Credit"])
    assert hard_filters(inc, _fund(strategy=None))[0].rule == "strategy_include"


# ── peer_zscores ──────────────────────────────────────────────────────────────
def test_zscores_hand_computed():
    z = peer_zscores({"a": 1.0, "b": 2.0, "c": 3.0})
    # mean 2, sd = sqrt(1) = 1 → z = -1, 0, 1
    assert z == {"a": pytest.approx(-1.0), "b": pytest.approx(0.0), "c": pytest.approx(1.0)}


def test_zscores_none_safe():
    z = peer_zscores({"a": 1.0, "b": None, "c": 3.0, "d": 5.0})
    assert z["b"] is None
    assert z["a"] is not None and z["c"] is not None


def test_zscores_under_three_peers_all_none():
    assert peer_zscores({"a": 1.0, "b": 2.0}) == {"a": None, "b": None}


def test_zscores_zero_variance_all_none():
    assert peer_zscores({"a": 5.0, "b": 5.0, "c": 5.0}) == {"a": None, "b": None, "c": None}


def test_zscores_identical_decimal_peers_all_none():
    # Regression (R2-F2): identical *decimal* peers (0.10×3) are not exactly representable, so
    # ddof=1 variance is float dust (~1e-34), not exactly 0.0. An exact `== 0.0` guard would miss
    # it and divide dust-by-dust into garbage z-scores; the tolerance guard must treat them as
    # degenerate (all None), exactly like the integer-valued zero-variance case.
    assert peer_zscores({"a": 0.10, "b": 0.10, "c": 0.10}) == {"a": None, "b": None, "c": None}
    # also a realistic fee-like value (0.0175) and a small return (0.012)
    assert peer_zscores({"a": 0.0175, "b": 0.0175, "c": 0.0175}) == {"a": None, "b": None, "c": None}
    assert peer_zscores({"a": 0.012, "b": 0.012, "c": 0.012, "d": 0.012}) == {
        "a": None, "b": None, "c": None, "d": None}


def test_composite_rewards_shallow_drawdown_real_sign_convention():
    # Regression (R2-F1): max_drawdown is a NEGATIVE depth where higher (closer to 0) = shallower
    # = better. Three funds identical on every metric except drawdown depth must rank
    # shallowest-best. Drives the full peer-z → composite path on the real sign convention.
    #   A: -0.05 (shallowest / best), B: -0.15, C: -0.40 (deepest / worst)
    depths = {"A": -0.05, "B": -0.15, "C": -0.40}
    z = peer_zscores(depths)
    scores = {fid: composite_score({"maxdd": zv}).score for fid, zv in z.items()}
    ranked = sorted(scores, key=lambda fid: -scores[fid])
    assert ranked == ["A", "B", "C"]                 # shallowest first (NOT the inverted [C,B,A])
    assert scores["A"] > scores["B"] > scores["C"]   # strictly monotone in shallowness


# ── composite_score ───────────────────────────────────────────────────────────
def test_composite_neutral_when_all_zero():
    z = dict.fromkeys(DEFAULT_WEIGHTS, 0.0)
    cs = composite_score(z)
    assert cs.score == pytest.approx(50.0)


def test_composite_flips_only_vol():
    # Only vol is sign-flipped (a positive magnitude, lower-is-better). maxdd is a NEGATIVE depth
    # where higher (closer to 0) is already better, so it is NOT flipped — a positive maxdd z
    # (shallower than peers) must ADD to the score, like cagr/sharpe.
    z = {"cagr": 1.0, "sharpe": 1.0, "maxdd": 1.0, "vol": 1.0, "pct_positive": 1.0}
    cs = composite_score(z)
    # weighted_z = .30 + .30 + .20(maxdd, unflipped) - .10(vol) + .10 = 0.80 → 50 + 15*0.8 = 62
    assert cs.score == pytest.approx(62.0)
    assert cs.contributions["maxdd"] == pytest.approx(0.20)   # positive: shallow DD rewarded
    assert cs.contributions["vol"] == pytest.approx(-0.10)    # negative: high vol penalized


def test_composite_renormalizes_missing():
    # only cagr present (z=2) → renormalized weight 1.0 → 50 + 15*2 = 80
    z = {"cagr": 2.0, "sharpe": None, "maxdd": None, "vol": None, "pct_positive": None}
    cs = composite_score(z)
    assert cs.score == pytest.approx(80.0)
    assert set(cs.contributions) == {"cagr"}


def test_composite_clamps_high_and_low():
    assert composite_score({"cagr": 100.0}).score == 100.0
    assert composite_score({"cagr": -100.0}).score == 0.0


def test_composite_all_missing_is_neutral():
    cs = composite_score(dict.fromkeys(DEFAULT_WEIGHTS, None))
    assert cs.score == pytest.approx(50.0) and cs.contributions == {}


def test_composite_custom_weights():
    cs = composite_score({"cagr": 1.0}, {"cagr": 1.0})
    assert cs.score == pytest.approx(65.0)


# ── red_flags ─────────────────────────────────────────────────────────────────
def test_smoothing_flag_with_sharpe_delta():
    flags = red_flags(RedFlagInputs(lag1_autocorr=0.45, smoothing_adj_sharpe=0.9, sharpe=1.5,
                                    n_months=48, aum_musd=1000, peer_median_aum=1000))
    smoothing = [f for f in flags if f.kind == "smoothing"]
    assert smoothing and smoothing[0].deduction == 10
    assert "smoothing-adjusted 0.90" in smoothing[0].detail


def test_smoothing_flag_without_sharpe():
    flags = red_flags(RedFlagInputs(lag1_autocorr=0.45, smoothing_adj_sharpe=None, sharpe=None,
                                    n_months=48, aum_musd=1000, peer_median_aum=1000))
    assert any(f.kind == "smoothing" for f in flags)
    assert "→" not in next(f for f in flags if f.kind == "smoothing").detail


def test_short_track_flag():
    flags = red_flags(RedFlagInputs(lag1_autocorr=0.0, smoothing_adj_sharpe=None, sharpe=1.0,
                                    n_months=20, aum_musd=1000, peer_median_aum=1000))
    short = [f for f in flags if f.kind == "short_track"]
    assert short and short[0].deduction == 5


def test_aum_outlier_high_and_low():
    high = red_flags(RedFlagInputs(0.0, None, 1.0, 48, 5000, 1000))
    assert any(f.kind == "aum_outlier" for f in high)
    low = red_flags(RedFlagInputs(0.0, None, 1.0, 48, 50, 1000))
    assert any(f.kind == "aum_outlier" for f in low)


def test_aum_in_range_no_flag():
    flags = red_flags(RedFlagInputs(0.0, None, 1.0, 48, 1500, 1000))
    assert not any(f.kind == "aum_outlier" for f in flags)


def test_no_flags_clean_fund():
    flags = red_flags(RedFlagInputs(0.1, None, 1.0, 48, 1000, 1000))
    assert flags == []


def test_aum_missing_inputs_no_flag():
    assert red_flags(RedFlagInputs(0.0, None, 1.0, 48, None, 1000)) == []
    assert red_flags(RedFlagInputs(0.0, None, 1.0, 48, 1000, None)) == []
    assert red_flags(RedFlagInputs(0.0, None, 1.0, 48, 1000, 0.0)) == []


def test_smoothing_low_autocorr_no_flag():
    assert red_flags(RedFlagInputs(0.2, None, 1.0, 48, 1000, 1000)) == []
    assert red_flags(RedFlagInputs(None, None, 1.0, 48, 1000, 1000)) == []


def test_apply_red_flags_floors_at_zero():
    flags = red_flags(RedFlagInputs(0.5, 0.9, 1.5, 20, 5000, 1000))  # all three flags = -20
    assert apply_red_flags(5.0, flags) == 0.0
    assert apply_red_flags(80.0, flags) == pytest.approx(60.0)
