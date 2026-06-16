# Research

The verified, source-checked research (June 2026) that drove every architectural choice. Claims were fetched
against official docs / papers and, where it mattered (market-data APIs, the OpenAI surface, empyrical's
metric conventions), confirmed empirically; items the briefs couldn't verify are marked "(unverified)" in
place. This is the evidence base behind the [key decisions](../decisions.md).

Two bodies of work: the **18 numbered deep-dives** that informed the build, and a focused **5-part
agent-memory survey** behind the [memory design](../architecture/agent-memory-design.md).

## Deep-dive library (18)

| # | Brief | What it settled |
|---|---|---|
| 01 | [Allocator domain primer](01-allocator-domain-primer.md) | How allocators actually select external hedge-fund managers — the fastest path to native framing and *realistic* synthetic data. |
| 02 | [LLM document extraction](02-document-extraction.md) | Extract structured data from heterogeneous documents **without per-document parsers**: PDF-direct vs preprocess, schema design, per-field provenance + confidence. |
| 03 | [Google Drive integration](03-google-drive-integration.md) | OAuth scope choice, change-detection strategy, and the day-burning gotchas (the `drive.file`+Picker trap, 7-day Testing-mode tokens, the quota-unit model). |
| 04 | [Fund performance metrics](04-quant-metrics.md) | The exact allocator-grade formulas + conventions (annualization, risk-free handling), verified against empyrical-reloaded's source — convention errors being the top credibility risk. |
| 05 | [Free market data APIs](05-market-data-apis.md) | Empirically tested benchmark/risk-free sources and the landmines to route around (Stooq dead, FRED's Wilshire TR removed, Yahoo 429s) — why the demo ships a committed snapshot. |
| 06 | [Grounded generation & citations](06-grounded-generation.md) | The academic grounding + practical architectures for defensible, auditable LLM output — per-field provenance (A) and claim-by-claim audit (B). |
| 07 | [Synthetic document generation](07-synthetic-document-generation.md) | The toolchain (Playwright HTML→PDF) and the **text-layer requirement** the whole verification pipeline depends on, plus the `.eml` and seeded-data model. |
| 08 | [Next.js background work & streaming](08-nextjs-vercel-background-jobs.md) | Verified plan limits killing "Vercel cron every 1 min" — the corrected trigger architecture (**this changed Option A's design**) and the Ask streaming pattern. |
| 09 | [Text-to-SQL agent engineering](09-text-to-sql-agents.md) | What actually moves NL→SQL accuracy at small schema scale: enriched schema context, execution feedback, verified few-shot exemplars — **not** bigger models or retrieval. |
| 10 | [PDF viewing & quote highlighting](10-pdf-viewer-provenance-ux.md) | The library choice, the worker-setup gotcha, the quote-matching normalization trick, and the graceful-degradation ladder behind the provenance panel. |
| 11 | [Returns-grid extraction accuracy](11-table-extraction-accuracy.md) | The highest-stakes extraction hardened: documented VLM failure modes, transcribe-then-extract (+8.5 pts), LAVA-style arithmetic checks, per-cell self-consistency voting. |
| 12 | [Google OAuth implementation](12-google-oauth-implementation.md) | The wiring layer behind doc 03's policy — verdict: **hand-roll with `google-auth-library`, do not pull in Auth.js**. |
| 13 | [Competitive landscape](13-competitive-landscape.md) | The Canoe Intelligence category — which features define credibility, how leaders message accuracy, and what to demo vs name-drop. |
| 14 | [Fund-name entity resolution](14-entity-resolution.md) | The ER pipeline, libraries, and thresholds so legal-suffix variants merge but Class A never merges with Class I — and the fund/share-class data model. |
| 15 | [Real IC memos](15-real-ic-memos.md) | A fully-extracted real public-pension recommendation packet (SFERS / NEPC) — its structure, phrasing, and disclaimers calibrate the memo-generation prompt. |
| 16 | [Manager scoring & liquidity](16-scoring-methodologies.md) | Defensible scoring between hard filters and the LLM rationale: pillar weights with precedent, peer z-scores, a real liquidity-horizon calc, smoothing red flags — and why the LLM must never re-rank. |
| 17 | [CSV ingestion UX & charts](17-csv-ingestion-and-charts.md) | Library picks and the product-grade importer UX, plus the fix-applied-transparency differentiator the prior art lacks. |
| 18 | [OpenAI API surface](18-openai-api-surface.md) | The verified OpenAI-only surface — exact model IDs, pricing, the Responses API patterns the code uses, and the flagged gaps. |

## Agent-memory survey (5 + overview)

Five parallel literature surveys (papers prioritized 2024–2026) behind the auditable, bi-temporal,
self-improving memory design. Consolidated in [Agent memory design](../architecture/agent-memory-design.md).

| # | Brief | What it settled |
|---|---|---|
| — | [Overview](memory/README.md) | The map across all five briefs + the one-line thesis (extend provenance + fail-closed verification to what the agent *remembers*) and the four-phase build order. |
| 1 | [Taxonomy & cognitive architectures](memory/01-memory-taxonomy-cognitive-architectures.md) | The CoALA backbone (working / episodic / semantic / procedural), the read/write/manage/forget operations, and the auditable-memory precedent. |
| 2 | [Production memory algorithms](memory/02-production-memory-algorithms.md) | Mechanism-level survey (Mem0 ADD/UPDATE/DELETE/NOOP, MemGPT sleep-time, MemoryBank decay, A-MEM, Zep) **plus a concrete `Memory` table, extraction prompt, retrieval SQL, and consolidation job** for this stack. |
| 3 | [Temporal & graph memory (finance)](memory/03-temporal-graph-memory-finance.md) | Bi-temporal point-in-time correctness — "what did we know about Fund X *as of* Q2" — and a 2026 benchmark proving finance agents leak future knowledge without it. The Postgres-native no-look-ahead design. |
| 4 | [Procedural / self-improving memory](memory/04-procedural-self-improving-memory.md) | How the agent learns from experience: a procedural memory of verified SQL templates + a review-queue-fed insight store replacing the static exemplar block. |
| 5 | [Evaluation, governance & privacy](memory/05-evaluation-governance-privacy.md) | The eval plan + poisoning attacks/defenses, and erasure as the compliance differentiator — the **2022 SEC 17a-4 audit-trail amendment** describing this append-only + tombstone design. |
