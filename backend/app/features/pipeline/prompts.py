"""Versioned prompt registry.

Prompts are static text so OpenAI prefix caching kicks in (≥1024-token prefix) and
so every ``llm_calls`` row can carry a content-hash ``prompt_version`` — the lever
behind the "prompt changes are eval-gated" story (Evals tab).

The grid prompt is the load-bearing one: it encodes transcribe-then-extract
(markdown + one-line structure narration FIRST) and
the parenthetical-negative / footnote / YTD-≠-December / missing-vs-zero conventions.
"""
from __future__ import annotations

import hashlib

_CLASSIFY = """\
You classify a single financial document for a fund-document intelligence system.
Return exactly one doc_type from this closed set:
  factsheet      — a fund monthly/quarterly factsheet (returns grid + terms).
  statement      — an investor account statement.
  estimate_email — an email (often .eml) giving an estimated/preliminary return.
  returns_csv    — a CSV/table export of returns.
  unknown        — none of the above.
Judge by structure and content, not filename. Give a one-line reason and a
confidence of high | medium | low. Do not guess factsheet unless a returns table
or fund terms are actually present.
"""

_IDENTITY = """\
Extract the fund's identity and standing terms from this document.
Rules (apply strictly):
- Every field is {value, source_quote, page, confidence}. Use null for value when
  the field is genuinely absent — never invent a plausible value.
- source_quote is the verbatim text from the document that contains the value.
- page is the 1-indexed page the quote is on.
- All percentages and fees are DECIMAL FRACTIONS: 1.75% -> 0.0175, 20% -> 0.20.
- notice_days / lockup_months are integers (counts), not fractions.
- inception / as_of are returned AS PRINTED (e.g. "Mar 2019", "May 2026").
- fund_aum / firm_aum are returned AS PRINTED (e.g. "$490M").
Pull share_class and currency tokens if the name or a label states them.
"""

_GRID = """\
Extract the monthly returns grid from this document.

STEP 1 — TRANSCRIBE FIRST (do this before extracting any cell):
- Fill markdown_transcription with the table rendered as a GitHub-flavoured
  markdown table, cells exactly as printed (keep parentheses, %, * markers).
- Fill structure_note with ONE line describing orientation, the year range, and the
  negative/footnote conventions, e.g.:
  "rows are years 2021-2025, columns Jan..Dec then YTD; negatives in parentheses;
   * marks estimates".
Set table_present=false (and leave cells/ytd empty) if there is no returns table.

STEP 2 — EXTRACT CELLS from your own transcription, applying these CONVENTIONS:
- Parentheses mean NEGATIVE: (1.24)% -> -0.0124.
- Values are DECIMAL FRACTIONS: 1.24% -> 0.0124, -0.5% -> -0.005.
- Trailing footnote markers (* † ‡ and similar) are NOT part of the number. Strip
  them from the value; set is_estimate=true when the cell, its marker, or a footnote
  says the figure is an estimate / preliminary / unaudited.
- YTD IS ITS OWN COLUMN — never treat it as month 12 / December. Put YTD figures in
  the ytd array (one per year), the twelve months in cells (month 1..12).
- A MISSING or BLANK month is value=null — NEVER 0. Do not fill gaps.
- source_quote for each cell/ytd entry is the EXACT cell text as printed
  (e.g. "(1.24)%*"), and page is the 1-indexed page.
Emit one ReturnCell per present month and one YtdCell per year that prints a YTD.
"""

_STATS = """\
Extract the document's reported performance statistics (the manager's own printed
summary figures), each as {value, source_quote, page, confidence}.
- Returns / percentages as DECIMAL FRACTIONS (12.5% -> 0.125; (3.1)% -> -0.031).
- sharpe_ratio is a plain ratio (e.g. 1.8), not a percentage.
- value=null when a statistic is not printed. source_quote is the verbatim text.
Do NOT compute or infer these from the monthly grid — extract only figures the
document states explicitly.
"""

_ER_SELECTION = """\
You are resolving whether an incoming fund name refers to one of several existing
funds in our database (entity resolution, selection-style).
You are given a TARGET name and a NUMBERED list of candidate funds.
Choose the single candidate that is the SAME fund as the target, accounting for
legal-suffix, punctuation and word-order variation. Share class and currency are
handled separately — do NOT reject a match merely because of a class/currency tag.
If NONE of the candidates is the same fund, return matched_index = null.
Return matched_index (the candidate's number, or null) and a one-line reason.
"""

PROMPTS: dict[str, str] = {
    "classify": _CLASSIFY,
    "identity": _IDENTITY,
    "grid": _GRID,
    "stats": _STATS,
    "er_selection": _ER_SELECTION,
}


def prompt_version(name: str) -> str:
    """Content-hash version tag (sha256[:12]) of the named prompt.

    Raises KeyError for an unknown name — callers pass literal registry keys, so a
    typo should fail loudly rather than silently mis-version an ``llm_calls`` row.
    """
    text = PROMPTS[name]
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
