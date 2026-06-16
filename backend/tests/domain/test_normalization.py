"""Tests for app.domain.normalization — token extraction + fingerprint key.

Includes hypothesis property tests for ``fingerprint`` (idempotence, order/dup
insensitivity, ASCII-only output) per the task's property-test requirement.
"""

from __future__ import annotations

import unicodedata

from hypothesis import given
from hypothesis import strategies as st

from app.domain.normalization import (
    LEGAL_SUFFIXES,
    NormalizedName,
    extract_currency,
    extract_share_class,
    fingerprint,
    normalize_name,
    strip_legal_suffixes,
)

# ── extract_currency ──────────────────────────────────────────────────────────


def test_currency_bare_token() -> None:
    assert extract_currency("Atlas Global USD") == ("Atlas Global", "USD")


def test_currency_parenthesised() -> None:
    assert extract_currency("Atlas (EUR)") == ("Atlas", "EUR")


def test_currency_lowercase_normalised_to_upper() -> None:
    rest, cur = extract_currency("atlas gbp fund")
    assert cur == "GBP"


def test_currency_embedded_collapses_whitespace() -> None:
    # currency removed from the middle leaves a double space -> collapsed
    assert extract_currency("Atlas CHF Partners") == ("Atlas Partners", "CHF")


def test_currency_absent_returns_none() -> None:
    assert extract_currency("Atlas Global") == ("Atlas Global", None)


def test_currency_jpy() -> None:
    assert extract_currency("Nikkei JPY")[1] == "JPY"


# ── extract_share_class ───────────────────────────────────────────────────────


def test_class_word_class_a() -> None:
    assert extract_share_class("X — Class A") == ("X", "A")


def test_class_cl_a() -> None:
    assert extract_share_class("Atlas Cl A") == ("Atlas", "A")


def test_class_cl_dot_a() -> None:
    assert extract_share_class("Atlas Cl. A") == ("Atlas", "A")


def test_class_parenthesised() -> None:
    assert extract_share_class("Atlas (A)") == ("Atlas", "A")


def test_class_series() -> None:
    assert extract_share_class("Atlas Series A") == ("Atlas", "A")


def test_class_trailing_dash() -> None:
    assert extract_share_class("Atlas — A") == ("Atlas", "A")


def test_class_numeric_token() -> None:
    assert extract_share_class("Atlas Class 2") == ("Atlas", "2")


def test_class_absent_returns_none() -> None:
    assert extract_share_class("Atlas Global") == ("Atlas Global", None)


def test_class_word_wins_over_dash_order() -> None:
    # "Class A" pattern is tried before the trailing-dash pattern.
    rest, cls = extract_share_class("Atlas - Class B")
    assert (rest, cls) == ("Atlas", "B")


# ── strip_legal_suffixes ──────────────────────────────────────────────────────


def test_strip_fund_ltd() -> None:
    assert strip_legal_suffixes("Atlas Global Opportunities Fund Ltd") == "Atlas Global Opportunities"


def test_strip_dotted_lp() -> None:
    assert strip_legal_suffixes("Brookfield L.P.") == "Brookfield"


def test_strip_llc() -> None:
    assert strip_legal_suffixes("Acme LLC") == "Acme"


def test_strip_multiword_segregated_portfolio() -> None:
    assert strip_legal_suffixes("Foo Segregated Portfolio") == "Foo"


def test_strip_master() -> None:
    assert strip_legal_suffixes("Bar Master") == "Bar"


def test_strip_does_not_clip_inside_word() -> None:
    # "Income" must NOT lose "co"; "Scorp" must not lose "corp".
    assert strip_legal_suffixes("Income Scorp") == "Income Scorp"


def test_strip_trailing_dash_after_suffix() -> None:
    assert strip_legal_suffixes("Atlas Fund —") == "Atlas"


def test_strip_no_suffix_unchanged() -> None:
    assert strip_legal_suffixes("Atlas Global") == "Atlas Global"


def test_legal_suffixes_frozenset_contents() -> None:
    assert "ltd" in LEGAL_SUFFIXES
    assert "segregated portfolio" in LEGAL_SUFFIXES
    assert isinstance(LEGAL_SUFFIXES, frozenset)


# ── fingerprint ───────────────────────────────────────────────────────────────


def test_fingerprint_basic() -> None:
    assert fingerprint("Atlas Global Opportunities") == "atlas global opportunities"


def test_fingerprint_order_insensitive() -> None:
    assert fingerprint("opportunities global ATLAS") == fingerprint("Atlas Global Opportunities")


def test_fingerprint_dedupes_tokens() -> None:
    assert fingerprint("alpha alpha beta") == "alpha beta"


def test_fingerprint_strips_punctuation() -> None:
    assert fingerprint("Atlas, Global. Opps!") == "atlas global opps"


def test_fingerprint_ascii_folds_accents() -> None:
    assert fingerprint("Société Générale") == "generale societe"


def test_fingerprint_empty() -> None:
    assert fingerprint("   ") == ""
    assert fingerprint("!!!") == ""


# ── normalize_name pipeline ───────────────────────────────────────────────────


def test_normalize_full_flow_atlas_cl_a_usd() -> None:
    n = normalize_name("ATLAS GLOBAL OPPS — CL A USD")
    assert isinstance(n, NormalizedName)
    assert n.raw == "ATLAS GLOBAL OPPS — CL A USD"
    assert n.currency == "USD"
    assert n.share_class == "A"
    assert n.base == "ATLAS GLOBAL OPPS"
    assert n.fingerprint == "atlas global opps"


def test_normalize_strips_suffix_and_keeps_class() -> None:
    n = normalize_name("Atlas Global Opportunities Fund Ltd — Class A")
    assert n.share_class == "A"
    assert n.currency is None
    assert n.fingerprint == "atlas global opportunities"


def test_normalize_two_variants_share_fingerprint() -> None:
    a = normalize_name("Atlas Global Opportunities Fund Ltd — Class A")
    b = normalize_name("ATLAS GLOBAL OPPORTUNITIES — CL A USD")
    assert a.fingerprint == b.fingerprint
    # ...but currency differs (b carries USD), and that lives in its own field.
    assert (a.currency, b.currency) == (None, "USD")


def test_normalize_plain_name_no_tokens() -> None:
    n = normalize_name("Brookfield Credit")
    assert (n.share_class, n.currency) == (None, None)
    assert n.fingerprint == "brookfield credit"


# ── hypothesis properties for fingerprint ─────────────────────────────────────

_TEXT = st.text(
    alphabet=st.characters(min_codepoint=32, max_codepoint=0x2FFF),
    max_size=40,
)


@given(_TEXT)
def test_fingerprint_is_idempotent(s: str) -> None:
    once = fingerprint(s)
    assert fingerprint(once) == once


@given(_TEXT)
def test_fingerprint_output_is_ascii_lower_sorted_unique(s: str) -> None:
    fp = fingerprint(s)
    # ASCII only (accents folded, non-alnum gone).
    assert fp == unicodedata.normalize("NFC", fp)
    assert fp.isascii()
    if fp:
        tokens = fp.split(" ")
        assert tokens == sorted(tokens)  # sorted
        assert len(tokens) == len(set(tokens))  # unique
        assert all(t.isalnum() and t.islower() or t.isdigit() for t in tokens)


@given(st.lists(st.from_regex(r"[a-z]{1,6}", fullmatch=True), min_size=1, max_size=6))
def test_fingerprint_permutation_invariant(tokens: list[str]) -> None:
    forward = " ".join(tokens)
    backward = " ".join(reversed(tokens))
    assert fingerprint(forward) == fingerprint(backward)
