"""Tests for app.domain.matching — fuzzy similarity, thresholds, candidate ranking."""

from __future__ import annotations

from app.domain.matching import (
    AUTO_THRESHOLD,
    GRAY_THRESHOLD,
    Candidate,
    MatchDecision,
    best_candidates,
    decide,
    similarity,
)

# ── similarity ────────────────────────────────────────────────────────────────


def test_similarity_identical_after_fingerprint() -> None:
    assert similarity("Atlas Global Fund", "atlas  GLOBAL fund") == 100.0


def test_similarity_order_insensitive() -> None:
    assert similarity("Global Atlas", "Atlas Global") == 100.0


def test_similarity_disjoint_is_low() -> None:
    assert similarity("Atlas Global", "Brookfield Credit") < GRAY_THRESHOLD


def test_similarity_identical_base_is_auto() -> None:
    # Same base name (legal suffixes are stripped before matching in the pipeline).
    assert similarity("Atlas Global Opportunities", "Atlas Global Opportunities") >= AUTO_THRESHOLD


def test_similarity_extra_distinguishing_token_not_auto() -> None:
    # C2: an extra *distinguishing* token (roman numeral, Macro vs Micro) must NOT auto-merge
    # two different funds — min(token_set, token_sort) drops them out of the AUTO band.
    assert similarity("Atlas Global Opportunities", "Atlas Global Opportunities II") < AUTO_THRESHOLD
    assert similarity("Meridian Macro Fund", "Meridian Micro Fund") < AUTO_THRESHOLD


# ── decide ────────────────────────────────────────────────────────────────────


def test_decide_auto_at_threshold() -> None:
    assert decide(AUTO_THRESHOLD) is MatchDecision.AUTO


def test_decide_auto_above() -> None:
    assert decide(99.0) is MatchDecision.AUTO


def test_decide_gray_just_below_auto() -> None:
    assert decide(AUTO_THRESHOLD - 0.1) is MatchDecision.GRAY


def test_decide_gray_at_gray_threshold() -> None:
    assert decide(GRAY_THRESHOLD) is MatchDecision.GRAY


def test_decide_reject_just_below_gray() -> None:
    assert decide(GRAY_THRESHOLD - 0.1) is MatchDecision.REJECT


def test_decide_reject_zero() -> None:
    assert decide(0.0) is MatchDecision.REJECT


def test_match_decision_is_str_enum() -> None:
    assert MatchDecision.AUTO == "auto"
    assert MatchDecision.GRAY == "gray"
    assert MatchDecision.REJECT == "reject"


# ── best_candidates ───────────────────────────────────────────────────────────


def _cands() -> list[Candidate]:
    return [
        Candidate("1", "Atlas Global Opportunities"),
        Candidate("2", "Brookfield Credit Partners"),
        Candidate("3", "Atlas Global Opps"),
        Candidate("4", "Pinnacle Macro"),
    ]


def test_best_candidates_sorted_desc() -> None:
    result = best_candidates("Atlas Global Opportunities Fund", _cands(), top_k=3)
    scores = [s for _, s in result]
    assert scores == sorted(scores, reverse=True)
    assert result[0][0].ref_id == "1"


def test_best_candidates_respects_top_k() -> None:
    assert len(best_candidates("Atlas", _cands(), top_k=2)) == 2


def test_best_candidates_top_k_zero_empty() -> None:
    assert best_candidates("Atlas", _cands(), top_k=0) == []


def test_best_candidates_top_k_negative_empty() -> None:
    assert best_candidates("Atlas", _cands(), top_k=-3) == []


def test_best_candidates_top_k_larger_than_list() -> None:
    result = best_candidates("Atlas", _cands(), top_k=99)
    assert len(result) == len(_cands())


def test_best_candidates_empty_candidates() -> None:
    assert best_candidates("Atlas", [], top_k=5) == []


def test_best_candidates_default_top_k_is_five() -> None:
    many = [Candidate(str(i), f"Fund {i}") for i in range(10)]
    assert len(best_candidates("Fund 1", many)) == 5


def test_best_candidates_stable_on_ties() -> None:
    # two identical names -> identical scores -> input order preserved
    cands = [Candidate("a", "Same Name"), Candidate("b", "Same Name")]
    result = best_candidates("Totally Different", cands, top_k=2)
    assert [c.ref_id for c, _ in result] == ["a", "b"]


def test_candidate_is_frozen() -> None:
    c = Candidate("1", "Atlas")
    try:
        c.ref_id = "2"  # type: ignore[misc]
    except (AttributeError, TypeError):
        return
    raise AssertionError("Candidate should be frozen")
