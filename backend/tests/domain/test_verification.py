"""Tests for app.domain.verification — quote grounding + YTD arithmetic checks.

Includes a hypothesis property test for ``parse_percent_token`` round-tripping and
explicit exactly-at-tolerance boundary tests for ``ytd_check`` (both sides).
"""

from __future__ import annotations

import math
from typing import cast

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.domain.verification import (
    ArithmeticCheck,
    compound,
    normalize_for_match,
    parse_percent_token,
    quote_in_text,
    sane_monthly_return,
    value_matches_quote,
    ytd_check,
)

# ── normalize_for_match ───────────────────────────────────────────────────────


def test_normalize_collapses_whitespace_runs() -> None:
    assert normalize_for_match("a\t b\n\n c") == "a b c"


def test_normalize_folds_accents() -> None:
    assert normalize_for_match("Société") == "societe"


def test_normalize_maps_ligatures() -> None:
    # NFD alone does NOT decompose these; the explicit map must.
    assert normalize_for_match("ﬁnance ﬂow oﬀice ﬃx aﬄuent") == "finance flow office ffix affluent"


def test_normalize_lower_and_strip() -> None:
    assert normalize_for_match("  HELLO  ") == "hello"


# ── quote_in_text ─────────────────────────────────────────────────────────────


def test_quote_present_after_normalisation() -> None:
    text = "The ﬁrst Société   Générale\nreturn was 1.24%."
    assert quote_in_text("first societe generale return", text) is True


def test_quote_case_and_accent_insensitive() -> None:
    assert quote_in_text("SOCIÉTÉ générale", "the société Generale group") is True


def test_quote_absent() -> None:
    assert quote_in_text("not present", "some other text") is False


def test_quote_empty_is_false() -> None:
    assert quote_in_text("", "anything") is False


def test_quote_whitespace_only_is_false() -> None:
    # non-empty (passes the truthiness guard) but normalises to "" -> False
    assert quote_in_text("   \n\t ", "anything") is False


# ── parse_percent_token ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("1.24%", 0.0124),
        ("-1.24%", -0.0124),
        ("(1.24)%", -0.0124),
        ("(1.24)", -0.0124),
        ("1.24", 0.0124),
        ("1.24*", 0.0124),
        ("1.24%*", 0.0124),
        ("1.24%†", 0.0124),
        ("1.24%‡", 0.0124),
        ("1.24**", 0.0124),
        ("+1.24%", 0.0124),
        ("1,234.5%", 12.345),
        ("0%", 0.0),
        ("  2.5 % ".replace(" %", "%"), 0.025),
        ("(1.24) %", -0.0124),
    ],
)
def test_parse_percent_values(token: str, expected: float) -> None:
    got = parse_percent_token(token)
    assert got is not None
    assert math.isclose(got, expected, abs_tol=1e-12)


@pytest.mark.parametrize(
    "token",
    ["", "   ", "—", "–", "-", "n/a", "N/A", "na", "n.a.", "nil", "none", "NONE"],
)
def test_parse_percent_nullish_returns_none(token: str) -> None:
    assert parse_percent_token(token) is None


@pytest.mark.parametrize("token", ["abc", "()", "(%)", "--", "+", "( )", "1.2.3"])
def test_parse_percent_unparseable_returns_none(token: str) -> None:
    assert parse_percent_token(token) is None


def test_parse_percent_footnote_only_after_strip_is_none() -> None:
    # token is only footnote marks -> after rstrip becomes "" -> None
    assert parse_percent_token("**") is None


def test_parse_percent_none_input() -> None:
    # source_quote is `str | None` upstream; a JSON null must yield None, not crash.
    assert parse_percent_token(cast(str, None)) is None


def test_parse_percent_footnote_then_nullish() -> None:
    # "n/a*" -> strip footnote -> "n/a" -> None (second nullish check)
    assert parse_percent_token("n/a*") is None


# ── value_matches_quote ───────────────────────────────────────────────────────


def test_value_matches_within_tolerance() -> None:
    assert value_matches_quote(0.0124, "1.24%") is True


def test_value_mismatch_outside_tolerance() -> None:
    assert value_matches_quote(0.02, "1.24%") is False


def test_value_matches_quote_no_number_is_none() -> None:
    assert value_matches_quote(0.01, "n/a") is None


def test_value_matches_custom_tolerance() -> None:
    # 0.0125 vs 0.0124 = 1e-4 apart; default tol 5e-5 fails, wide tol passes.
    assert value_matches_quote(0.0125, "1.24%") is False
    assert value_matches_quote(0.0125, "1.24%", tol=2e-4) is True


# ── compound ──────────────────────────────────────────────────────────────────


def test_compound_empty_is_zero() -> None:
    assert compound([]) == 0.0


def test_compound_single() -> None:
    assert math.isclose(compound([0.05]), 0.05)


def test_compound_chain() -> None:
    assert math.isclose(compound([0.1, 0.1]), 0.21, abs_tol=1e-12)


def test_compound_with_negative() -> None:
    assert math.isclose(compound([0.1, -0.1]), -0.01, abs_tol=1e-12)


# ── ytd_check ─────────────────────────────────────────────────────────────────


def test_ytd_abstains_when_stated_none() -> None:
    chk = ytd_check({1: 0.01, 2: 0.02}, None)
    assert chk.equal is None
    assert chk.calculation is None
    assert chk.stated is None


def test_ytd_abstains_when_no_months() -> None:
    chk = ytd_check({}, 0.05)
    assert chk.equal is None
    assert chk.calculation is None
    # tolerance for n=0 months still computed.
    assert math.isclose(chk.tolerance, (0 * 0.5 + 0.5) * 10**-2 / 100)


def test_ytd_abstains_when_month_value_none() -> None:
    chk = ytd_check({1: 0.01, 2: None}, 0.02)
    assert chk.equal is None
    assert chk.calculation is None


def test_ytd_pass_exact() -> None:
    months = {1: 0.01, 2: 0.02, 3: -0.005}
    calc = compound([0.01, 0.02, -0.005])
    chk = ytd_check(months, calc)
    assert chk.equal is True
    assert chk.calculation is not None
    assert math.isclose(chk.calculation, calc)


def test_ytd_compounds_in_calendar_order() -> None:
    # keys provided out of order; must compound 1,2,3 (commutative for product, but
    # this pins the ordering contract).
    months = {3: -0.005, 1: 0.01, 2: 0.02}
    chk = ytd_check(months, 0.0)
    assert chk.calculation is not None
    assert math.isclose(chk.calculation, compound([0.01, 0.02, -0.005]))


def test_ytd_boundary_exactly_at_plus_tolerance() -> None:
    months = {1: 0.01, 2: 0.02, 3: -0.005}
    calc = compound(list(months.values()))
    base = ytd_check(months, calc)
    tol = base.tolerance
    chk = ytd_check(months, calc + tol)
    assert chk.equal is True  # inclusive boundary


def test_ytd_boundary_exactly_at_minus_tolerance() -> None:
    months = {1: 0.01, 2: 0.02, 3: -0.005}
    calc = compound(list(months.values()))
    tol = ytd_check(months, calc).tolerance
    chk = ytd_check(months, calc - tol)
    assert chk.equal is True  # inclusive boundary


def test_ytd_just_beyond_tolerance_fails() -> None:
    months = {1: 0.01, 2: 0.02, 3: -0.005}
    calc = compound(list(months.values()))
    tol = ytd_check(months, calc).tolerance
    chk = ytd_check(months, calc + tol * 2)
    assert chk.equal is False


def test_ytd_tolerance_scales_with_months_and_decimals() -> None:
    one = ytd_check({1: 0.01}, 0.01).tolerance
    three = ytd_check({1: 0.01, 2: 0.02, 3: 0.03}, 0.06).tolerance
    assert three > one
    assert math.isclose(one, (1 * 0.5 + 0.5) * 10**-2 / 100)
    # different decimals widens tolerance
    coarse = ytd_check({1: 0.01}, 0.01, decimals=1).tolerance
    assert coarse > one


def test_arithmetic_check_is_frozen_dataclass() -> None:
    chk = ArithmeticCheck(calculation=0.1, stated=0.1, equal=True, tolerance=1e-4)
    with pytest.raises((AttributeError, TypeError)):
        chk.equal = False  # type: ignore[misc]


# ── sane_monthly_return ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("v", "ok"),
    [(0.0, True), (0.49, True), (-0.49, True), (0.5, False), (-0.5, False), (1.2, False)],
)
def test_sane_monthly_return(v: float, ok: bool) -> None:
    assert sane_monthly_return(v) is ok


# ── hypothesis: parse_percent_token round-trips a formatted percent ───────────


@given(
    st.integers(min_value=-99999, max_value=99999),
    st.booleans(),
    st.sampled_from(["", "%", "*", "%*", "%†"]),
)
def test_parse_percent_roundtrip(scaled: int, parenthesise_negative: bool, suffix: str) -> None:
    # Build a percent value with 2 decimals from an integer of hundredths.
    pct = scaled / 100.0  # e.g. 124 -> 1.24 (percent)
    if parenthesise_negative and pct != 0:
        token = f"({abs(pct):.2f}){suffix}"
        expected = -abs(pct) / 100.0
    else:
        token = f"{pct:.2f}{suffix}"
        expected = pct / 100.0
    got = parse_percent_token(token)
    assert got is not None
    assert math.isclose(got, expected, abs_tol=1e-9)


@given(st.lists(st.floats(min_value=-0.3, max_value=0.3, allow_nan=False, allow_infinity=False), max_size=12))
def test_compound_matches_manual_product(returns: list[float]) -> None:
    expected = math.prod(1.0 + r for r in returns) - 1.0
    assert math.isclose(compound(returns), expected, rel_tol=1e-12, abs_tol=1e-12)
