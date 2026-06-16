"""Pure field comparators + outcome classification for the eval harness.

Every function here is total, side-effect-free, and ``None``-aware. The eval set
distinguishes four outcomes per field (confusion buckets):

* ``correct``     — expected present, got present, comparator passed.
* ``wrong``       — expected present, got present, comparator failed.
* ``omitted``     — expected present, got missing (the model dropped a real value).
* ``hallucinated``— expected missing, got present (the model invented a value).

``None`` is the single "missing" sentinel for both numbers and text — the
missing-vs-zero discipline means a blank cell is ``None``, never ``0``.
"""
from __future__ import annotations

from rapidfuzz.fuzz import token_set_ratio


def numeric_close(expected: float | None, got: float | None, tol: float = 5e-5) -> bool:
    """Absolute-tolerance float compare with explicit ``None`` semantics.

    ``None == None`` is ``True`` (both agree the cell is blank); exactly one
    ``None`` is ``False`` (one side has a value the other lacks).
    """
    if expected is None and got is None:
        return True
    if expected is None or got is None:
        return False
    return abs(expected - got) <= tol


def fuzzy_text(expected: str | None, got: str | None, min_ratio: float = 90.0) -> bool:
    """Token-set-ratio fuzzy string match with ``None`` semantics.

    Mirrors :func:`numeric_close`: both ``None`` → ``True``, one ``None`` →
    ``False``. Otherwise a rapidfuzz ``token_set_ratio`` (order/duplicate
    insensitive) must meet ``min_ratio`` on a 0-100 scale.
    """
    if expected is None and got is None:
        return True
    if expected is None or got is None:
        return False
    return token_set_ratio(expected, got) >= min_ratio


def exact(expected: object, got: object) -> bool:
    """Strict equality. ``None == None`` is ``True`` like the others."""
    return expected == got


def classify_outcome(expected: float | None, got: float | None, tol: float = 5e-5) -> str:
    """Bucket a single numeric (expected, got) pair into a confusion category.

    Presence drives ``omitted`` / ``hallucinated``; when both sides are present the
    value comparison (:func:`numeric_close`) decides ``correct`` vs ``wrong``. The
    both-missing case is ``correct`` — the model rightly left a blank cell blank.

    * ``omitted``      — ``expected`` is not ``None``, ``got`` is ``None``.
    * ``hallucinated`` — ``expected`` is ``None``, ``got`` is not ``None``.
    * ``correct``      — both ``None``, or both present and within ``tol``.
    * ``wrong``        — both present but outside ``tol``.
    """
    exp_missing = expected is None
    got_missing = got is None
    if exp_missing and got_missing:
        return "correct"
    if exp_missing:
        return "hallucinated"
    if got_missing:
        return "omitted"
    return "correct" if numeric_close(expected, got, tol) else "wrong"
