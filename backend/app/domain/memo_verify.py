"""Fail-closed memo claim verifier — "no naked numbers" (PCN, arXiv 2509.06902).

The memo's LLM narrates a fact ledger; it never computes. This module is the deterministic
gate on the way out: every numeric token in a claim must *bind* to a referenced fact under a
half-unit-of-stated-precision match policy, or the claim is flagged. Unmatched numbers default
to ``unverified`` (fail-closed); opinions are allowed in narrative sections but banned in the
performance section.

Builds on ``app.domain.verification`` primitives (``parse_percent_token``) for the percent/
parenthesised-negative parsing, and extends them locally with the richer token grammar a memo
needs ($-amounts, bps, multipliers, year/month exclusion) — that module is golden and untouched.

Numeric duality: a fact stored as a decimal fraction (0.123) and a fact stored "raw" (12.3) are
both acceptable readings of "12.3%", and a bare "1.2" reads as either 1.2 (a Sharpe) or 0.012
(a 1.2% return) — a token binds if *any* ref matches *any* of its readings.

Accepted limitations (fail-closed, by design):
  * A scale suffix (``m``/``bn``/``k``) is only honoured *inside* a ``$``-amount. A bare "3M"
    (as in "3M T-bill" or "6M Libor") extracts the integer ``3`` as a naked number, so such a
    claim flags ``unverified`` unless a ref of plausible scale is present. We do NOT special-case
    a sign-less "3M" as $3,000,000 because that would mis-read a benchmark tenor as a dollar
    figure; flagging the naked number is the safer (fail-closed) outcome.
  * A typographic MINUS SIGN (U+2212) immediately before a digit is normalised to ASCII "-" so a
    correct negative (e.g. "−5.6%") keeps its sign; em/en dashes used as prose punctuation or as
    a numeric range separator are left untouched.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# Reuse the golden percent parser for sign/paren/footnote handling, then layer the memo grammar.
from app.domain.verification import parse_percent_token

# Qualifiers that, within this many chars *before* a token, double its tolerance.
_QUALIFIERS = ("approximately", "about", "roughly", "around", "circa", "~")
_QUALIFIER_WINDOW = 25

# Years (1900–2100 inclusive) and "YYYY-MM" months are dates, not numeric claims — excluded.
_YEAR_MIN, _YEAR_MAX = 1900, 2100
_MONTH_RE = re.compile(r"\b(19|20)\d{2}-(0[1-9]|1[0-2])\b")

# A claim "binds" a token to a ref under tolerance; "plausible scale" (mismatch vs unverified)
# is matching within a 10× factor of *some* ref reading.
_SCALE_FACTOR = 10.0


@dataclass(frozen=True)
class ResolvedRef:
    """A ref the service has already resolved; the domain only judges, never resolves.

    ``numeric_value`` carries a fact value or a numeric field (a fee, a notice period); it is
    ``None`` for text fields (qualitative notes) and benchmarks (which contribute no number).
    """

    ref_type: str  # fact | field | benchmark
    numeric_value: float | None
    text_value: str | None


@dataclass(frozen=True)
class Verdict:
    status: str  # verified | mismatch | unverified | sourced | opinion
    detail: dict[str, Any]  # {numbers: [{token, matched_ref_idx|None, within_tol}], reason}


@dataclass(frozen=True)
class _Reading:
    """One numeric interpretation of a token: its value and the tolerance at that scale."""

    value: float
    tol: float


@dataclass(frozen=True)
class _Token:
    text: str  # the raw matched substring (for the audit detail)
    readings: tuple[_Reading, ...]  # candidate (value, tol) pairs; bind if ANY matches a ref


# ── token grammar ─────────────────────────────────────────────────────────────
# Ordered: $-amounts (with optional scale suffix), bps, multipliers, percents, then bare numbers.
# Each alternative is named so the extractor can pick the right reading set.
_TOKEN_RE = re.compile(
    r"""
    (?P<dollar>\$\s*-?\d[\d,]*(?:\.\d+)?\s*(?:mm|bn|bln|m|b|k)?)   # $1,234 / $28,000mm
  | (?P<bps>-?\d[\d,]*(?:\.\d+)?\s*bps)                            # 120bps
  | (?P<mult>-?\d[\d,]*(?:\.\d+)?\s*[×x])                          # 2.1× / 2.1x
  | (?P<paren_pct>\(\d[\d,]*(?:\.\d+)?\)\s*%)                      # (18.5)% accounting-negative
  | (?P<pct>-?\d[\d,]*(?:\.\d+)?\s*%)                              # 12.3%
  | (?P<paren_num>\(\d[\d,]*(?:\.\d+)?\))                          # (18.5) bare accounting-negative
  | (?P<num>-?\d[\d,]*(?:\.\d+)?)                                  # bare decimal / integer
    """,
    re.VERBOSE,
)


def _decimals(num_str: str) -> int:
    """Count fractional digits in a cleaned numeric string ('12.30' → 2, '45' → 0)."""
    if "." not in num_str:
        return 0
    return len(num_str.split(".", 1)[1])


def _half_unit(num_str: str) -> float:
    """Half-unit of the stated precision: '12.3' → 0.05, '0.91' → 0.005, '45' → 0.5."""
    return float(0.5 * 10 ** (-_decimals(num_str)))


def _clean_number(raw: str) -> str:
    """Strip $, commas, ×/x, %, bps and scale-label suffixes → a bare numeric string.

    A '$28,000mm' is the figure 28,000 labelled in millions — the *token* is 28000, not a
    multiplied value. So suffixes are stripped, never multiplied.
    """
    s = raw.strip().lower()
    s = s.replace("$", "").replace(",", "").replace("%", "")
    s = s.replace("(", "").replace(")", "")  # accounting parens (sign handled by the caller)
    s = s.replace("×", "").replace("x", "")
    s = re.sub(r"(bps|mm|bn|bln)$", "", s)
    s = re.sub(r"[kmb]$", "", s)
    return s.strip()


def _is_excluded_integer(num_str: str) -> bool:
    """A year-like integer (1900–2100) is a date, not a numeric claim."""
    if _decimals(num_str) != 0:
        return False
    try:
        value = int(num_str)
    except ValueError:  # pragma: no cover - regex guarantees an int here
        return False
    return _YEAR_MIN <= value <= _YEAR_MAX


def _qualified(claim: str, start: int) -> bool:
    """True iff a widening qualifier appears within the 25 chars before ``start``."""
    window = claim[max(0, start - _QUALIFIER_WINDOW) : start].lower()
    return any(q in window for q in _QUALIFIERS)


def _readings_for(match: re.Match[str], claim: str) -> tuple[_Reading, ...] | None:
    """Build the candidate readings for one matched token (None → token is excluded)."""
    raw = match.group(0)
    kind = match.lastgroup
    num_str = _clean_number(raw)
    if num_str in ("", "-", "+"):  # pragma: no cover - regex guarantees ≥1 digit; defensive
        return None
    base_tol = _half_unit(num_str)
    if _qualified(claim, match.start()):
        base_tol *= 2.0

    if kind == "dollar":
        return (_Reading(float(num_str), base_tol),)
    if kind == "bps":
        # 120bps → 0.012 decimal; half-unit of "120" is 0.5bps = 0.00005 decimal
        return (_Reading(float(num_str) / 1e4, base_tol / 1e4),)
    if kind == "mult":
        return (_Reading(float(num_str), base_tol),)
    if kind in ("pct", "paren_pct"):
        # percent → decimal (÷100, tol÷100) AND raw (value as-printed, tol as-printed).
        # parse_percent_token handles both the "12.3%" and the accounting "(18.5)%" forms, so the
        # raw token is passed straight through for either kind.
        decimal = parse_percent_token(raw)
        if decimal is None:  # pragma: no cover - regex guarantees a parseable percent
            return None
        raw_value = decimal * 100.0
        return (_Reading(decimal, base_tol / 100.0), _Reading(raw_value, base_tol))
    if kind == "paren_num":
        # A parenthesised bare number is an accounting-negative (mirrors paren_pct, but with no
        # `%`): (18.5) → -18.5. It reads as the negative value OR a negative percent (÷100), so a
        # correct negative fact written without a `%` is not false-flagged.
        value = -float(num_str)
        return (_Reading(value, base_tol), _Reading(value / 100.0, base_tol / 100.0))
    # bare number: a year/month is excluded; else it reads as itself OR as a percent (÷100)
    if _is_excluded_integer(num_str):
        return None
    value = float(num_str)
    return (_Reading(value, base_tol), _Reading(value / 100.0, base_tol / 100.0))


#: A unicode MINUS SIGN (U+2212) directly before a number reads as an ASCII "-" sign. The token
#: grammar and ``parse_percent_token`` only know the ASCII hyphen, so a typographic minus (common
#: in LLM/PDF output: "−5.6%") would otherwise drop the sign and falsely flag a correct negative.
#: We rewrite ONLY a U+2212 that is immediately followed by a digit — em/en dashes used as prose
#: punctuation or numeric ranges are left untouched so they never invent a spurious negative.
_UNICODE_MINUS_RE = re.compile("−(?=\\d)")


def _extract_tokens(claim: str) -> list[_Token]:
    """Every bindable numeric token in the claim, year/month tokens removed."""
    # Normalise a typographic minus directly before a digit to ASCII so a negative keeps its sign.
    claim = _UNICODE_MINUS_RE.sub("-", claim)
    # Blank out YYYY-MM month spans first so the bare-number rule never sees their digits.
    masked = _MONTH_RE.sub(lambda m: " " * len(m.group(0)), claim)
    tokens: list[_Token] = []
    for match in _TOKEN_RE.finditer(masked):
        readings = _readings_for(match, masked)
        if readings is not None:
            tokens.append(_Token(text=match.group(0).strip(), readings=readings))
    return tokens


# ── matching ──────────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class _TokenOutcome:
    token: str
    matched_ref_idx: int | None  # the ref this token bound to, or None
    within_tol: bool             # True only when bound inside tolerance
    plausible: bool              # a ref of plausible scale exists (within 10×) → mismatch-worthy


def _match_token(token: _Token, refs: list[ResolvedRef]) -> _TokenOutcome:
    numeric_refs = [(i, r.numeric_value) for i, r in enumerate(refs) if r.numeric_value is not None]
    plausible = False
    for reading in token.readings:
        for idx, ref_value in numeric_refs:
            if abs(ref_value - reading.value) <= reading.tol:
                return _TokenOutcome(token.text, idx, within_tol=True, plausible=True)
            if _within_scale(reading.value, ref_value):
                plausible = True
    return _TokenOutcome(token.text, None, within_tol=False, plausible=plausible)


def _within_scale(a: float, b: float) -> bool:
    """True iff ``b`` is within 10× of ``a`` (either direction) — 'plausible scale'."""
    if a == 0.0 or b == 0.0:
        return a == b
    ratio = abs(a / b)
    return 1.0 / _SCALE_FACTOR <= ratio <= _SCALE_FACTOR


# ── verdict ───────────────────────────────────────────────────────────────────
def verify_claim(claim_text: str, refs: list[ResolvedRef], *, section_kind: str) -> Verdict:
    """Judge one claim against its resolved refs (fail-closed).

    * every numeric token binds a ref within tolerance → ``verified``
    * a token misses tolerance but a plausible-scale ref exists (within 10×) → ``mismatch``
    * a token binds nothing of plausible scale → ``unverified`` (naked number)
    * no numeric tokens, ≥1 ``field`` ref → ``sourced``
    * no numeric tokens, no field ref → ``opinion`` (but performance sections ban opinions →
      ``unverified``)
    """
    tokens = _extract_tokens(claim_text)
    outcomes = [_match_token(t, refs) for t in tokens]
    numbers = [
        {"token": o.token, "matched_ref_idx": o.matched_ref_idx, "within_tol": o.within_tol}
        for o in outcomes
    ]

    if not outcomes:
        return _no_number_verdict(refs, section_kind, numbers)

    if all(o.within_tol for o in outcomes):
        return Verdict("verified", {"numbers": numbers, "reason": "all numeric tokens bound"})

    # at least one token failed to bind: mismatch if any failure is plausible-scale, else unverified
    if any(o.plausible and not o.within_tol for o in outcomes):
        return Verdict(
            "mismatch",
            {"numbers": numbers, "reason": "a numeric token is outside the stated-precision tolerance"},
        )
    return Verdict(
        "unverified",
        {"numbers": numbers, "reason": "a numeric token matched no referenced fact (naked number)"},
    )


def _no_number_verdict(
    refs: list[ResolvedRef], section_kind: str, numbers: list[dict[str, Any]]
) -> Verdict:
    if any(r.ref_type == "field" for r in refs):
        return Verdict("sourced", {"numbers": numbers, "reason": "no numbers; backed by a source field"})
    if section_kind == "performance":
        # opinions are banned in performance sections → fail closed.
        return Verdict(
            "unverified",
            {"numbers": numbers, "reason": "opinion not allowed in the performance section"},
        )
    return Verdict("opinion", {"numbers": numbers, "reason": "qualitative claim, no numeric content"})
