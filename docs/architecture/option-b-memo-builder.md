# Option B — Allocator Memo Builder: Architecture & Design

> **⚠️ Stack bindings superseded (2026-06-11):** this doc predates the FastAPI/Python pivot and the OpenAI-only decision (TS metrics/Vitest/Papa Parse/Opus/Haiku are stale). See the current design spec for the validated, build-ready bindings; the thesis, verifier semantics, scoring, and memo skeleton described here still apply.

> Upload a messy fund-universe CSV → normalize & validate → pull live benchmark data (FRED + Yahoo best-effort) → compute allocator-grade metrics → screen against a mandate → LLM produces a ranked shortlist + 1–2 page IC memo — **where every claim links back to a computed metric or a source field, verifiable claim-by-claim in an audit view.**

## 0. The thesis

**The LLM never computes a number; it narrates a fact ledger.** All metrics are computed deterministically in TypeScript (golden-tested against `empyrical-reloaded`), registered as facts with stable IDs, and the memo is generated as structured claims that must reference those IDs. A fail-closed verifier then checks every number in the memo against its referenced fact ("no naked numbers" — the Proof-Carrying-Numbers pattern). The audit view makes the memo defendable the way an IC actually needs: click any claim → see the metric, its formula, its inputs, or the exact CSV cell.

## 1. System overview

```
 CSV upload(s)            Mandate form
 (funds, returns)         (liquidity, target vol, maxDD,
      │                    strategy in/exclusions, min track)
      ▼                          │
┌─────────────────────────┐      │
│ INGEST                  │      │
│ • LLM header mapping    │      │       ┌──────────────────────────┐
│   (Haiku: col→canonical)│      │       │ BENCHMARKS               │
│ • parse + normalize     │      │       │ FRED: DGS3MO rf, SP500   │
│ • validation report     │      │       │ Yahoo (best-effort):     │
│   (issues w/ severity,  │      │       │  ^SP500TR, AGG adjclose  │
│    user confirms fixes) │      │       │ fallback: committed JSON │
└──────────┬──────────────┘      │       └──────────┬───────────────┘
           ▼                     ▼                  ▼
┌────────────────────────────────────────────────────────────────────┐
│ METRICS ENGINE (deterministic TS, golden-tested vs empyrical)      │
│ per fund: CAGR, vol, Sharpe, Sortino, maxDD(+dates), Calmar,       │
│ corr/beta/alpha vs benchmark, TE/IR — on common window, n shown    │
│  → every output registered as fact {id, fund, metric, window,      │
│     value, inputs, convention_note}                                │
└──────────┬─────────────────────────────────────────────────────────┘
           ▼
┌────────────────────┐   ┌──────────────────────────────────────────┐
│ SCREEN (code, not  │   │ LLM LAYER (Opus 4.8, adaptive thinking)  │
│ LLM): hard mandate │──▶│ 1. rank shortlist {fund, score, rationale│
│ filters, pass/fail │   │    [fact_ids]}  (structured output)      │
│ + reasons per fund │   │ 2. memo blocks {section, text, claims:   │
└────────────────────┘   │    [{claim_text, refs:[fact|field|bench]}]│
                         └──────────┬───────────────────────────────┘
                                    ▼
                  ┌─────────────────────────────────────────┐
                  │ VERIFIER (fail-closed, deterministic)   │
                  │ refs exist? numbers in text match       │
                  │ referenced fact (tolerance)? →          │
                  │ verified | mismatch | unverified badges │
                  └──────────┬──────────────────────────────┘
                             ▼
            Memo view (chips) ⇄ Audit view (claim-by-claim table)
```

## 2. Key design decisions

### D1. Ingestion: LLM-assisted mapping, code-enforced validation
- Accept one wide CSV or split funds/returns CSVs, parsed with **Papa Parse** (browser-streaming standard) + a post-parse normalization pass for Excel artifacts (`="0123"` wrappers, thousands separators, decimal commas). **Haiku** maps arbitrary headers to the canonical schema (`"Perf Fee %"` → `incentive_fee_pct`) via structured output with the header list + 5 sample rows; user confirms in a `react-spreadsheet-import`-style mapping pane (auto-suggest + sample values per column). Prior art for the LLM-mapping pattern: `importcsv`.
- **Dates**: ordered `date-fns` parse-attempt list; **MM/DD vs DD/MM resolved at the column level** (any first-position value >12 proves the format; truly ambiguous → ask the user with both interpretations shown). **% vs decimal vs bps**: column-level magnitude test (`max|x| ≤ ~1.5` → decimal; p95 in 1-60 → percent; hundreds → bps; header text tiebreaker) → infer, show the guess both ways, let the user flip.
- Deterministic validators then produce a **validation report**: missing months (per fund, listed), date inconsistencies, unit conversions, duplicate funds (→ ER review), non-numeric cells, track < 12 months (no annualization). Severity tiers per dbt convention (`blocker | fix_applied | warning`), a "failures only" filter (Great Expectations pattern), and partial-import ("proceed with warnings", blockers block).
- **Differentiator the prior art lacks: fix-applied transparency** — a per-rule changelog ("converted 24 values from % to decimal", "parsed 1,203 dates as MM/DD/YYYY") visible in the report. It's the ingestion-side expression of the audit-trail thesis, and the requirements list "normalize and validate" first — show it off.

### D2. Benchmarks: FRED primary, Yahoo best-effort, committed fallback
Verified June-2026 benchmark sourcing: FRED free key → `DGS3MO` (rf, monthly-aggregated, converted `(1+y/100)^(1/12)−1`) + `SP500` (price, eop monthly, honestly labeled); `yahoo-finance2` server-side for `^SP500TR`/`AGG` adjusted close (total return) in try/catch; `fixtures/benchmarks-snapshot.json` committed as the always-works fallback, with a UI banner showing which source is live. Strategy→benchmark mapping from the domain primer (HFRI named in the methodology note as the production choice, not shipped — licensing).

### D3. Metrics engine: deterministic TS, conventions pinned, golden-tested
Implements exactly the pinned quant-metric conventions (geometric CAGR, σ·√12 with ddof=1, Sharpe = mean(excess)/σ(excess)·√12 on monthly excess, all-N downside deviation, wealth-index maxDD with peak/trough/recovery dates, full-period Calmar labeled as such, corr/beta/alpha on the inner-joined common window with `n_months` attached to every pairwise stat; suppress benchmark-relative stats when n < 12, flag when n < 36).
- `scripts/gen-fixtures.py` (empyrical-reloaded) → `fixtures/metrics-golden.json` → Vitest asserts TS matches to 1e-9. **The golden tests are the proof the quant is right — lead with them in the README.**
- Every computed value is registered: `facts(id, fund_id, metric, window_start, window_end, n_months, value, inputs_json, convention_note)`. Convention notes render as footnotes in metric cards ("Sharpe: monthly excess over 3M T-bill (FRED DGS3MO), annualized ×√12; sample stdev").

### D4. Screening & scoring: code, not LLM
Mandate form → **hard filters** in SQL/TS (effective liquidity ≤ mandate, vol within band, maxDD within tolerance, strategy in/exclusions, min track record). Output: pass/fail + reasons per fund. Then a **deterministic scoring layer** over eligible funds:
- **Liquidity quantified as effective days-to-cash**, not stated frequency: notice + time-to-next-redemption + gate-induced delay, degraded by lockup; bucketed per the CFA scale (<1wk / <1qtr / <1yr / >1yr). The worked case to demo: quarterly + 90-day notice + 25% gate → ~4 gated quarters → semi-liquid → **fails a "quarterly liquidity" mandate** despite the factsheet saying "quarterly."
- **Performance score = peer z-scores on the common overlapping window** (CAGR, vol, Sharpe, maxDD, % positive months), blended with explicit weights shown in the UI; structural precedent cited: Morningstar Medalist's published pillar weights (45/45/10) — the only fully-disclosed scheme (Mercer/Albourne internals aren't public; don't invent them).
- **Red-flag deductions, each transparent**: short track (<36m → suppress/flag benchmark-relative stats + haircut), AUM out of strategy range (U-shaped penalty; capacity is a documented red flag), drawdown outside strategy peer norms, and the showpiece: **return-smoothing flag** — lag-1 autocorrelation of monthly returns > ~0.3 (illiquid-style smoothing runs 30-50%; it can overstate Sharpe by up to 65% per Lo 2002) → flag + show a smoothing-adjusted Sharpe. This catches the "too good to be true" fixture fund in the demo.

### D5. LLM rationale: structured, fact-referenced — the LLM never re-ranks
Opus 4.8, `thinking: {type: "adaptive"}`, structured output: `{ shortlist: [{fund_id, rank, score_0_100, rationale, supporting_fact_ids[], risks[], risk_fact_ids[]}], excluded_notable: [...] }`. **Rank and scores come from D4's deterministic layer; the LLM explains them** — LLM re-ranking is rejected on documented position-bias evidence (listwise under-promotes late items; pairwise favors the first). It may *propose* a qualitative override (from the CSV notes) with an explicit logged justification, surfaced to the user, never silently applied. Input = the fact ledger (JSON) + mandate + notes — **never raw return series** (the model doesn't need 300 numbers to mis-add). Rationales referencing nonexistent facts → rejected, retried once with the error.

### D6. Memo generation: claims with refs, then fail-closed verification
- **Outline-first, section-by-section, the same fact table injected into every section call** (WritingPath evidence: plan→expand beats one-shot; per-section calls + shared facts prevent cross-section numeric drift). Structured output per section: `{ title, blocks: [{ text, claims: [{ claim_text, refs: [{type: fact|field|benchmark, id}] }] }] }`.
- **Skeleton and voice calibrated on the real SFERS/NEPC packet**: header block → templated recommendation sentence ("Staff recommends an investment of up to $X in [Fund], a [strategy] focused on [universe]...") → exec summary (Description / Performance bullets / Key Rationale / Key Risks) → key terms table → performance vs benchmark (net-of-fees, n_months, the "$1,000 invested would be worth..." line) → **Risks and Mitigating Factors** (each risk paired with mitigant + trip-wire — never a bare list) → fees & effective liquidity vs mandate → recommendation restated + exit criteria. Real disclaimer block appended (past-performance, data-source, net-of-fees footnotes stating which class/index is gross vs net). Generated streaming for the demo.
- **Verifier (deterministic):** for each claim — (1) all refs resolve; (2) extract numeric tokens from `claim_text`, normalize (%, ×, $, bps, "12.3%" vs 0.123), match each against the referenced facts within rounding tolerance (|Δ| ≤ half-unit of stated precision); (3) status = `verified` (all numbers bound) | `mismatch` (number contradicts ref) | `unverified` (number with no ref — naked). Claims render with status badges; mismatches/naked numbers are *visually loud*. One automatic regeneration pass for failed claims with the verifier errors in-prompt; whatever still fails ships flagged — **fail-closed honesty is the feature, not a bug to hide**.
- Qualitative claims (no numbers) carrying a `field` ref to the CSV's notes column are marked `sourced`; with no ref at all → `opinion` badge (allowed in rationale sections, never in performance sections).

### D7. Audit view (the deliverable called for by name)
Two-pane: memo left with claim chips (`[F12]`, `[CSV r4:fee]`, `[BM SP500TR 2021-2025]`); right pane on click: 
- **fact** → metric card: value, formula, convention note, window, n_months, inputs (link to the underlying monthly rows), benchmark source badge (live FRED / live Yahoo / snapshot)
- **field** → CSV cell: file, row, column, raw string as uploaded (pre-normalization) + normalized value
- **benchmark** → series, period, source, fetch timestamp
Plus an "All claims" table view: claim / section / refs / status — sortable by status so a reviewer can audit the memo in 60 seconds. Export memo to PDF/markdown with footnotes appendix.

## 3. Data model (DDL sketch)

```sql
datasets(id, name, uploaded_at, mapping_json, validation_report_json)
funds(id, dataset_id→, name, strategy, liquidity_terms jsonb, fee_terms jsonb,
      qualitative_notes, source_row int)
fund_returns(id, fund_id→, month date, return_decimal numeric, raw_value text,
             source_row int, source_col text, issues text[])
benchmarks(id, series text, source fred|yahoo|snapshot, fetched_at)
benchmark_returns(benchmark_id→, month date, return_decimal)
facts(id, fund_id→, metric text, window_start, window_end, n_months,
      value numeric, inputs jsonb, convention_note text, benchmark_id→ null)
mandates(id, dataset_id→, params jsonb)
screenings(id, mandate_id→, fund_id→, passed bool, reasons jsonb)
memos(id, mandate_id→, model, generated_at, sections jsonb)
claims(id, memo_id→, section, block_idx, claim_text,
       status verified|mismatch|unverified|sourced|opinion, verifier_detail jsonb)
claim_refs(claim_id→, ref_type fact|field|benchmark, fact_id→ null,
           fund_return_id→ null, fund_id→ null, field_key text null, benchmark_id→ null)
```

## 4. UI (5 screens)

1. **Upload & mapping** — drop CSVs, confirm Haiku's column mapping (sample values per column), unit/date-format confirmations.
2. **Validation report** — severity-grouped issues, failures-only filter, **fix-applied changelog**, per-fund completeness bar, proceed-with-warnings gate.
3. **Universe dashboard** — metrics table (sortable, common-window toggle, smoothing flags), fund drill-in: cumulative growth-of-$1,000 + drawdown area (**Recharts v3**) and a year×month returns heatmap (**ECharts** — the one mainstream lib with native calendar/matrix heatmaps).
4. **Mandate & shortlist** — constraint form → pass/fail matrix with reasons (incl. effective-liquidity calc shown) → scored ranking with rationale chips.
5. **Memo & audit** — streamed memo with claim chips; audit pane; all-claims table sortable by verification status; export via **@react-pdf/renderer** (or markdown emit).

## 5. Testing & evaluation

- **Golden metric tests** (vs empyrical-reloaded fixtures) — the headline.
- Verifier unit tests: synthetic claims with deliberate mismatches/naked numbers → correct statuses.
- Validation-report tests on the dirty sample CSV (each injected flaw caught).
- One e2e happy path (upload → memo) with a seeded dataset.
- README reports: golden-test pass count, % of memo claims auto-verified on the sample run.

## 6. Build order (target ~5 focused days)

| Milestone | Scope | Done when |
|---|---|---|
| M1 (day 1) | Scaffold, schema, sample-universe generator (incl. dirty data), fixtures script | `pnpm seed` loads 25 funds; golden fixtures committed |
| M2 (day 1–2) | Ingest: mapping (Haiku) + validation report UI | Dirty CSV → every injected issue surfaced |
| M3 (day 2) | Benchmarks (FRED + Yahoo + fallback) + metrics engine + golden tests green | Dashboard shows correct metrics vs benchmark |
| M4 (day 3) | Mandate form + screening + LLM ranking | Shortlist with fact-referenced rationales |
| M5 (day 4) | Memo generation + verifier + audit view | Click any claim → evidence; statuses correct |
| M6 (day 5) | Export, README, deploy, demo | Live URL; verification stats in README |

**Cut lines (in order):** PDF export (keep markdown) → drawdown charts (keep table) → peer-correlation matrix (keep benchmark-relative only) → fund drill-in screen. **Never cut:** golden metric tests, the verifier, the audit view — they ARE the project.

## 7. Risks & mitigations

| Risk | Mitigation |
|---|---|
| A metric convention is "wrong" to a professional eye | Conventions pinned to empyrical-reloaded + footnoted on every metric card + assumptions page; reviewers can disagree with a *documented choice*, not catch an error |
| Yahoo 429s during review | Committed snapshot fallback + source badge; FRED path needs only the free key |
| Memo reads generic | IC-memo spine from domain primer; section titles as claims; risks with trip-wires; "opinion" badges keep the model honest about what's judgment |
| Verifier false-positives on rounding ("about 12%") | Tolerance = half-unit of stated precision; "approximately" qualifiers widen tolerance ×2; tested |
| Scope blowout (this option has many stages) | Stages are sequential and independently demoable; cut lines defined above |
