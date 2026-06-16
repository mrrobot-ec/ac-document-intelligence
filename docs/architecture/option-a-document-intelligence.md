# Option A — Document Intelligence Web App: Architecture & Design (v3)

> Connect Google Drive via OAuth → watch a folder of messy financial documents (PDF factsheets, HTML emails, CSVs) → LLM-extract structured data with per-field provenance → verify fail-closed → browse/filter/query UI. **The primary build.**
>
> **v3 changes (owner decisions):** fully local **Docker Compose** deployment (no Vercel) with a long-running worker + Postgres job queue → event-driven, near-instant pipeline; **TimescaleDB + pgvector/pgvectorscale** in the database image; **observability as a product feature** (traces UI + ⓘ on every answer); **OpenAI-only LLM layer** (gpt-5.4 / gpt-5.4-nano / text-embedding-3-small, behind the thin `LLMClient` seam). v2 content (extraction recipe, verification, review queue, ER, NL→SQL) carries forward.

## 0. The thesis

**Extraction-first, not a RAG chatbot** — allocator questions are aggregations over structured facts; documents become typed rows with per-field provenance, and NL questions compile to SQL.

**The differentiator is defensibility, shown three ways:**
1. **Verification, fail-closed** — quotes checked against the PDF text layer, arithmetic cross-checks (YTD ≈ ∏(1+mᵢ)−1), 3× self-consistency voting; failures route to a **review/exception queue** (the Canoe pattern — the category leader sells exception-flagging + human review, not "100% AI").
2. **Provenance** — click any number → the source page with the quote highlighted (Hebbia/Daloopa click-to-source).
3. **Observability as a product surface** — every document has a trace (stages, tokens, cost, latency, retries) and every answer has an ⓘ that opens *how it was produced* (SQL attempted, rows, grounding). In a regulated allocator, "how did the system get this?" is a first-class user question, not a developer question.

## 1. Topology (Docker Compose, all local)

```
docker compose up
├── db        timescale/timescaledb-ha (PostgreSQL + TimescaleDB + pgvector + pgvectorscale)
├── api       FastAPI (Python 3.12, async): REST + SSE, OAuth callback, serves PDFs,
│             SQL-agent endpoint — the ONLY process that touches the DB with write access
├── worker    Python (same package): Procrastinate consumer (Postgres queue, LISTEN/NOTIFY)
│             • Drive poller (15s periodic task + on-demand via "Sync now")
│             • pipeline jobs (classify → extract → verify → resolve)
│             • scheduled jobs (nightly eval run, token-refresh check)
└── web       Next.js frontend (talks ONLY to api; SSR initial fetch hits api server-side)
```

**Why FastAPI (the honest rationale):** Python is the author's fastest, cleanest backend language and the asyncio pipeline + OpenAI SDK ecosystem fit it naturally — that's the reason, and the README should say so. It is **not** "FastAPI makes the dashboard quick": at this scale FastAPI and Node route handlers are indistinguishable (~1-3ms overhead); dashboard speed comes from §D10's actual levers (indexes, continuous aggregates, small payloads, SSE, SSR first paint). Types across the boundary: FastAPI's OpenAPI schema → generated TS client (`openapi-typescript`), so the frontend stays typed without hand-sync.

**Decided against — browser reading the DB directly:** browsers can't speak the Postgres wire protocol, and any workaround (credentials in the client, a generic SQL proxy, PostgREST) either ships DB credentials to the user or adds a second authorization surface to secure. One owner of DB access (the api) is the clean-architecture move *and* the security move; reads stay fast via the D10 levers, not by deleting a 2ms hop.

```
Google Drive ──(poll 15s / Sync now / file upload)──► documents row (status=discovered)
      │                                                   │ addJob() same tx → NOTIFY
      ▼                                                   ▼ (ms pickup, no poll lag)
 download blob ──► classify (gpt-5.4-nano) ──► PARALLEL: identity | grid ×3 votes | stats (gpt-5.4)
                                                   │
                              verify (quotes + arithmetic + votes, deterministic)
                                                   │
                     entity-resolve ──► facts upserted ──► ready | review queue
      every stage emits pipeline_events + spans/llm_calls (traces)
      UI subscribes (SSE) → live status chips, incremental field fill-in
```

**Why this beats the serverless version:** no 300s ceilings, no cron-tier limits, instant job pickup via LISTEN/NOTIFY, a warm browserless Playwright is even possible for re-rendering — and anyone running it locally runs ONE command. Deployment story for the README: the same compose stack runs on any VM; managed-cloud variant (queue → SQS/Inngest, db → RDS/Timescale Cloud) is a paragraph, not a rewrite.

### Database extensions — used honestly
- **TimescaleDB**: hypertable + continuous aggregates on `spans`/`llm_calls`/`pipeline_events` — genuinely append-only telemetry powering the observability dashboards (cost/day, p95 stage latency, auto-verified % trend). `monthly_returns` stays a plain table (tiny by design; say so in the README — knowing when NOT to use a hypertable is the senior move).
- **pgvector (+ pgvectorscale)**: embeddings over extracted text chunks power (a) the `search_documents` fallback tool (semantic doc-Q&A with chunk references when a question isn't answerable from facts) and (b) similar-document suggestions feeding entity resolution. README note: at 20 docs, ILIKE would do — the vector path demonstrates the scale story; pgvectorscale's StreamingDiskANN matters at millions of chunks, named as such.

### Queue: Procrastinate (Postgres-native, Python)
- `defer()` the `process_document` task **in the same transaction** as the document insert → worker wakes via LISTEN/NOTIFY in milliseconds. Retries with backoff, periodic tasks (the 15s Drive poll, nightly evals) — the durability/retry story a framework would otherwise provide, in the database we already have. No Redis, no Celery broker. (Pin and verify the current version at build time.)

## 2. Key design decisions

### D1. Sync: 15s poller in the worker + Sync now + upload fallback
Long-running worker polls `files.list` (`q: "'FOLDER' in parents and trashed=false"`, fields incl. `md5Checksum`) every **15s** (~5,760 calls/day ≈ 576k quota units vs 325k/min/user budget — nothing). "Sync now" button and direct file upload feed the same path. Dedup `(drive_file_id, md5)`. Drive `changes.watch` webhooks need a public HTTPS URL — pointless friction locally; documented as the prod upgrade (with a cloudflared tunnel as the local demo trick if ever needed).

### D2. OAuth: hand-rolled `google-auth-library`
`generateAuthUrl({access_type:'offline', prompt:'consent', include_granted_scopes:true, scope:[drive.readonly], state})`; state in signed httpOnly cookie; **check `tokens.scope` after exchange** (granular consent — users can uncheck Drive); AES-256-GCM token storage; per-request client with `expiry_date` set (auto-refresh gotcha); `invalid_grant` (7-day Testing expiry) → `stale` state → "Reconnect" CTA. Not Auth.js (beta + maintenance-mode 2026; session framework unneeded for one stored token).

### D3. Extraction: OpenAI-only (owner decision), grid-hardened recipe
- **Models (verified June 2026)**: `gpt-5.4` for extraction (OpenAI's own document-understanding recommendation; PDFs via Responses API `input_file` — the API extracts text + page images), `gpt-5.4-nano` with `reasoning: {effort:'none'}` for classification/header mapping, `gpt-5.4-mini` for the SQL agent, `text-embedding-3-small` for pgvector. Structured outputs via `responses.parse` + `zodTextFormat` (strict schemas, `additionalProperties:false`).
- **Thin internal `LLMClient` interface kept** (`classify/extractStructured/answerWithTools/embed`) — one OpenAI implementation; the seam stays because the verification layer is provider-independent and the README ADR says so. No framework.
- **Logprobs as an extra confidence signal** (`include: ["message.output_text.logprobs"]`; `exp(logprob)` per value token → `logprob_confidence` column) — combined with vote agreement + quote verification. Caveat: reasoning-model logprob support unverified — test at `effort:'none'/'low'` first.
- Decomposed calls, static-first prompts for OpenAI's automatic caching (≥1024-token prefix, up to 90% off; `prompt_cache_key` per stage): classify → **in parallel**: FundIdentity+terms · ReturnsGrid ×3 (self-consistency votes) · ReportedStats.
- **Grid recipe**: transcribe-then-extract (markdown + structure narration first — +8.5pt evidence); conventions in-prompt (`(1.24)` = −1.24; footnote markers → `is_estimate`; YTD ≠ December; missing = null never 0); majority-vote per cell; disagreement → flag.
- Every leaf field `{value|null, source_quote, page, confidence}`; `tablePresent` explicit; post-parse validator owns sanity ranges; retry-on-`max_tokens`, no silent failures.
- CSV/`.eml`: deterministic parse (Python stdlib `csv` + `email` — no deps), LLM only for ambiguous header mapping. PDF text layer for quote verification via `pypdf`.

### D4. Verification: deterministic, fail-closed, arithmetic-aware
(1) normalized quote ∈ PDF text layer; (2) value == parse(quote); (3) **LAVA-style arithmetic**: YTD ≈ ∏(1+mᵢ)−1 per year-row, ITD reconciliation, sanity ranges — `{calculation, stated, equal: t|f|null}`; (4) vote agreement. Status `verified | flagged(reason) | mismatch`; flagged excluded from Ask aggregates by default and routed to the review queue. <100ms, no LLM.

### D5. Entity resolution
Extract share-class/currency tokens → strip legal suffixes → fingerprint exact-match → `rapidfuzz.token_set_ratio` (≥92 auto, 80-92 gray, <80 reject — rapidfuzz is the canonical Python port of the same metric) → gray zone to LLM **selection** prompt (81.6% vs 64% F1 vs pairwise) → `fund_aliases` persisted. **Returns key on fund + share_class + currency** (Class A ≠ Class I); terms on the parent fund. Uncertain merges → review queue with unmerge.

### D6. NL query agent
Annotated-DDL schema prompt with **enum lists + units** + 5-15 curated exemplars, generated from the live DB. Loop: generate → `EXPLAIN` → execute → **show rows** → revise (cap 2). Guardrails-in-depth: read-only role, `statement_timeout='5s'`, **`sqlglot`** parse → single-statement + SELECT-only + table-allowlist enforcement + LIMIT injection (sqlglot is the stronger parser and what Google's agent guidance recommends), every query logged to the trace. Answer-from-rows-only with fact-chip citations; **executed SQL shown in the ⓘ trace**. `search_documents` fallback: pgvector chunk retrieval (`text-embedding-3-small`) → answer with quoted snippets + chunk references, quotes string-verified against the chunk text (same fail-closed discipline as extraction).

### D7. Status machine & idempotency
`discovered → downloaded → classified → extracting → verifying → resolving → ready | needs_review | needs_ocr | error(stage, attempt)`. Stages pure functions of stored inputs; Procrastinate owns retries/backoff; "Reprocess" re-enqueues. **The DB status machine + queue IS the orchestration layer** — explicit, observable, resumable (the README's LangGraph ADR points here). Updated Drive files (same `drive_file_id`, new `md5`) create a new document version superseding the old; files that vanish from the folder are marked `removed` on the next poll (kept, never deleted — audit trail).

### D8. Review/exception queue
First-class screen: every flagged field/merge → review item (extracted value, failing check, source snippet) → confirm/correct inline; corrections carry `corrected_by_user` provenance and feed eval metrics. Dashboard stat: "94% auto-verified · 6% flagged" — the category leader's trust framing.

### D9. Observability as a product feature (NEW)
**Data model:** `traces(id, kind pipeline|ask|eval, ref_id, status, started_at, finished_at)` → `spans(trace_id, parent_id, name, duration_ms, attrs)` → `llm_calls(span_id, purpose, provider, model, prompt_version, input_tokens, output_tokens, cached_tokens, cost_usd, latency_ms, status, error)`. Spans/llm_calls/pipeline_events are Timescale hypertables; continuous aggregates for the dashboards.
**UI — "Observability" section, 3 tabs:**
- **Pipeline**: per-document trace waterfall (stage durations, model calls w/ tokens+cost, retries, verification outcomes) + aggregates (docs processed, auto-verified %, cost/doc, p95 latency per stage, cost/day trend).
- **Evals**: eval runs with field-level scores, **trend by `prompt_version`** (prompts are versioned in code by content hash; every llm_call records its version) — drill into failures (expected vs got vs quote). "Prompt changes are eval-gated" is the line.
- **Ask traces**: every conversation turn listed.
**The ⓘ icon:** on every Ask answer (and every extracted value's provenance panel) → drawer: interpreted question, tool-call timeline (each SQL + EXPLAIN result + row preview + errors/retries), grounding map (claim → fact ids), model/prompt version, tokens, cost, latency. Provenance answers *where a number came from*; ⓘ answers *how the system produced it*. Production note in README: spans are OTel-shaped — exporting to Langfuse/Grafana is an exporter, not a redesign.

### D10. Latency: event-driven, parallel, incremental ("feels instant")
Node's async model = asyncio equivalent; concurrency via `Promise.all` + `p-limit` (global LLM concurrency ~8, per-provider rate-limit aware). Budget:

| Stage | Latency | How |
|---|---|---|
| Detect | ≤15s poll · **0s** Sync-now/upload | worker interval; button enqueues immediately |
| Enqueue→pickup | **~ms** | Procrastinate LISTEN/NOTIFY (no poll lag) |
| Download + hash | ~1s | stream to blob |
| Classify | ~1-2s | `gpt-5.4-nano`, `reasoning effort: none` |
| Extract | ~15-40s wall | **5 calls in parallel** (identity ∥ grid×3 ∥ stats) — not 60-90s serial |
| Verify + resolve | <100ms-2s | deterministic (+1 LLM call only on ER gray zone) |
| UI update | live | SSE from `pipeline_events`; status chips per stage; **incremental fill-in** (identity fields render the moment that pass lands; grid appears when votes settle) |

"Just-in-time" = this event-driven design: work starts the moment a file is seen (NOTIFY, not batch), user-triggered syncs jump the queue (`priority`), multiple documents process concurrently, and the UI shows partial results immediately. The honest floor is the LLM's own 15-40s on the heavy pass — masked by instant detection + live progress + incremental results.

**Dashboard speed — the real levers (not framework choice, not skipping the API hop):** indexed queries shaped for each screen (the returns pivot is one indexed query, not N); Timescale **continuous aggregates** for the observability rollups (cost/day, p95s — precomputed, read in ~1ms); small payloads (paginate documents, virtualize the pivot rows); **SSR first paint** (web's server fetches api server-side, so the first screen arrives rendered); SSE pushes instead of refetch loops; HTTP cache headers on immutable resources (PDF blobs by content hash). Target: every dashboard query < 50ms server-side; show actual timings in the ⓘ traces to prove it.

## 3. Data model (DDL sketch)

```sql
documents(id, drive_file_id uniq null, name, mime_type, md5, size_bytes, modified_at,
          source drive|upload, blob_ref, doc_type, status, error, created_at)
funds(id, canonical_name, manager, strategy, inception_date)
fund_share_classes(id, fund_id→, share_class, currency)
fund_aliases(fund_id→, alias, source_document_id→, decided_by exact|fuzzy|llm|user)
monthly_returns(id, share_class_id→, year, month, return_decimal, is_estimate,
                status verified|flagged|mismatch, flag_reason, vote_agreement,
                source_document_id→, source_page, source_quote, confidence,
                superseded_by nullable, uniq(share_class_id,year,month) where superseded_by is null)
fund_facts(id, fund_id→, key, value_text, value_numeric, as_of_date, status, flag_reason,
           source_document_id→, source_page, source_quote, confidence, uniq(fund_id,key,as_of_date))
review_items(id, kind field|merge, ref_id, failing_check, suggested_value,
             resolution accepted|corrected|rejected, corrected_value, resolved_at)
doc_chunks(id, document_id→, page, text, embedding vector)          -- pgvector
traces(id, kind, ref_id, status, started_at, finished_at)
spans(id, trace_id→, parent_id, name, started_at, duration_ms, attrs jsonb)      -- hypertable
llm_calls(id, span_id→, purpose, provider, model, prompt_version, input_tokens,
          output_tokens, cached_tokens, cost_usd, latency_ms, status, error)     -- hypertable
pipeline_events(document_id→, stage, status, at, detail jsonb)                   -- hypertable, SSE source
eval_runs(id, suite, prompt_versions jsonb, started_at, scores jsonb)
eval_results(run_id→, document_id→, field, expected, got, comparator, pass, detail)
```

## 4. UI (6 sections, shadcn)

1. **Documents** — connect state (+ reconnect CTA), folder picker, Sync now, upload, live per-stage chips (SSE), Reprocess.
2. **Returns explorer** *(centerpiece)* — funds × months pivot + YTD, filters, estimate badges, export. Cell click → **provenance panel**: quote/page/confidence/checks → `react-pdf` page with the quote highlighted (normalized match; degradation: highlight → page-flash → page link).
3. **Review queue** — flagged items, confirm/correct inline, auto-verified % stat.
4. **Funds** — terms with provenance chips, share classes, sparklines, aliases (merge/unmerge).
5. **Ask** — streamed answers, fact-chip citations, **ⓘ trace drawer** on every answer.
6. **Observability** — Pipeline / Evals / Ask-traces tabs (D9).

## 5. Evaluation
Golden set (8-10 docs incl. adversarial fixtures: borderless grid, transposed, parenthetical negatives, footnoted estimate, missing month, multi-level headers, 10-year grid). `pnpm eval` (also a worker crontab job): type-aware field scoring → per-field P/R, confusion buckets (correct/wrong/omitted/hallucinated), quote-verification rate, arithmetic-check pass rate, vote-agreement — persisted to `eval_runs` and **rendered in the Evals tab + README table**. CI runs the eval suite on PR (mocked LLM fixtures for determinism + a recorded-response mode).

## 6. Sample data
`pnpm generate-docs`: Playwright HTML→PDF (text-layer asserted via pdf-parse), per-manager brand tokens (incl. 2-3 borderless grids, parenthetical-negative house style), chartjs-node-canvas PNGs, `.eml` estimate emails (same numbers in text+HTML parts), seeded one-factor returns (`${managerId}:${asOf}`), **YTD derived by compounding** (arithmetic checks exact on eval set).

## 7. Build order (~6 focused days)

| M | Scope | Done when |
|---|---|---|
| M1 (d1) | Compose stack (timescaledb-ha, app, worker), schema+migrations, doc generator + text-layer check, seed | `docker compose up` → seeded app |
| M2 (d1-2) | OAuth + poller + upload + queue wiring (NOTIFY pickup) | Drive drop → row in ≤15s; upload → instant |
| M3 (d2-3) | Pipeline: classify → parallel extract (3× grid) → verify → ER; traces/llm_calls recorded | Golden doc → verified rows; injected errors flagged; trace visible |
| M4 (d3-4) | Returns explorer + provenance highlight + review queue + live SSE chips | Click value → highlighted quote; flag → correct flow |
| M5 (d4-5) | Ask agent (guardrails, streaming) + ⓘ trace drawer + Observability section | "Best January return?" cited; ⓘ shows SQL+rows; dashboards live |
| M6 (d5-6) | Eval harness + Evals tab + CI + README (ADRs + eval table) | `pnpm eval` table in README + UI; one-command setup verified on a clean machine |

**Cut lines (in order):** pgvector fallback tool → quote highlighting (→ page-jump) → Funds detail screen → Evals-tab UI (keep README table). **Never cut:** verification+arithmetic, review queue, ⓘ trace, live sync moment, eval table.

## 8. Production-readiness checklist
- One command, full stack, seeded data — verified on a clean machine before the demo.
- Eval table + observability dashboards populated in the demo (never empty states).
- **Live failure demo**: drop a deliberately corrupted factsheet → watch it land in the review queue with the failing arithmetic check — selling fail-closed honesty beats claiming perfection.
- README as ADRs: provider choice, no-framework choice, extraction-first vs RAG, exception-queue rationale (citing Canoe/Hebbia category research), Timescale/pgvector honesty notes.
- CI green badge (lint, typecheck, unit + golden evals on recorded fixtures); conventional commit history that tells the build story.
- Prompt registry: versioned prompts, eval scores per version visible in the UI.
- Polish details that read expensive: estimate→final return history ("+1.2%e → +1.18%"), cost-per-document on each trace, p95 latencies, keyboard-navigable review queue.

## 9. Risks & mitigations

| Risk | Mitigation |
|---|---|
| Google OAuth friction for first-time users | Testing mode + 8-step README; **upload path makes Drive optional** |
| 7-day token expiry | designed-for `stale` → Reconnect CTA |
| Grid misses | transcribe-then-extract + conventions + voting + arithmetic checks + adversarial fixtures; failures visible, never silent |
| Highlight mismatch | normalization + degradation ladder ends at page-jump |
| Local-only deployment questioned | compose runs on any VM; cloud variant documented as ADR; demo via local walkthrough |
| Provider lock-in question | thin LLMClient seam, verification is provider-independent — show the file |
| Cost | per-call cost in `llm_calls` surfaced in UI; caching; full 120-doc corpus ≈ $10-15 on gpt-5.4; per-doc budget circuit breaker (abort + flag past $0.50) |

## 10. Round-4 design review — honest verdict & gaps closed

**Is it compelling? Yes, conditionally.** The differentiators (exception queue, arithmetic verification, click-to-source provenance, in-product observability, eval-gated prompts) are exactly what the category leader sells and what an SEC-registered allocator needs — well beyond a plain RAG chatbot. The remaining risk is **execution, not design**: a polished simpler app would read better than an 80%-built version of this one. Protect the cut lines; spend the final day on polish, not features.

Gaps found in this review, now closed in the design:
1. **"Search" in the spec was under-served** — the spec says *browse, search, and query*. Added: a global search box (Postgres FTS/`pg_trgm` over fund names, aliases, and document text) alongside filters and Ask. Cheap, expected, and its absence would be noticed.
2. **Updated/deleted Drive files** — defined: same `drive_file_id` + new `md5` ⇒ new superseding document version; missing from folder ⇒ `removed` status (rows kept — audit trail).
3. **Model-selection evidence** — the eval harness also runs the golden set against `gpt-5.4-mini`/`-nano` and prints an accuracy-vs-cost table. "I chose the model with my own evals" is a strong artifact for the README.
4. **Cost runaway guard** — per-document budget circuit breaker (abort → exception queue, `budget_exceeded`).
5. **Confidentiality posture** (sensitive fund docs): README paragraph — data stays in local Postgres; OpenAI API inputs are not used for training per policy (ZDR available in enterprise); no third-party telemetry; PDFs served only through the authenticated api.
6. **Live demo gap** — local-only means users must run it. Mitigations in order: flawless one-command setup + the walkthrough; optionally deploy the same compose stack to the author's own server (Dokploy) behind basic auth and put a live URL in the README — a differentiator few comparable projects have.
7. **Single-tenant honesty** — no login by design (demo); README states the production path (org SSO, per-user Drive connections, RLS).
