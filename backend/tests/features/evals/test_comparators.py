"""Exhaustive unit tests for the pure eval comparators (incl. the None matrix)."""
from __future__ import annotations

import pytest

from app.features.evals.comparators import (
    classify_outcome,
    exact,
    fuzzy_text,
    numeric_close,
)


# ── numeric_close ─────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("expected", "got", "want"),
    [
        (None, None, True),         # both blank → agree
        (None, 0.01, False),        # one None
        (0.01, None, False),        # one None (other side)
        (0.0123, 0.0123, True),     # exact
        (0.0123, 0.01231, True),    # within default tol (1e-5 < 5e-5)
        (0.0123, 0.0130, False),    # outside tol
        (-0.0124, -0.0124, True),   # negatives
        (0.0, 0.0, True),           # zeros are not None
    ],
)
def test_numeric_close(expected, got, want):
    assert numeric_close(expected, got) is want


def test_numeric_close_custom_tol():
    assert numeric_close(1.0, 1.4, tol=0.5) is True
    assert numeric_close(1.0, 1.6, tol=0.5) is False


def test_numeric_close_boundary_inclusive():
    assert numeric_close(0.0, 5e-5) is True       # exactly at tol → inclusive
    assert numeric_close(0.0, 5e-5 + 1e-9) is False


# ── fuzzy_text ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("expected", "got", "want"),
    [
        (None, None, True),
        (None, "x", False),
        ("x", None, False),
        ("Quarterly", "Quarterly", True),
        ("Atlas Global Fund", "Global Atlas Fund", True),   # token_set ignores order
        ("Quarterly", "Monthly", False),
        ("", "", False),                                    # both non-None but no tokens → 0
    ],
)
def test_fuzzy_text(expected, got, want):
    assert fuzzy_text(expected, got) is want


def test_fuzzy_text_min_ratio_threshold():
    # "quarterly" vs "quartly" ≈ 87.5: below a strict 90 default, above a loose 80.
    assert fuzzy_text("quarterly", "quartly") is False
    assert fuzzy_text("quarterly", "quartly", min_ratio=80) is True


# ── exact ─────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("expected", "got", "want"),
    [
        (None, None, True),
        (None, 1, False),
        (1, 1, True),
        ("a", "a", True),
        ("a", "b", False),
        (1, 1.0, True),   # python equality
    ],
)
def test_exact(expected, got, want):
    assert exact(expected, got) is want


# ── classify_outcome ──────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("expected", "got", "want"),
    [
        (None, None, "correct"),          # blank stayed blank
        (0.01, None, "omitted"),          # dropped a real value
        (None, 0.01, "hallucinated"),     # invented a value
        (0.0123, 0.0123, "correct"),      # match
        (0.0123, 0.9, "wrong"),           # present-but-different
        (0.0123, 0.01231, "correct"),     # within tol
    ],
)
def test_classify_outcome(expected, got, want):
    assert classify_outcome(expected, got) == want


def test_classify_outcome_custom_tol():
    assert classify_outcome(1.0, 1.4, tol=0.5) == "correct"
    assert classify_outcome(1.0, 1.6, tol=0.5) == "wrong"
