"""Tests for app.domain.confidence — logprob math + signal fusion rule table.

Every branch of ``combine_confidence``'s rule table is exercised (the docstring's
ordered rules 1-5, including short-circuits).
"""

from __future__ import annotations

import math

import pytest

from app.domain.confidence import combine_confidence, mean_token_prob

# ── mean_token_prob ───────────────────────────────────────────────────────────


def test_mean_token_prob_empty_is_none() -> None:
    assert mean_token_prob([]) is None


def test_mean_token_prob_zero_logprob_is_one() -> None:
    assert mean_token_prob([0.0]) == 1.0


def test_mean_token_prob_averages_probabilities() -> None:
    # two tokens each p=0.5 -> mean 0.5
    assert math.isclose(mean_token_prob([math.log(0.5), math.log(0.5)]), 0.5)


def test_mean_token_prob_mixed() -> None:
    val = mean_token_prob([math.log(0.9), math.log(0.1)])
    assert val is not None
    assert math.isclose(val, 0.5)


# ── combine_confidence: a sensible default kwargs bundle ──────────────────────


def _cc(**overrides: object) -> str:
    base: dict[str, object] = dict(
        quote_verified=True,
        value_consistent=True,
        vote_agreement=3,
        total_votes=3,
        logprob_conf=0.95,
        model_label="high",
    )
    base.update(overrides)
    return combine_confidence(**base)  # type: ignore[arg-type]


# Rule 1 — hard contradiction.
def test_quote_verified_false_is_low() -> None:
    assert _cc(quote_verified=False) == "low"


def test_value_consistent_false_is_low() -> None:
    assert _cc(value_consistent=False) == "low"


def test_both_false_is_low() -> None:
    assert _cc(quote_verified=False, value_consistent=False) == "low"


# Rule 2 — high path and each way it can fail to "high".
def test_high_when_unanimous_and_logprob_ok_and_quote_verified() -> None:
    assert _cc() == "high"


def test_high_with_logprob_none_still_high() -> None:
    assert _cc(logprob_conf=None) == "high"


def test_high_at_logprob_exactly_threshold() -> None:
    assert _cc(logprob_conf=0.9) == "high"


def test_not_high_when_logprob_below_threshold() -> None:
    # majority still met (3/3), model high -> falls through to medium
    assert _cc(logprob_conf=0.89) == "medium"


def test_not_high_when_quote_not_verified_none() -> None:
    # quote_verified None disqualifies high; vote still unanimous, model high -> medium
    assert _cc(quote_verified=None) == "medium"


def test_not_high_when_not_unanimous() -> None:
    # 2/3 agreement: majority met (ceil(3/2)=2) but not unanimous -> not high
    assert _cc(vote_agreement=2, total_votes=3, logprob_conf=0.95) == "medium"


def test_not_unanimous_when_total_votes_zero() -> None:
    # total_votes==0 means unanimous guard (total>0) is False -> not high.
    # vote_agreement None so majority floor skipped; model high -> medium.
    assert _cc(vote_agreement=None, total_votes=0) == "medium"


# Rule 3 — strict majority missing.
def test_strict_minority_is_low() -> None:
    # 1/3: ceil(3/2)=2, 1<2 -> low (overrides model_label even if high)
    assert _cc(vote_agreement=1, total_votes=3, logprob_conf=0.5) == "low"


def test_exactly_majority_not_low() -> None:
    # 2/3: 2 == ceil(3/2) -> not below majority -> medium (not unanimous)
    assert _cc(vote_agreement=2, total_votes=3, logprob_conf=0.5) == "medium"


def test_majority_floor_skipped_when_no_vote() -> None:
    # vote_agreement None -> rule 3 skipped entirely; model low -> low (rule 4)
    assert _cc(vote_agreement=None, total_votes=0, model_label="low") == "low"


# Rule 4 — model self-reports low.
def test_model_low_caps_to_low() -> None:
    # majority met (2/3), logprob low so not high, model low -> low
    assert _cc(vote_agreement=2, total_votes=3, logprob_conf=0.5, model_label="low") == "low"


# Rule 5 — default medium.
def test_default_medium() -> None:
    assert _cc(vote_agreement=2, total_votes=3, logprob_conf=0.5, model_label="medium") == "medium"


def test_model_label_none_defaults_medium() -> None:
    assert _cc(vote_agreement=2, total_votes=3, logprob_conf=0.5, model_label=None) == "medium"


@pytest.mark.parametrize("label", ["high", "medium", None])
def test_result_is_always_a_known_label(label: str | None) -> None:
    out = _cc(model_label=label, vote_agreement=2, total_votes=3, logprob_conf=0.5)
    assert out in {"high", "medium", "low"}
