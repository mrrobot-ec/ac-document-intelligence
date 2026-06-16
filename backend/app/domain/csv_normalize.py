"""Pure CSV-cell/column normalization + validation primitives for the universe slice.
Column-level inference (units, date format): infer,
record the fix, stay honest about ambiguity (the service holds ambiguous datasets
for user review — these functions never guess silently)."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

_MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_EMPTY = {"", "n/a", "na", "nan", "-", "--", "null"}


@dataclass(frozen=True)
class CellParse:
    value: float | None
    fixes: list[str] = field(default_factory=list)
    raw: str = ""


@dataclass(frozen=True)
class UnitGuess:
    unit: str            # decimal | percent | bps
    factor: float        # multiply parsed numbers by this to get decimal returns
    ambiguous: bool


@dataclass(frozen=True)
class DateFormatGuess:
    order: str           # MDY | DMY
    ambiguous: bool


def parse_cell(raw: str) -> CellParse:
    fixes: list[str] = []
    s = raw.strip()
    if s.lower() in _EMPTY:
        return CellParse(value=None, fixes=["empty"], raw=raw)
    m = re.fullmatch(r'="?(.*?)"?', s) if s.startswith("=") else None
    if m:
        s, fixes = m.group(1).strip(), [*fixes, "excel_wrapper"]
    # Strip a trailing "%" BEFORE the paren check so a parenthesised-negative percent like
    # "(1.24)%" still reaches the paren branch (without this order, "(1.24)%" ends in "%" not ")",
    # the paren branch is skipped, and float("(1.24)") fails → silent data loss).
    if s.endswith("%"):
        s, fixes = s[:-1].strip(), [*fixes, "percent_sign"]
    if s.startswith("(") and s.endswith(")"):
        s, fixes = "-" + s[1:-1], [*fixes, "paren_negative"]
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", s):
        s, fixes = s.replace(",", ""), [*fixes, "thousands_separator"]
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d+", s):
        s, fixes = s.replace(".", "").replace(",", "."), [*fixes, "decimal_comma"]
    try:
        v = float(s)
    except ValueError:
        return CellParse(value=None, fixes=[*fixes, "non_numeric"], raw=raw)
    # float() accepts 'inf'/'nan'/'infinity'; a return cell is never non-finite. Reject so it
    # cannot poison the return block: inf overflows Numeric(14,8) (DBAPI 500) and NaN persists
    # silently then corrupts every downstream metric. Treat as non-numeric (→ warning, not data).
    if not math.isfinite(v):
        return CellParse(value=None, fixes=[*fixes, "non_numeric"], raw=raw)
    return CellParse(value=v, fixes=fixes, raw=raw)


_PCT_HEADER = re.compile(r"%|percent|pct", re.IGNORECASE)
_BPS_HEADER = re.compile(r"\bbps\b|basis", re.IGNORECASE)


def detect_unit_scale(values: list[float], *, header: str) -> UnitGuess:
    """Magnitude test on |values| p95: <=1.0 decimal; >1.5 percent; >=200 bps.
    Overlap zone (1.0..1.5] → header text settles it, else ambiguous=True."""
    mags = sorted(abs(v) for v in values if v is not None)
    if not mags:
        return UnitGuess("decimal", 1.0, ambiguous=True)
    p95 = mags[min(len(mags) - 1, int(0.95 * (len(mags) - 1)))]
    if _BPS_HEADER.search(header) or p95 >= 200.0:
        return UnitGuess("bps", 0.0001, ambiguous=False)
    if p95 > 1.5:
        return UnitGuess("percent", 0.01, ambiguous=False)
    if p95 <= 1.0:
        return UnitGuess("decimal", 1.0, ambiguous=False)
    if _PCT_HEADER.search(header):
        return UnitGuess("percent", 0.01, ambiguous=False)
    return UnitGuess("decimal", 1.0, ambiguous=True)


def detect_date_format(values: list[str]) -> DateFormatGuess:
    """Column-level: any first-position token > 12 proves DMY; any second-position
    token > 12 proves MDY; contradictory or no proof → ambiguous."""
    proved_dmy = proved_mdy = False
    for v in values:
        m = re.match(r"\s*(\d{1,2})/(\d{1,2})/\d{2,4}", v)
        if not m:
            continue
        first, second = int(m.group(1)), int(m.group(2))
        if first > 12:
            proved_dmy = True
        if second > 12:
            proved_mdy = True
    if proved_dmy == proved_mdy:          # both proven (contradiction) or neither (no proof)
        return DateFormatGuess("MDY", ambiguous=True)
    return DateFormatGuess("DMY" if proved_dmy else "MDY", ambiguous=False)


def parse_month_header(header: str) -> str | None:
    h = header.strip().lower()
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})", h)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"(\d{1,2})/(\d{4})", h)
    if m and 1 <= int(m.group(1)) <= 12:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"([a-z]+)\.?\s+(\d{4})", h)
    if m and m.group(1) in _MONTH_NAMES:
        return f"{int(m.group(2)):04d}-{_MONTH_NAMES[m.group(1)]:02d}"
    return None


def _iter_months(start: str, end: str) -> list[str]:
    y, mo = int(start[:4]), int(start[5:7])
    ey, emo = int(end[:4]), int(end[5:7])
    out: list[str] = []
    while (y, mo) <= (ey, emo):
        out.append(f"{y:04d}-{mo:02d}")
        mo += 1
        if mo == 13:
            y, mo = y + 1, 1
    return out


def missing_months(months: list[str]) -> list[str]:
    if not months:
        return []
    present = set(months)
    return [m for m in _iter_months(min(months), max(months)) if m not in present]


def duplicate_months(months: list[str]) -> list[str]:
    seen: set[str] = set()
    dupes: list[str] = []
    for m in months:
        if m in seen and m not in dupes:
            dupes.append(m)
        seen.add(m)
    return dupes
