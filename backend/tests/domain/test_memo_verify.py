"""Tests for app.domain.memo_verify — the fail-closed memo claim verifier (PCN pattern).

Hand-built cases exercising every binding rule and combination: percent/decimal duality,
$-form & thousands, bps, multipliers, year/month exclusion, half-unit-of-precision tolerance,
the ``approximately`` ×2 widening, mismatch-vs-unverified discrimination (the 10×-scale rule),
the sourced/opinion no-number cases, and the performance-section opinion ban.
"""
from __future__ import annotations

from app.domain.memo_verify import (
    ResolvedRef,
    Verdict,
    verify_claim,
)


def _fact(value: float) -> ResolvedRef:
    return ResolvedRef(ref_type="fact", numeric_value=value, text_value=None)


def _field_text(text: str) -> ResolvedRef:
    return ResolvedRef(ref_type="field", numeric_value=None, text_value=text)


def _field_num(value: float) -> ResolvedRef:
    return ResolvedRef(ref_type="field", numeric_value=value, text_value=None)


def _bench() -> ResolvedRef:
    return ResolvedRef(ref_type="benchmark", numeric_value=None, text_value="SP500TR")


def _verify(text: str, refs: list[ResolvedRef], *, section_kind: str = "exec_summary") -> Verdict:
    return verify_claim(text, refs, section_kind=section_kind)


# ── verified: percent/decimal duality ─────────────────────────────────────────
def test_percent_token_binds_decimal_fact() -> None:
    # "12.3%" → 0.123 decimal; fact stored as decimal 0.123
    v = _verify("Annualized return of 12.3%.", [_fact(0.123)])
    assert v.status == "verified"
    assert v.detail["numbers"][0]["within_tol"] is True
    assert v.detail["numbers"][0]["matched_ref_idx"] == 0


def test_percent_token_binds_raw_percent_fact() -> None:
    # the "raw" interpretation: a fact value stored as 12.3 (e.g. a percent-scaled value)
    v = _verify("Annualized return of 12.3%.", [_fact(12.3)])
    assert v.status == "verified"


def test_plain_decimal_sharpe_binds() -> None:
    # "Sharpe of 1.2" — a bare decimal binds a fact of 1.2 (no percent reading needed)
    v = _verify("Sharpe ratio of 1.2.", [_fact(1.2)])
    assert v.status == "verified"


def test_decimal_value_binds_via_percent_reading() -> None:
    # "a return of 1.2%" → 0.012; the same 1.2 token can read as 0.012 (percent) too — duality
    v = _verify("Monthly return of 1.2%.", [_fact(0.012)])
    assert v.status == "verified"


def test_all_tokens_must_bind_for_verified() -> None:
    # two tokens, both have matching facts → verified
    v = _verify("CAGR 12.3% with vol 8.0%.", [_fact(0.123), _fact(0.08)])
    assert v.status == "verified"
    assert all(n["within_tol"] for n in v.detail["numbers"])


# ── dollar forms & thousands ──────────────────────────────────────────────────
def test_dollar_thousands_binds() -> None:
    # "$1,234" → 1234 (strip $ and thousands separators)
    v = _verify("$1,234 invested at inception.", [_fact(1234.0)])
    assert v.status == "verified"


def test_dollar_mm_suffix_binds() -> None:
    # "$28,000mm" → 28000 (strip $, commas, and the mm/unit suffix)
    v = _verify("AUM of $28,000mm.", [_fact(28000.0)])
    assert v.status == "verified"


def test_dollar_growth_of_1000_line() -> None:
    v = _verify("$1,000 invested would be worth $1,853.", [_fact(1000.0), _fact(1853.0)])
    assert v.status == "verified"


def test_dollar_bn_suffix_is_stripped_not_multiplied() -> None:
    # "$1.2bn" reads the FIGURE 1.2 labelled in billions — the suffix is stripped, never multiplied
    # (the token is the printed figure). So it binds a 1.2 fact, not a 1.2e9 fact.
    v = _verify("AUM of $1.2bn.", [_fact(1.2)])
    assert v.status == "verified"
    assert v.detail["numbers"][0]["token"] == "$1.2bn"


def test_multi_number_was_clause_all_bind() -> None:
    # "up 12.3% (was 10%)" — two distinct numeric tokens, both must bind for `verified`.
    v = _verify("up 12.3% (was 10%)", [_fact(0.123), _fact(0.10)])
    assert v.status == "verified"
    assert len(v.detail["numbers"]) == 2


def test_multi_number_was_clause_one_unbound_is_not_verified() -> None:
    # only the 12.3% has a ref; the "10%" is plausible-scale (within 10× of 0.123) → mismatch.
    v = _verify("up 12.3% (was 10%)", [_fact(0.123)])
    assert v.status == "mismatch"


def test_ranked_hash_two_of_twenty_five_binds_both() -> None:
    # "ranked #2 of 25" — 2 and 25 are below the year range, so both are real integer claims.
    v = _verify("ranked #2 of 25 by Sharpe", [_fact(2.0), _fact(25.0)])
    assert v.status == "verified"


def test_claim_that_is_just_a_year_is_opinion() -> None:
    # "2024 was difficult." — the only number is a year (excluded) → no tokens → opinion.
    v = _verify("2024 was difficult.", [])
    assert v.status == "opinion"
    assert v.detail["numbers"] == []


def test_tolerance_boundary_is_inclusive() -> None:
    # raw reading of "12.3%" is 12.3 with tol 0.05; a fact at exactly 12.35 sits on the boundary
    # (diff == tol) and binds (the policy is <=, inclusive).
    v = _verify("Return of 12.3%.", [_fact(12.35)])
    assert v.status == "verified"


def test_tolerance_just_past_boundary_is_mismatch() -> None:
    # 12.351 is 0.051 away from 12.3 (> the 0.05 tol) → mismatch (still within 10× scale).
    v = _verify("Return of 12.3%.", [_fact(12.351)])
    assert v.status == "mismatch"


# ── bps & multipliers ─────────────────────────────────────────────────────────
def test_bps_token_binds() -> None:
    # "120bps" → 0.012
    v = _verify("Alpha of 120bps.", [_fact(0.012)])
    assert v.status == "verified"


def test_multiplier_token_binds() -> None:
    # "2.1×" → 2.1
    v = _verify("Leverage of 2.1×.", [_fact(2.1)])
    assert v.status == "verified"


def test_multiplier_x_letter_binds() -> None:
    # an ASCII "2.1x" should read the same as "2.1×"
    v = _verify("Gross exposure 2.1x.", [_fact(2.1)])
    assert v.status == "verified"


# ── tolerance: half-unit of stated precision ──────────────────────────────────
def test_percent_within_half_unit_tolerance() -> None:
    # "12.3%" → 0.123, tol ±0.0005 decimal; fact 0.1234 is within (diff 0.0004)
    v = _verify("Return of 12.3%.", [_fact(0.1234)])
    assert v.status == "verified"


def test_percent_just_outside_half_unit_is_mismatch() -> None:
    # fact 0.1240 vs 0.123 token: diff 0.0010 > 0.0005 tol, but within 10× scale → mismatch
    v = _verify("Return of 12.3%.", [_fact(0.1240)])
    assert v.status == "mismatch"


def test_integer_half_unit_tolerance() -> None:
    # "45 days" integer → tol ±0.5; fact 45.4 binds
    v = _verify("Notice period of 45 days.", [_fact(45.4)])
    assert v.status == "verified"


def test_two_decimal_token_tolerance() -> None:
    # "0.91" → tol ±0.005; fact 0.913 binds (diff 0.003)
    v = _verify("Correlation of 0.91.", [_fact(0.913)])
    assert v.status == "verified"


def test_two_decimal_token_outside_tolerance_mismatch() -> None:
    # "0.91" tol ±0.005; fact 0.92 (diff 0.01) → mismatch (within 10× scale)
    v = _verify("Correlation of 0.91.", [_fact(0.92)])
    assert v.status == "mismatch"


# ── qualifier doubling ────────────────────────────────────────────────────────
def test_approximately_doubles_tolerance() -> None:
    # without "approximately" this would be a mismatch; the qualifier doubles tol to ±0.001
    v = _verify("Return of approximately 12.3%.", [_fact(0.1239)])
    assert v.status == "verified"


def test_about_qualifier_doubles_tolerance() -> None:
    v = _verify("vol of about 8.0%.", [_fact(0.0809)])
    assert v.status == "verified"


def test_tilde_qualifier_doubles_tolerance() -> None:
    # "~" qualifier within 25 chars before the token
    v = _verify("Sharpe of ~1.2.", [_fact(1.209)])
    assert v.status == "verified"


def test_qualifier_too_far_does_not_widen() -> None:
    # "approximately" more than 25 chars before the token → no widening → mismatch
    far = "approximately, after a long preamble of many words here, the return was 12.3%."
    v = _verify(far, [_fact(0.1240)])
    assert v.status == "mismatch"


def test_roundabout_qualifiers_each_widen() -> None:
    for q in ("roughly", "around", "circa"):
        v = _verify(f"alpha of {q} 12.3%.", [_fact(0.1239)])
        assert v.status == "verified", q


# ── year / month exclusion ────────────────────────────────────────────────────
def test_year_like_integer_excluded() -> None:
    # "2019" is a year (1900-2100) → not a numeric claim → no tokens → with a field ref: sourced
    v = _verify("Launched in 2019.", [_field_text("launched 2019")])
    assert v.status == "sourced"


def test_year_excluded_but_real_number_still_bound() -> None:
    # "since 2019" year is excluded; "12.3%" is the real claim and binds
    v = _verify("Since 2019, returned 12.3%.", [_fact(0.123)])
    assert v.status == "verified"
    # only ONE token was considered (the percent), not the year
    assert len(v.detail["numbers"]) == 1


def test_yyyy_mm_month_token_excluded() -> None:
    # "2020-03" is a month token → excluded; opinion (no other numbers, no refs)
    v = _verify("Drawdown began in 2020-03.", [])
    assert v.status == "opinion"


def test_year_boundaries_excluded() -> None:
    # 1900 and 2100 are the inclusive year-range bounds → excluded
    v = _verify("Between 1900 and 2100 nothing happened.", [])
    assert v.status == "opinion"


def test_integer_below_year_range_is_a_claim() -> None:
    # 1899 is below the excluded range → a real integer claim
    v = _verify("A count of 1899 trades.", [_fact(1899.0)])
    assert v.status == "verified"


# ── mismatch vs unverified discrimination (the 10× scale rule) ─────────────────
def test_no_nearby_ref_is_unverified() -> None:
    # token 12.3% → 0.123; the only fact is 0.0001 (>10× away on every reading) → unverified
    v = _verify("Return of 12.3%.", [_fact(0.0001)])
    assert v.status == "unverified"


def test_naked_number_no_refs_unverified() -> None:
    v = _verify("Return of 12.3%.", [])
    assert v.status == "unverified"


def test_within_ten_x_but_outside_tol_is_mismatch() -> None:
    # 0.50 vs token 0.123 (×4 away) → within 10× scale → mismatch, not unverified
    v = _verify("Return of 12.3%.", [_fact(0.50)])
    assert v.status == "mismatch"


def test_one_unbound_token_dominates_verified() -> None:
    # token A (12.3%→0.123) binds; token B (8.0%→0.08) has NO plausible-scale ref (both refs are
    # 0.123 and 0.00001 — 0.00001 is >10× from 0.08, and 0.123 IS within 10× so would be a
    # mismatch; to make B genuinely unverified the only refs must be 0.123 and something >10× from
    # both readings of B). Use refs where B (0.08 / 8.0) has nothing within 10×.
    v = _verify("CAGR 12.3% and vol 0.0008%.", [_fact(0.123)])
    # token B = 0.0008% → 0.000008 decimal / 0.0008 raw; 0.123 is >10× from both → unverified
    assert v.status == "unverified"


def test_mismatch_outranks_unverified_when_both_present() -> None:
    # one token mismatches (0.124 vs token 0.123) and another is unverified (no ref) — the rule
    # orders: any bind-failure makes it non-verified; mismatch is reported when a plausible-scale
    # ref exists. Here token A is mismatch (plausible), token B unverified. Status is unverified
    # only if NO mismatch; with a mismatch present we surface mismatch (more actionable).
    v = _verify("A 12.3% and B 5.0%.", [_fact(0.1240)])
    # token A (0.123) → 0.124 is plausible-scale-but-out-of-tol = mismatch.
    # token B (0.05) → nearest ref 0.124 is within 10× (×2.5) → also mismatch.
    assert v.status == "mismatch"


# ── sourced / opinion ─────────────────────────────────────────────────────────
def test_no_numbers_with_field_ref_is_sourced() -> None:
    v = _verify("The PM previously ran a macro desk.", [_field_text("PM ex-macro desk")])
    assert v.status == "sourced"


def test_no_numbers_with_numeric_field_ref_is_sourced() -> None:
    # a field ref carrying a numeric value but the claim has no numeric tokens → still sourced
    v = _verify("Fees are competitive for the strategy.", [_field_num(0.0175)])
    assert v.status == "sourced"


def test_no_numbers_no_refs_is_opinion() -> None:
    v = _verify("This is a high-conviction manager.", [])
    assert v.status == "opinion"


def test_benchmark_only_ref_no_numbers_is_sourced_when_field_present() -> None:
    # a benchmark ref alone is not a field ref; with no numbers and only a benchmark → opinion
    v = _verify("Compared against the equity benchmark.", [_bench()])
    assert v.status == "opinion"


# ── performance-section opinion ban ───────────────────────────────────────────
def test_performance_section_opinion_downgraded_to_unverified() -> None:
    v = _verify("The fund performed strongly.", [], section_kind="performance")
    assert v.status == "unverified"


def test_performance_section_sourced_still_allowed() -> None:
    # a sourced claim (field ref, no numbers) is fine even in performance
    v = _verify("Performance reflects the stated share class.", [_field_text("Class E")],
                section_kind="performance")
    assert v.status == "sourced"


def test_performance_section_verified_unaffected() -> None:
    v = _verify("Returned 12.3%.", [_fact(0.123)], section_kind="performance")
    assert v.status == "verified"


def test_non_performance_opinion_stays_opinion() -> None:
    v = _verify("A high-conviction pick.", [], section_kind="recommendation")
    assert v.status == "opinion"


# ── detail payload shape ──────────────────────────────────────────────────────
def test_detail_records_token_and_match_index() -> None:
    v = _verify("CAGR 12.3%, vol 8.0%.", [_fact(0.08), _fact(0.123)])
    assert v.status == "verified"
    tokens = {n["token"]: n for n in v.detail["numbers"]}
    assert "12.3%" in tokens and "8.0%" in tokens
    assert tokens["12.3%"]["matched_ref_idx"] == 1  # bound to the 0.123 fact (idx 1)
    assert tokens["8.0%"]["matched_ref_idx"] == 0
    assert "reason" in v.detail


def test_detail_reason_present_on_mismatch() -> None:
    v = _verify("Return of 12.3%.", [_fact(0.124)])
    assert v.status == "mismatch"
    assert v.detail["reason"]
    assert v.detail["numbers"][0]["within_tol"] is False


def test_detail_reason_present_on_unverified() -> None:
    v = _verify("Return of 12.3%.", [])
    assert v.status == "unverified"
    assert v.detail["numbers"][0]["matched_ref_idx"] is None


def test_opinion_detail_has_no_numbers() -> None:
    v = _verify("A strong manager.", [])
    assert v.status == "opinion"
    assert v.detail["numbers"] == []


# ── negatives & parens (drawdown) ─────────────────────────────────────────────
def test_negative_drawdown_binds() -> None:
    # "-18.5%" → -0.185; a maxDD fact stored as -0.185
    v = _verify("Max drawdown of -18.5%.", [_fact(-0.185)])
    assert v.status == "verified"


def test_parenthesised_negative_binds() -> None:
    # "(18.5)%" → -0.185 (accounting-style negative)
    v = _verify("Drawdown of (18.5)% peak-to-trough.", [_fact(-0.185)])
    assert v.status == "verified"


def test_bare_parenthesised_negative_without_percent_binds() -> None:
    # Regression (R2-F4): a CORRECT negative written as "(18.5)" with NO trailing "%" must read as
    # the accounting-negative -18.5 / -0.185 (mirroring (18.5)%), not the positive 18.5/0.185 —
    # otherwise a correct negative fact is false-flagged as a mismatch.
    v = _verify("Drawdown of (18.5) peak-to-trough.", [_fact(-0.185)], section_kind="performance")
    assert v.status == "verified"
    # the raw reading also binds (a maxDD fact stored as -18.5 rather than the decimal fraction)
    assert _verify("Drawdown of (18.5).", [_fact(-18.5)]).status == "verified"


def test_bare_parenthesised_number_keeps_sign_so_wrong_sign_still_flags() -> None:
    # Guard for R2-F4: the parens genuinely make it negative — the same magnitude with the WRONG
    # (positive) sign is a mismatch, and a wrong magnitude still fails. The fix must not blanket-
    # pass parenthesised numbers.
    assert _verify("Drawdown of (18.5).", [_fact(0.185)]).status == "mismatch"
    assert _verify("Drawdown of (18.5).", [_fact(-0.999)]).status == "mismatch"


# ── multiple refs, best match wins ────────────────────────────────────────────
def test_binds_to_any_matching_ref() -> None:
    # three facts; the token binds the one that matches, regardless of order
    v = _verify("Sharpe of 1.2.", [_fact(0.5), _fact(9.9), _fact(1.2)])
    assert v.status == "verified"
    assert v.detail["numbers"][0]["matched_ref_idx"] == 2


def test_field_numeric_ref_can_bind_a_token() -> None:
    # a numeric field ref (e.g. a fee 0.0175) can bind a "1.75%" token → verified
    v = _verify("Management fee of 1.75%.", [_field_num(0.0175)])
    assert v.status == "verified"


# ── zero-valued refs / tokens (the scale-rule zero branch) ─────────────────────
def test_zero_fact_binds_zero_token() -> None:
    # "0.0%" → 0.0; a fact stored as exactly 0.0 binds it
    v = _verify("Beta of 0.0.", [_fact(0.0)])
    assert v.status == "verified"


def test_nonzero_token_against_only_zero_ref_is_unverified() -> None:
    # token 12.3% vs the only ref 0.0 — _within_scale(0.123, 0.0) is False (a/0 isn't plausible)
    # so there is no plausible-scale ref → unverified, not mismatch.
    v = _verify("Return of 12.3%.", [_fact(0.0)])
    assert v.status == "unverified"


# ── unicode minus (U+2212) keeps a negative's sign (regression) ────────────────
def test_unicode_minus_percent_binds_negative_fact() -> None:
    # "−5.6%" (U+2212, not an ASCII hyphen) must read as -0.056, not +0.056.
    v = _verify("Returned −5.6% in March.", [_fact(-0.056)])
    assert v.status == "verified"
    assert v.detail["numbers"][0]["token"] == "-5.6%"  # normalised to ASCII in the audit detail


def test_unicode_minus_bare_number_binds_negative_fact() -> None:
    # "−0.3" beta (U+2212) → -0.3, binds a -0.3 fact.
    v = _verify("Beta of −0.3 to the index.", [_fact(-0.3)])
    assert v.status == "verified"


def test_unicode_minus_without_sign_handling_would_mismatch_positive() -> None:
    # Guard: the same magnitude with the WRONG sign (a +0.056 fact) is a mismatch — proving the
    # sign is actually honoured rather than discarded.
    v = _verify("Returned −5.6%.", [_fact(0.056)])
    assert v.status == "mismatch"


def test_em_dash_prose_does_not_invent_a_negative() -> None:
    # Em dashes used as punctuation around a clause must NOT flip the following number negative.
    v = _verify("The fund — a strong performer — returned 12.3%.", [_fact(0.123)])
    assert v.status == "verified"
    assert v.detail["numbers"][0]["token"] == "12.3%"


def test_em_dash_numeric_range_splits_into_two_positive_tokens() -> None:
    # "12—15%" (em dash range) is two positive tokens, not a negative; both bind their facts.
    v = _verify("between 12—15% on the year", [_fact(0.12), _fact(0.15)])
    assert v.status == "verified"


# ── accepted limitation: a bare scale suffix is NOT a $-amount ─────────────────
def test_bare_3m_tenor_extracts_naked_integer_unverified() -> None:
    # "3M T-bill": the "M" suffix is only honoured inside a $-amount, so a bare "3M" extracts the
    # integer 3. With no plausible-scale ref this fails closed → unverified (documented limitation).
    v = _verify("Benchmarked to the 3M T-bill.", [])
    assert v.status == "unverified"
    assert v.detail["numbers"][0]["token"] == "3"


def test_bare_3m_tenor_is_sourced_when_no_digit_leaks() -> None:
    # The honest way to narrate a tenor without tripping the verifier is to avoid the digit;
    # a field-sourced qualitative phrase is `sourced`. (Documents the intended authoring pattern.)
    v = _verify("Benchmarked to the three-month Treasury bill.", [_field_text("DGS3MO")])
    assert v.status == "sourced"
