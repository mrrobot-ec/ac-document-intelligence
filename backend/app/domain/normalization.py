"""Fund-name normalization: structure extraction + OpenRefine fingerprint key.

Pipeline: extract the *currency*
token and *share-class* token into fields, strip *legal suffixes*, then compute a
deterministic ``fingerprint`` over the residual base name. Matching (``matching.py``)
runs over fingerprints so case / punctuation / word-order variants collapse, while
``Class A`` stays distinct from ``Class I`` (the share class is pulled into its own
field and never folded into the base).

Pure module: stdlib + ``unicodedata`` only. No I/O, no app.* imports.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Legal-entity suffixes stripped from the base name before fingerprinting. These are
# matched on word boundaries, case-insensitively. Kept as a frozenset for the public
# contract; the compiled regex below is what actually does the stripping.
LEGAL_SUFFIXES: frozenset[str] = frozenset(
    {
        "ltd",
        "l.p.",
        "lp",
        "llc",
        "l.l.c.",
        "inc",
        "corp",
        "co",
        "fund",
        "plc",
        "sicav",
        "icav",
        "sp",
        "segregated portfolio",
        "partners",
        "offshore",
        "master",
    }
)


def _suffix_pattern(suffixes: frozenset[str]) -> re.Pattern[str]:
    """Build one alternation that matches any suffix as a whole token.

    Tokens containing ``.`` (``l.p.``) or whitespace (``segregated portfolio``) are
    escaped; ``\b`` word boundaries are unreliable next to ``.`` so we anchor on
    surrounding whitespace / string ends / punctuation instead via lookarounds.
    """
    # Longest first so "l.l.c." wins over a hypothetical shorter overlap.
    ordered = sorted(suffixes, key=len, reverse=True)
    alts = "|".join(re.escape(s) for s in ordered)
    # (?<![\w.]) / (?![\w.]) keep us from clipping the middle of a word or a
    # dotted token, while still allowing a trailing comma/paren/space to delimit.
    return re.compile(rf"(?<![\w.])(?:{alts})(?![\w.])", re.IGNORECASE)


_SUFFIX_RE = _suffix_pattern(LEGAL_SUFFIXES)

# Currency tokens recognised either bare ("USD") or parenthesised ("(USD)").
_CURRENCIES: tuple[str, ...] = ("USD", "EUR", "GBP", "CHF", "JPY")
_CURRENCY_RE = re.compile(
    rf"\(?\b(?P<cur>{'|'.join(_CURRENCIES)})\b\)?",
    re.IGNORECASE,
)

# Share-class patterns, tried in order. Each exposes a "cls" group with the token.
#   "Class A" / "Cl A" / "Cl. A" / "Series A"  (anywhere, but usually trailing)
#   "(A)"                                        parenthesised single token
#   "— A" / "- A"                                trailing dash + short token
_CLASS_WORD_RE = re.compile(
    r"(?:class|series|cl\.?)\s+(?P<cls>[A-Za-z0-9]{1,4})\b",
    re.IGNORECASE,
)
_CLASS_PAREN_RE = re.compile(r"\((?P<cls>[A-Za-z0-9]{1,4})\)")
_CLASS_DASH_RE = re.compile(r"[‒–—\-]\s*(?P<cls>[A-Za-z0-9]{1,4})\s*$")

# Dash characters used as the "— Class A" separator (figure/en/em/hyphen).
_DASHES = "‒–—-"


@dataclass(frozen=True)
class NormalizedName:
    """Result of :func:`normalize_name`.

    ``base`` is the residue after stripping currency, share class and legal
    suffixes; ``fingerprint`` is the OpenRefine key computed over that base.
    """

    raw: str
    base: str
    share_class: str | None
    currency: str | None
    fingerprint: str


def extract_currency(name: str) -> tuple[str, str | None]:
    """Pull a trailing/embedded currency token out of ``name``.

    Returns ``(rest, currency_upper_or_None)``. Only the first currency match is
    removed; surrounding whitespace is tidied.
    """
    m = _CURRENCY_RE.search(name)
    if m is None:
        return name.strip(), None
    cur = m.group("cur").upper()
    rest = (name[: m.start()] + " " + name[m.end() :]).strip()
    rest = re.sub(r"\s{2,}", " ", rest)
    return rest, cur


def extract_share_class(name: str) -> tuple[str, str | None]:
    """Pull a share-class token out of ``name``.

    Handles ``Class A`` / ``Cl A`` / ``Cl. A`` / ``Series A`` / ``(A)`` and a
    trailing ``— A``. Returns ``(rest, class_token_or_None)`` with the class token
    upper-cased. A trailing separator dash left behind by the removal is trimmed.
    """
    for pattern in (_CLASS_WORD_RE, _CLASS_PAREN_RE, _CLASS_DASH_RE):
        m = pattern.search(name)
        if m is not None:
            cls = m.group("cls").upper()
            rest = name[: m.start()] + " " + name[m.end() :]
            # Drop a now-dangling separator dash (e.g. "X — " -> "X").
            rest = re.sub(rf"[{_DASHES}]\s*$", "", rest.strip())
            rest = re.sub(r"\s{2,}", " ", rest).strip()
            return rest, cls
    return name.strip(), None


def strip_legal_suffixes(name: str) -> str:
    """Remove every legal-entity suffix token, then tidy whitespace/dangling dashes."""
    out = _SUFFIX_RE.sub(" ", name)
    out = re.sub(r"\s{2,}", " ", out).strip()
    # A suffix removal can leave a trailing separator dash ("Atlas Fund —" -> "Atlas").
    out = re.sub(rf"[{_DASHES}]\s*$", "", out).strip()
    return out


def fingerprint(name: str) -> str:
    """OpenRefine fingerprint key.

    Recipe: trim, lower-case, strip punctuation,
    ASCII-fold accents (NFD then drop combining marks), split on whitespace, sort,
    dedupe, join with a single space. Deterministic and order-insensitive.
    """
    text = name.strip().lower()
    # ASCII-fold: decompose then drop combining marks (é -> e).
    text = unicodedata.normalize("NFD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    # Replace any non-alphanumeric (post-fold) with a space, so punctuation splits tokens.
    text = re.sub(r"[^a-z0-9]+", " ", text)
    tokens = text.split()
    unique_sorted = sorted(set(tokens))
    return " ".join(unique_sorted)


def normalize_name(name: str) -> NormalizedName:
    """Full pipeline: currency -> share class -> strip suffixes -> fingerprint.

    Order matters: currency and share-class tokens are removed *before* suffix
    stripping so a ``USD``/``A`` adjacent to a suffix does not interfere, and the
    fingerprint is computed over the final base only.
    """
    rest, currency = extract_currency(name)
    rest, share_class = extract_share_class(rest)
    base = strip_legal_suffixes(rest)
    return NormalizedName(
        raw=name,
        base=base,
        share_class=share_class,
        currency=currency,
        fingerprint=fingerprint(base),
    )
