"""Entity-resolution scoring + thresholds for fund-name matching.

Tier 2 of the ER pipeline: fuzzy-match on the *fingerprint*
of each name using ``token_set_ratio`` (word-order / generic-token tolerant). Scores
0-100 map to a decision: ``>= 92`` auto-merge, ``80-92`` gray zone (-> LLM
adjudication), ``< 80`` reject. Fingerprinting is delegated to ``normalization`` so
case/punctuation/order are already collapsed before scoring.

Pure module: ``rapidfuzz`` + ``app.domain.normalization`` only.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from rapidfuzz import fuzz

from app.domain.normalization import fingerprint

# token_set_ratio cutoffs (0-100). At/above AUTO -> auto-merge; in [GRAY, AUTO) ->
# gray zone for tier-3 LLM selection; below GRAY -> reject.
AUTO_THRESHOLD: float = 92.0
GRAY_THRESHOLD: float = 80.0


class MatchDecision(StrEnum):
    """Outcome bucket for a similarity score."""

    AUTO = "auto"
    GRAY = "gray"
    REJECT = "reject"


@dataclass(frozen=True)
class Candidate:
    """A persisted reference fund considered as a match target."""

    ref_id: str
    name: str


def similarity(a: str, b: str) -> float:
    """Conservative fuzzy similarity over the fingerprints of ``a`` and ``b`` (0-100).

    ``min(token_set_ratio, token_sort_ratio)``. ``token_set_ratio`` alone scores on the
    token *intersection*, so "Atlas Global Opportunities" vs "...Opportunities II" (a
    different fund) scores 100 — a silent false auto-merge. The
    order-sensitive ``token_sort_ratio`` penalizes the extra/changed token, dropping such
    pairs into the gray zone for LLM/human adjudication instead of auto-merging. Taking the
    min keeps genuine variants (case/punctuation/order, share-class tokens already stripped
    upstream) high while making "extra distinguishing token" pairs fail the AUTO bar.
    """
    fa, fb = fingerprint(a), fingerprint(b)
    base = min(fuzz.token_set_ratio(fa, fb), fuzz.token_sort_ratio(fa, fb))
    # Any differing token (after upstream suffix/share-class stripping) is a genuine
    # distinguisher — "…Opportunities" vs "…Opportunities II", "Macro" vs "Micro". Even a
    # 2-char extra token leaves token_sort high, so a metric alone can't catch it; cap such
    # pairs just below AUTO so they go to adjudication instead of silently auto-merging (C2).
    # AUTO therefore means fingerprint-identical — the safe precision-first contract for funds.
    if set(fa.split()) != set(fb.split()):
        return min(base, AUTO_THRESHOLD - 0.01)
    return base


def decide(score: float) -> MatchDecision:
    """Bucket a 0-100 similarity score into a :class:`MatchDecision`.

    ``>= AUTO_THRESHOLD`` -> ``AUTO``; ``>= GRAY_THRESHOLD`` -> ``GRAY``; else
    ``REJECT``. Boundaries are inclusive on the upper bucket.
    """
    if score >= AUTO_THRESHOLD:
        return MatchDecision.AUTO
    if score >= GRAY_THRESHOLD:
        return MatchDecision.GRAY
    return MatchDecision.REJECT


def best_candidates(
    target: str,
    candidates: list[Candidate],
    top_k: int = 5,
) -> list[tuple[Candidate, float]]:
    """Score ``target`` against each candidate, return the top ``top_k`` desc.

    Ties keep input order (Python's sort is stable). ``top_k <= 0`` yields an empty
    list; a ``top_k`` larger than the candidate count returns all of them.
    """
    scored = [(c, similarity(target, c.name)) for c in candidates]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    if top_k < 0:
        top_k = 0
    return scored[:top_k]
