"""Tests for the prose-aware numeric verification added to close review finding H1:
a numeric fact whose value contradicts its (sentence) source quote must NOT verify.
"""
from __future__ import annotations

from app.domain.verification import numbers_in_text, value_matches_quote


def test_numbers_in_text_extracts_all_tokens() -> None:
    nums = numbers_in_text("Management fee of 1.75% per annum, performance fee 20%")
    assert 0.0175 in nums
    assert 0.20 in nums


def test_numbers_in_text_skips_unparseable_token() -> None:
    # '(.5)' yields the regex token '5)' which parse_percent_token rejects -> skipped.
    assert numbers_in_text("(.5)") == []


def test_numbers_in_text_empty() -> None:
    assert numbers_in_text("no numbers here") == []


def test_prose_fee_value_matches() -> None:
    assert value_matches_quote(0.0175, "Management fee of 1.75% per annum") is True


def test_prose_fee_value_contradicts_is_false() -> None:
    # The H1 hole: was None (abstain -> verified); now a real contradiction -> False.
    assert value_matches_quote(0.025, "Management fee of 1.75% per annum") is False


def test_prose_count_field_matches_raw_number() -> None:
    # Count fields ("45 days") aren't percents; the raw-number interpretation matches.
    assert value_matches_quote(45, "45 days' written notice") is True


def test_prose_no_number_is_undecidable() -> None:
    assert value_matches_quote(0.02, "monthly with prior written notice") is None


def test_single_token_quote_still_works() -> None:
    # The monthly-return cell path is unchanged: whole-quote token parse wins.
    assert value_matches_quote(-0.0124, "(1.24)%") is True
    assert value_matches_quote(0.0124, "(1.24)%") is False
