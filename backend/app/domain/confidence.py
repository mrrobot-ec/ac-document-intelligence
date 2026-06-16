"""Confidence math: logprob -> probability, and fusing signals into a label.

We collect several *independent* reliability signals for an extracted field —
quote grounding, value/arithmetic consistency, self-consistency vote agreement, the
model's mean-token probability, and the model's own self-reported label — and fuse
them into a single ``high|medium|low`` used by the review queue (voting +
flagging, abstain on disagreement).

Pure module: stdlib ``math`` only.
"""

from __future__ import annotations

import math


def mean_token_prob(logprobs: list[float]) -> float | None:
    """Mean per-token probability from a list of log-probabilities.

    Each logprob is ``ln(p)``; we average the exponentiated probabilities. Returns
    ``None`` for an empty list (no tokens -> no confidence signal).
    """
    if not logprobs:
        return None
    return sum(math.exp(lp) for lp in logprobs) / len(logprobs)


def combine_confidence(
    *,
    quote_verified: bool | None,
    value_consistent: bool | None,
    vote_agreement: int | None,
    total_votes: int,
    logprob_conf: float | None,
    model_label: str | None,
) -> str:
    """Fuse reliability signals into ``'high' | 'medium' | 'low'``.

    Signals
    -------
    * ``quote_verified`` — did the source quote ground in the document?
      (``True``/``False``/``None`` = not checked)
    * ``value_consistent`` — did the value match its quote / arithmetic check?
      (``True``/``False``/``None`` = not checked)
    * ``vote_agreement`` / ``total_votes`` — self-consistency: how many of
      ``total_votes`` samples agreed on this cell. ``None`` agreement = no vote run.
    * ``logprob_conf`` — mean token probability (``None`` when logprobs unavailable).
    * ``model_label`` — the model's own ``high|medium|low`` self-report.

    Rule table (first match wins)
    -----------------------------
    ======  =========================================================  ========
    Order   Condition                                                  Result
    ======  =========================================================  ========
    1       ``quote_verified is False`` OR ``value_consistent is       ``low``
            False`` (a hard contradiction overrides everything)
    2       unanimous vote (``vote_agreement == total_votes`` with     ``high``
            ``total_votes > 0``) AND (``logprob_conf is None`` or
            ``>= 0.9``) AND ``quote_verified is True``
    3       a vote ran but *strict majority is missing*                ``low``
            (``vote_agreement`` present and
            ``vote_agreement < ceil(total_votes / 2)``)
    4       ``model_label == 'low'`` (self-reported low caps the        ``low``
            result)
    5       otherwise                                                  ``medium``
    ======  =========================================================  ========

    Notes: rule 2 requires *positive* quote verification (``None`` does not qualify
    for ``high``); ``logprob_conf is None`` is treated as non-blocking for ``high``
    (absence of the signal is not evidence against). The strict-majority floor in
    rule 3 only fires when a vote actually ran (``vote_agreement is not None``).
    """
    # Rule 1 — hard contradiction.
    if quote_verified is False or value_consistent is False:
        return "low"

    # Rule 2 — everything lines up for high confidence.
    unanimous = total_votes > 0 and vote_agreement == total_votes
    logprob_ok = logprob_conf is None or logprob_conf >= 0.9
    if unanimous and logprob_ok and quote_verified is True:
        return "high"

    # Rule 3 — a vote ran but strict majority is missing.
    if vote_agreement is not None and vote_agreement < math.ceil(total_votes / 2):
        return "low"

    # Rule 4 — model self-reports low.
    if model_label == "low":
        return "low"

    # Rule 5 — default.
    return "medium"
