"""Quote grounding + arithmetic-consistency checks for extracted returns data.

Two jobs:

* **Quote verification** — confirm a model-supplied ``source_quote`` actually occurs
  in the document text, tolerant of whitespace/unicode noise (ligatures, accents,
  collapsed spaces). A value can additionally be checked against the number inside
  its own quote.
* **Arithmetic checks (LAVA pattern)** — recompute ``YTD ≈ ∏(1+mᵢ)−1`` from the
  monthly cells and compare to the stated YTD within a *display-rounding* tolerance.
  ``equal`` is ``None`` (abstain) whenever any input is missing — the missing-vs-zero
  discipline: never invent a 0.

Numbers everywhere are decimal fractions (1.24% -> 0.0124). Pure module: stdlib only.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Ligatures NFD does NOT decompose (only NFKD would, and NFKD is too aggressive for
# accents); map them explicitly so "office" reads the same whether typeset with "ﬁ".
_LIGATURES = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
}
_LIGATURE_RE = re.compile("|".join(map(re.escape, _LIGATURES)))

# Footnote / estimate markers that may trail a printed number ("1.24%*").
_FOOTNOTE_MARKS = "*†‡"

# Tokens that explicitly mean "no number here".
_NULLISH = {"", "—", "–", "-", "n/a", "na", "n.a.", "nil", "none"}


@dataclass(frozen=True)
class ArithmeticCheck:
    """Outcome of one numeric reconciliation (e.g. a YTD row).

    ``equal`` is ``None`` when the check is undecidable (a missing input), per the
    LAVA abstention rule — distinct from ``False`` (computed, but mismatched).
    """

    calculation: float | None
    stated: float | None
    equal: bool | None
    tolerance: float


def normalize_for_match(text: str) -> str:
    """Canonicalise text for tolerant containment.

    NFD-decompose and drop combining marks (accent-fold), map the Latin ligatures
    NFD leaves intact, collapse every whitespace run (incl. newlines/tabs) to one
    space, lower-case, strip ends.
    """
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = _LIGATURE_RE.sub(lambda m: _LIGATURES[m.group(0)], text)
    text = re.sub(r"\s+", " ", text)
    return text.lower().strip()


def quote_in_text(quote: str, text: str) -> bool:
    """True iff ``quote`` occurs in ``text`` after normalisation.

    Empty / whitespace-only / None-ish quotes return ``False`` — there is nothing to
    ground, so we treat it as unverified rather than vacuously true.
    """
    if not quote:
        return False
    needle = normalize_for_match(quote)
    if not needle:
        return False
    return needle in normalize_for_match(text)


def parse_percent_token(s: str) -> float | None:
    """Parse a printed percentage token into a decimal fraction.

    Handles, in any combination: a leading sign, parenthesised negatives
    (``(1.24)`` / ``(1.24)%`` -> -0.0124), a trailing ``%``, trailing footnote marks
    (``*`` / ``†`` / ``‡``), thousands commas, and surrounding whitespace. A bare
    number with no ``%`` is still treated as a percent (``1.24`` -> 0.0124). Returns
    ``None`` for null-ish tokens (``""`` / ``—`` / ``n/a``) or anything unparseable.
    """
    if s is None:
        return None
    raw = s.strip()
    if raw.lower() in _NULLISH:
        return None

    # Strip trailing footnote markers (possibly several) before anything else.
    raw = raw.rstrip(_FOOTNOTE_MARKS + " ")
    if raw.lower() in _NULLISH:
        return None

    negative = False
    # Parenthesised negative: "(1.24)" or "(1.24)%". Tolerate a trailing % after ")".
    paren = re.fullmatch(r"\((?P<body>[^()]*)\)\s*%?", raw)
    if paren is not None:
        negative = True
        raw = paren.group("body").strip()

    # Drop a single trailing percent sign if present.
    had_percent = raw.endswith("%")
    if had_percent:
        raw = raw[:-1].strip()

    # Remove thousands separators.
    raw = raw.replace(",", "")

    if raw in {"", "+", "-"}:
        return None
    try:
        number = float(raw)
    except ValueError:
        return None

    if negative:
        number = -abs(number)
    return number / 100.0


def value_matches_quote(value: float, quote: str, tol: float = 5e-5) -> bool | None:
    """Compare a parsed ``value`` (decimal fraction) to the number inside ``quote``.

    First tries the whole quote as a single token (the monthly-return cell case, e.g.
    ``"(1.24)%"``). If that's undecidable, falls back to scanning *every* number token in a
    prose quote (the fact case, e.g. ``"Management fee of 1.75% per annum"``) and matches if
    any equals ``value``. Returns ``None`` only when the quote carries no parseable number
    at all; otherwise ``True``/``False``. This closes the gap where a prose-quoted fee whose
    quote contradicts the value was abstained-into-``verified`` (review finding H1).
    """
    parsed = parse_percent_token(quote)
    if parsed is not None:
        return abs(value - parsed) <= tol
    numbers = numbers_in_text(quote)
    if not numbers:
        return None
    # A prose quote mixes percent-denominated facts (fees: "1.75%") and count facts
    # (notice: "45 days"). parse_percent_token always divides by 100, so accept either the
    # percent reading (n) or the raw count (n*100) — enough to confirm the value is present
    # while still catching a value that matches neither (a genuine quote/value contradiction).
    return any(abs(value - n) <= tol or abs(value - n * 100.0) <= tol * 100.0 for n in numbers)


_NUMBER_TOKEN_RE = re.compile(r"\(?-?\d[\d,]*(?:\.\d+)?\)?\s*%?")


def numbers_in_text(text: str) -> list[float]:
    """Every number token in ``text`` parsed to a decimal fraction (percent convention).

    Used to confirm a numeric value actually appears inside a prose quote. Reuses
    ``parse_percent_token`` per token so parentheses-negatives, ``%`` and thousands commas
    are handled identically to single-token parsing.
    """
    out: list[float] = []
    for match in _NUMBER_TOKEN_RE.finditer(text):
        parsed = parse_percent_token(match.group())
        if parsed is not None:
            out.append(parsed)
    return out


def compound(returns: list[float]) -> float:
    """Geometric chaining: ``∏(1+r) − 1``. Empty list compounds to 0.0."""
    product = 1.0
    for r in returns:
        product *= 1.0 + r
    return product - 1.0


def ytd_check(
    monthlies: dict[int, float | None],
    stated_ytd: float | None,
    decimals: int = 2,
) -> ArithmeticCheck:
    """Reconcile a stated YTD against the compounded monthly returns.

    ``monthlies`` is keyed by month number 1..12 (a subset is fine). The calculation
    compounds the present months *in calendar order*. If the stated YTD is missing,
    there are no months, or any present month value is ``None``, the check abstains
    (``equal=None``) — we never substitute 0 for a missing cell.

    The tolerance models accumulated display-rounding: each of the ``n`` monthly
    figures plus the YTD is printed rounded to ``decimals`` places, so the worst-case
    error grows with ``n``. ``tolerance = (n*0.5 + 0.5) * 10**(-decimals) / 100``
    (a half-ULP per printed value, expressed in fraction units).
    """
    months_in_order = [monthlies[m] for m in sorted(monthlies)]
    n_months = len(months_in_order)
    tolerance = (n_months * 0.5 + 0.5) * 10 ** (-decimals) / 100

    if stated_ytd is None or n_months == 0 or any(v is None for v in months_in_order):
        return ArithmeticCheck(
            calculation=None,
            stated=stated_ytd,
            equal=None,
            tolerance=tolerance,
        )

    # mypy: all-None excluded above, so these are concrete floats.
    calculation = compound([v for v in months_in_order if v is not None])
    equal = abs(calculation - stated_ytd) <= tolerance
    return ArithmeticCheck(
        calculation=calculation,
        stated=stated_ytd,
        equal=equal,
        tolerance=tolerance,
    )


def sane_monthly_return(value: float) -> bool:
    """Sanity range for a monthly return: ``|v| < 0.5`` (i.e. < 50%).

    A magnitude at or beyond 50% in a single month is almost always a sign/decimal
    extraction error (out of sane range) and should be flagged, not trusted.
    """
    return abs(value) < 0.5
