"""ADVERSARIAL AUDIT — entity-resolution false AUTO-merge (silent data corruption).

The matcher (D5) uses rapidfuzz.token_set_ratio over fingerprints, with >=92 -> AUTO
(no human review). token_set_ratio scores the *intersection* of token sets, so a name
that differs from another ONLY by an extra short token ("II", "III") or a single
one-character-different token ("Macro"/"Micro") scores ~100 and auto-merges two
DISTINCT funds. Returns from Fund II then get filed under Fund I — corruption with no
review item, no flag.

These tests assert the contract "different funds must NOT auto-merge"; they are RED.
"""
from __future__ import annotations

import pytest

from app.domain.matching import MatchDecision, decide, similarity

# (name_a, name_b) pairs that are GENUINELY DIFFERENT funds.
DISTINCT_FUNDS = [
    ("Atlas Global Opportunities Fund Ltd", "Atlas Global Opportunities Fund II Ltd"),
    ("Blackstone Alternative Alpha Fund", "Blackstone Alternative Alpha Fund III"),
    ("Meridian Macro Fund", "Meridian Micro Fund"),
]


@pytest.mark.parametrize(("a", "b"), DISTINCT_FUNDS)
def test_distinct_funds_must_not_auto_merge(a: str, b: str) -> None:
    """A successor/sister fund ('... II') or one-token-different name must not AUTO-merge."""
    score = similarity(a, b)
    decision = decide(score)
    assert decision is not MatchDecision.AUTO, (
        f"{a!r} vs {b!r} scored {score} -> AUTO (silent merge of two different funds)"
    )


def test_roman_numeral_suffix_scores_exactly_100() -> None:
    """Pin the root cause: token_set_ratio is blind to a trailing roman-numeral token."""
    score = similarity("Atlas Global Opportunities", "Atlas Global Opportunities II")
    # This is the bug: a perfect 100 for two different funds.
    assert score < 92, f"expected sub-AUTO score, got {score}"
