"""Tests for app.domain.memory_math — 100% branch coverage of pure memory helpers.

Covers:
- recency: identity at t=0, decay with days, growth with strength, zero-strength guard
- memory_score: monotonic in relevance, recency, importance; default weights work
- dedup_key: normalisation (lowercase/strip), predicate distinguishes, None handling
"""
from __future__ import annotations

import math

import pytest

from app.domain.memory_math import dedup_key, memory_score, recency

# ── recency ───────────────────────────────────────────────────────────────────


def test_recency_zero_days_is_one() -> None:
    """At access time, recency = 1 regardless of strength."""
    assert recency(0.0, strength=1) == 1.0


def test_recency_zero_days_strength_five_is_one() -> None:
    assert recency(0.0, strength=5) == 1.0


def test_recency_decreases_with_days() -> None:
    """Older memories have lower recency."""
    assert recency(1.0, strength=1) < recency(0.0, strength=1)
    assert recency(10.0, strength=1) < recency(1.0, strength=1)


def test_recency_increases_with_strength() -> None:
    """Higher strength = slower forgetting = higher recency at same age."""
    assert recency(5.0, strength=10) > recency(5.0, strength=1)


def test_recency_zero_strength_guarded() -> None:
    """strength=0 must not divide by zero; guard clamps to max(s,1)."""
    # max(0,1)=1, so same as strength=1
    assert math.isclose(recency(1.0, strength=0), recency(1.0, strength=1))


def test_recency_formula() -> None:
    """Verify the exact formula: e^(-t/S)."""
    assert math.isclose(recency(3.0, strength=3), math.exp(-1.0))


def test_recency_negative_days_clamped_to_one() -> None:
    """Negative elapsed time (pinned fake clock predating DB now()) clamps to recency=1.0,
    keeping memory_score bounded (no e^(-t/S) > 1)."""
    assert recency(-5.0, strength=3) == 1.0
    # memory_score therefore stays within its bounded range for negative days.
    assert memory_score(relevance=0.5, days_since_access=-5.0, strength=3, importance=5) == (
        memory_score(relevance=0.5, days_since_access=0.0, strength=3, importance=5)
    )


# ── memory_score ──────────────────────────────────────────────────────────────


def test_memory_score_monotonic_in_relevance() -> None:
    """Higher relevance → higher score (all else equal)."""
    base = dict(days_since_access=0.0, strength=1, importance=5)
    assert memory_score(relevance=0.9, **base) > memory_score(relevance=0.5, **base)


def test_memory_score_monotonic_in_recency() -> None:
    """Fresher access → higher score (lower days_since_access)."""
    base = dict(relevance=0.5, strength=1, importance=5)
    assert memory_score(days_since_access=0.0, **base) > memory_score(days_since_access=10.0, **base)


def test_memory_score_monotonic_in_importance() -> None:
    """Higher importance → higher score."""
    base = dict(relevance=0.5, days_since_access=1.0, strength=1)
    assert memory_score(importance=9, **base) > memory_score(importance=3, **base)


def test_memory_score_monotonic_in_strength() -> None:
    """Higher strength → higher score (all else equal), via slower recency decay.

    Spec requires asserting strength-monotonicity on memory_score directly, not only on
    the underlying recency helper. With days>0 the inequality is strict (stronger memory =
    slower forgetting = higher recency); at days=0 recency is 1.0 for any strength, so the
    score is unchanged (>= but not >).
    """
    base = dict(relevance=0.5, days_since_access=3.0, importance=5)
    assert memory_score(strength=10, **base) > memory_score(strength=1, **base)


def test_memory_score_strength_no_effect_at_zero_days() -> None:
    """At days_since_access=0, recency=1.0 regardless of strength → score is >= (here, ==)."""
    base = dict(relevance=0.5, days_since_access=0.0, importance=5)
    assert memory_score(strength=10, **base) >= memory_score(strength=1, **base)
    assert math.isclose(memory_score(strength=10, **base), memory_score(strength=1, **base))


def test_memory_score_default_weights() -> None:
    """Spot-check default-weight formula with known inputs."""
    r, t, s, imp = 0.8, 0.0, 1, 5
    expected = 1.0 * 0.8 + 0.5 * 1.0 + 0.5 * 0.5
    assert math.isclose(memory_score(r, t, s, imp), expected)


def test_memory_score_custom_weights() -> None:
    """Custom weight keyword arguments are honoured."""
    score = memory_score(0.5, 0.0, 1, 10, w_rel=2.0, w_rec=0.0, w_imp=0.0)
    assert math.isclose(score, 1.0)  # 2.0 * 0.5 + 0 + 0


# ── dedup_key ─────────────────────────────────────────────────────────────────


def test_dedup_key_lowercases_and_strips() -> None:
    key = dedup_key("user", None, "  Apple Inc  ", "  Founded  ")
    assert key == ("user", None, "apple inc", "founded")


def test_dedup_key_none_subject_and_predicate() -> None:
    """None subject and predicate both become empty strings."""
    key = dedup_key("global", None, None, None)
    assert key == ("global", None, "", "")


def test_dedup_key_distinguishes_predicates() -> None:
    k1 = dedup_key("user", None, "apple", "founded")
    k2 = dedup_key("user", None, "apple", "ceo")
    assert k1 != k2


def test_dedup_key_scope_id_preserved() -> None:
    """scope_id passes through unchanged (UUID string or None)."""
    sid = "550e8400-e29b-41d4-a716-446655440000"
    key = dedup_key("user", sid, "apple", "founded")
    assert key[1] == sid


@pytest.mark.parametrize(
    "subject, predicate, expected_sub, expected_pred",
    [
        ("  FOO  ", "BAR", "foo", "bar"),
        ("", "baz", "", "baz"),
        (None, "BAZ", "", "baz"),
    ],
)
def test_dedup_key_parametrized_normalisation(
    subject: str | None, predicate: str, expected_sub: str, expected_pred: str
) -> None:
    _, _, sub, pred = dedup_key("user", None, subject, predicate)
    assert sub == expected_sub
    assert pred == expected_pred
