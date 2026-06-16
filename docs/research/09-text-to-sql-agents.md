# Text-to-SQL Agent Engineering — Small-Schema Recipe (June 2026)

> **Why this matters (Option A, "Ask" feature):** the NL query agent must be *right*, not just plausible. The evidence is unusually clear on what moves accuracy at this scale: enriched schema context, execution feedback, and verified few-shot exemplars — not bigger models or retrieval.

## Key Takeaways — the recipe

- **Whole schema in the prompt, heavily enriched.** Retrieval/schema-linking is for thousand-table warehouses, not 6 tables. What moves accuracy: per-column descriptions, business definitions, and **explicit enum value lists** ("strategy ∈ {'Equity Long/Short','Global Macro',...}") + 1–3 sample values per column. Measured gains: Microsoft ISE saw 66.7%→80.8% (Claude Sonnet) from metadata+domain hints; Lloyds 80%→86.1% from synonyms/examples alone — "bigger than swapping to a newer LLM."
- **Agentic, not single-shot — and let it RUN queries.** ISE: removing the model's ability to execute and inspect results collapsed accuracy to 38.5%. Loop: generate → `EXPLAIN` (cheap validation) → execute → show rows (not just errors) → revise. **Cap retries at 2-3** (RetrySQL bounds self-correction upside at ~4pp).
- **Show the agent results, not just errors** — errors fix syntax; seeing rows is what catches *semantic* wrongness (wrong filter, wrong aggregation).
- **Hand-curate 5–15 verified question→SQL exemplars** covering the archetypes (best/worst-of-period, YTD, compare-by-strategy, latest-vs-all-time) and inject statically. "Verified examples matter more than clever retrieval."
- **Defense-in-depth guardrails** (prompt-only is not a guardrail): (1) **read-only Postgres role** — the real backstop; (2) `statement_timeout`; (3) single-statement + SELECT-only enforcement via **`node-sql-parser`** (v5.4.0, Jan 2026, Postgres support, AST `type` + `tableList()`/`whiteListCheck()`); (4) AST-based LIMIT injection; (5) log every generated query.
- **Answer-from-rows-only**: constrain the final answer step to the returned result set; return structured answer + row citations; **show the executed SQL to the user** — it's the provenance artifact and the transparency feature.
- **Pre-empt the documented failure modes in schema notes**: enum-value mismatch (the 'California' vs 'CA' class — solved by enum lists), missing secondary filters ("credit funds" → forgets strategy filter), GROUP BY errors, NULL/missing-month distortion of aggregates, percent-vs-decimal units (document the unit on the column!), **date ambiguity** ("January" = month=1 across years vs latest January — define it in the prompt and have the agent state its interpretation), and **ties** (instruct: detect and surface ties, e.g. RANK(), rather than silently returning one row).
- **Distrust benchmark numbers**: Spider 2.0 leaderboard tops are self-reported, and 2026 analyses report 50-60% annotation error rates in BIRD/Spider2-Snow. Build a tiny eval set of question→expected-rows for *this* schema instead.

## Findings (condensed)

**State of the field:** Spider 1.0 saturated (~86% GPT-4o); Spider 2.0 (real enterprise workflows) is hard — GPT-4o 10.1%, o1-preview 17.1%, agentic baselines ~25-42%. "Text-to-SQL Benchmarks are Broken" (CIDR/VLDB 2026) reports 52.8% (BIRD Mini-Dev) / 62.8% (Spider 2.0-Snow) annotation error rates → leaderboards don't transfer; small custom evals do.

**Schema prompting hierarchy (weakest→strongest):** bare DDL → DDL + per-column descriptions → **+ enum/value lists and numeric/date min-max** → + a few sample rows (small and representative; biased samples can mislead). Generate the schema prompt from the live DB, never hand-maintain (stale-schema errors are a top failure class).

**Loop design:** `validate_sql` via `EXPLAIN` (not ANALYZE — that executes) catches syntax/binding pre-execution and is the natural hook for AST guardrails. Empty result ⇒ revise prompt, not a confident "no data." Candidate-sampling (generate N, pick most self-consistent) exists as a robustness lever (Salesforce pattern) — overkill at this scale, worth one README line.

**Guardrail libraries:** `node-sql-parser` (active, v5.4.0 2026-01) — parse, assert single statement + `type === 'select'`, table allowlist via `whiteListCheck()`, inject/clamp LIMIT. Alternatives: `pgsql-ast-parser` (pure TS), `pgsql-parser` (real libpg_query). Plus a Postgres role with SELECT-only grants and `SET statement_timeout = '5s'`.

## Sources

- [Microsoft ISE — SQL query generation from natural language](https://devblogs.microsoft.com/ise/llm-sql-query-generation/) — the load-bearing practitioner source: execution-feedback ablation (→38.5%), metadata/domain-hint gains, feedback iterations →88.5%.
- [BlazeSQL — NL-to-SQL Complete 2026 Guide](https://www.blazesql.com/blog/natural-language-to-sql) — Lloyds 80→86.1%; guardrail checklist; "dangerous queries run perfectly and return wrong data"; verified-examples > retrieval.
- [Google Cloud — Six Failures of Text-to-SQL](https://medium.com/google-cloud/the-six-failures-of-text-to-sql-and-how-to-fix-them-with-agents-ef5fd2b74b68) — failure taxonomy + agentic fixes; never execute LLM SQL directly.
- [Building a text-to-SQL tool (PyCon 2025)](https://building-with-llms-pycon-2025.readthedocs.io/en/latest/text-to-sql.html) — EXPLAIN as cheap validation; error-feedback retry; per-column example values.
- [RetrySQL (AAAI 2026)](https://arxiv.org/abs/2507.02529) — self-correction worth ≤~4pp → cap retries.
- [Spider 2.0](https://spider2-sql.github.io/) / [BIRD](https://bird-bench.github.io/) — benchmark state; treat self-reported tops skeptically.
- [Text-to-SQL Benchmarks are Broken (CIDR 2026)](https://www.vldb.org/cidrdb/papers/2026/p5-jin.pdf) / [arXiv 2601.08778](https://arxiv.org/html/2601.08778v3) — 52-63% annotation error rates.
- [node-sql-parser](https://github.com/taozhi8833998/node-sql-parser) — v5.4.0 (Jan 2026), AST type/tableList/whiteListCheck.
- [AImultiple — Text-to-SQL accuracy comparison 2026](https://research.aimultiple.com/text-to-sql/) — error categories incl. value mismatch, faulty joins, missing filters.
- [ReFoRCE (arXiv 2502.00675)](https://arxiv.org/pdf/2502.00675) / [AWS enterprise NL2SQL](https://aws.amazon.com/blogs/machine-learning/enterprise-grade-natural-language-to-sql-generation-using-llms-balancing-accuracy-latency-and-scale/) — content-aware schema augmentation (enums, min-max, samples).
