"""Pure memory math — no DB/LLM. Generative-Agents recency×importance×relevance + MemoryBank decay."""
from __future__ import annotations

import math

# Hybrid-score weights, single-sourced here: relevance dominates for an analyst, recency and
# importance are secondary. These are the ``memory_score`` keyword defaults AND are imported by
# app.features.memory.service to build the equivalent SQL ORDER BY (one source of truth).
W_REL = 1.0
W_REC = 0.5
W_IMP = 0.5


def recency(days_since_access: float, strength: int) -> float:
    """MemoryBank R = e^(−t/S); t in days, S = strength (≥1).

    t is clamped to ≥0 so recency stays in (0, 1]: negative elapsed time is reachable
    when a pinned fake clock predates the DB ``now()``, and an un-clamped e^(−t/S) would
    exceed 1 and break ``memory_score``'s bounded-signals contract.
    """
    return math.exp(-max(days_since_access, 0.0) / max(strength, 1))


def memory_score(
    relevance: float,
    days_since_access: float,
    strength: int,
    importance: int,
    *,
    w_rel: float = W_REL,
    w_rec: float = W_REC,
    w_imp: float = W_IMP,
) -> float:
    """Combine bounded signals; relevance dominates for an analyst."""
    return (
        w_rel * relevance
        + w_rec * recency(days_since_access, strength)
        + w_imp * (importance / 10.0)
    )


def dedup_key(
    scope_type: str,
    scope_id: str | None,
    subject: str | None,
    predicate: str | None,
) -> tuple[str, str | None, str, str]:
    return (scope_type, scope_id, (subject or "").strip().lower(), (predicate or "").strip().lower())
