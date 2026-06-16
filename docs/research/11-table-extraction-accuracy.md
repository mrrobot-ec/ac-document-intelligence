# Returns-Grid Extraction Accuracy Engineering (June 2026)

> **Why this matters (Option A, the highest-stakes extraction):** the monthly returns grid is where extraction wins or dies. This doc upgrades the extraction recipe with documented VLM failure modes, the transcribe-then-extract technique (+8.5pts evidence), arithmetic cross-checks (LAVA prior art), per-cell self-consistency voting, and the exact Claude structured-output limits to design around.

## Key Takeaways — the upgraded extraction recipe

1. **Transcribe-then-extract, dual representation.** Before extracting values, have the model produce (a) a markdown rendering of the table AND (b) a one-line narration of its structure ("rows are years 2021-2025, columns Jan..Dec then YTD; negatives in parentheses; * marks estimates"). TALENT (arXiv 2510.07098) shows this beats direct reading by **+8.55pts** on hard table QA and matches a perfect-OCR upper bound; the narration specifically recovers merged headers and orientation — our transposition risk.
2. **Bake conventions into the prompt explicitly**: parenthetical negatives `(1.24)` = −1.24; strip footnote markers (`1.24*` → 1.24, capture the flag separately); **YTD is its own column, never December**; missing month = null, never 0. All are documented failure categories (MirageTVQA: neighbor-cell picks, transposition, merged headers, sign errors, footnote contamination, missing-vs-zero).
3. **Arithmetic consistency checks as an accuracy lever (LAVA pattern, FinNLP 2025)**: after extraction, verify **YTD ≈ ∏(1+mᵢ)−1** within rounding tolerance per year-row, plus since-inception/cumulative reconciliation and sanity ranges (vol 0–100%, |monthly| < 50%). Output per check: `{calculation, stated, equal: true|false|null}` — `null` when a value is absent (missing-vs-zero discipline). A failed YTD check localizes a single-cell error better than any confidence score. Our synthetic docs are internally consistent by construction, so this check is exact on the eval set.
4. **Self-consistency voting on the grid**: sample the returns-grid extraction 3× (cost ≈ 3 × $0.09 — trivial), majority-vote per cell, **flag disagreements rather than silently picking** — disagreement is a high-precision error signal feeding the review queue. (Quantified support comes from scientific/medical extraction — ~94% accuracy / 0.25% hallucination on 2-model agreement, search-sourced — unverified for finance; frame as "voting + flag".)
5. **One bounded schema per table, never per document.** ExtractBench: output volume is the dominant failure predictor (0% valid on a 369-field schema; 40% of failures are silent empty responses; 100+ element arrays trigger truncation). The returns grid alone ≈ ≤60 rows — fine; keep identity/terms/stats as separate calls.
6. **Claude structured-output hard limits (current docs)**: `minItems` only 0/1; no `minimum`/`maximum`/`minLength`; ≤24 optional params, ≤16 union types; "Schema is too complex" 400 exists → all numeric sanity ranges live in **our** post-parse validator, not the schema. `parsed_output` is null on failure — check `stop_reason` (`max_tokens` → retry with bigger budget; `refusal`); **no SDK auto-retry**, implement one. Prefer `rows: []` + explicit `tablePresent: boolean` over null-overloading.
7. **CSV/HTML email grids: skip the LLM for parsing.** Parse deterministically; use a tiny LLM call only for ambiguous header mapping ("Jan-24"/"M1" → month). LLM-parsing already-structured text adds sign-error/hallucination risk for zero benefit.

## Documented failure modes (checklist for eval fixtures)

| Failure | Source | Fixture to include |
|---|---|---|
| Adjacent-cell ("numeric neighbor") pick | MirageTVQA, fact-ledger paper | dense borderless grid |
| Transposition (years-as-columns variant) | MirageTVQA | one transposed factsheet |
| Merged/spanning headers | MirageTVQA, Nanonets ("Three Months Ended" span miss) | multi-level header doc |
| Parenthesized negatives sign error | MirageTVQA | manager using `(1.24)` convention |
| Footnote marker contamination (`1.24*`) | MirageTVQA | estimate-flagged latest month |
| YTD column mistaken for December | practitioner consensus | partial-year doc (months Jan–May + YTD) |
| Missing month vs zero | MirageTVQA, ExtractBench three-state | fund with a gap month |
| Row truncation on long tables | DataStudios (Claude-specific) | 10-year grid doc |

## Sources

- [MirageTVQA — Lost in Translation and Noise (arXiv 2511.17238)](https://arxiv.org/pdf/2511.17238) — the failure-mode taxonomy for VLMs on real-world tables (per-mode % not extractable; taxonomy verified).
- [TALENT (arXiv 2510.07098)](https://arxiv.org/html/2510.07098) — transcribe-then-extract with markdown + narration: 81.1% vs 73.6% OCR-only / 72.3% narration-only; +8.55pts on ReTabVQA; errors concentrate in computation not retrieval.
- [LAVA — Logic-Aware Validation for Financial Document Auditing (FinNLP 2025)](https://aclanthology.org/2025.finnlp-2.7/) — formalized arithmetic-consistency checking: Symbolic Reasoner + Arithmetic Processor; unconstrained ("YTD = sum of items") and constrained ("rate × hours, 2dp") checks; `equal: null` abstention.
- [ExtractBench (arXiv 2602.12247, KDD '26)](https://arxiv.org/pdf/2602.12247) — output volume kills extraction; empty-response = 40% of failures; bounded arrays.
- [TableBench (AAAI'25, arXiv 2408.09174)](https://arxiv.org/html/2408.09174v1) — numeric-reasoning weakness even for GPT-4-class; don't let the model do arithmetic.
- [Claude docs — Structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs) — zodOutputFormat/parse pattern, schema limits, stop_reason handling, GA status, citations incompatibility (corroborated by [claude-code#19417](https://github.com/anthropics/claude-code/issues/19417)).
- [DataStudios — Can Claude understand tables inside PDFs](https://www.datastudios.org/post/can-claude-understand-tables-inside-pdfs-structured-extraction-and-reliability) — Claude-specific: column drift, row truncation, merged headers; schema-first + one-table-at-a-time + two-pass verify.
- [Nanonets — Table extraction using LLMs](https://nanonets.com/blog/table-extraction-using-llms-unlocking-structured-data-from-documents/) — markdown intermediate endorsement; spanning-header miss example; cell-invention warning.
- [Forgent — Lessons from an LLM extraction MVP](https://forgent.medium.com/beyond-the-hype-lessons-learned-from-building-an-llm-based-extraction-mvp-a969d4ac0fcf) — repeat-eval methodology (n=5/10/50), few-shot +5% recall.
- Multi-model consensus extraction (bioRxiv 10.64898/2026.02.17.706322, medRxiv 2025.04.22.25326217 — search-sourced, 403 on fetch) — indicative per-cell voting numbers; [Kinde fan-out primer](https://www.kinde.com/learn/ai-for-software-engineering/workflows/llm-fan-out-101-self-consistency-consensus-and-voting-patterns/) — voting mechanics/cost.
