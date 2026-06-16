# Shared Stack & Cross-Cutting Decisions

Both apps share a stack, an LLM usage philosophy, and repo hygiene standards. Decisions here are made once and inherited by both architecture docs.

## 1. Stack

| Layer | Choice | Rationale |
|---|---|---|
| Backend | **FastAPI (Python 3.12, async)** — `api` service + `worker` (same package) | Owner decision: Python is the author's fastest backend language; asyncio pipeline + OpenAI SDK fit naturally. NOT chosen for "dashboard speed" — framework overhead is noise at this scale; speed comes from indexes/aggregates/SSR/SSE. All DB access lives here — single owner. |
| Frontend | **Next.js + TypeScript** (`web`) — talks ONLY to the api | SSR first paint (server-side fetch to api), shadcn/ui; typed client generated from FastAPI's OpenAPI schema (`openapi-typescript`) — no hand-synced types. Browser→DB direct reads rejected (credentials/authz surface; browsers can't speak the PG protocol anyway). |
| UI | **shadcn/ui + Tailwind** | Fast, professional-looking tables/forms/sheets; avoid spending design time. |
| Deployment | **Docker Compose, fully local** (owner decision): `db` + `app` + `worker` | One command for reviewers; no serverless ceilings (no cron tiers, no maxDuration). Same stack runs on any VM — the cloud variant is an ADR paragraph, not a rewrite. |
| DB | **`timescale/timescaledb-ha` image** — PostgreSQL + TimescaleDB + pgvector + pgvectorscale | Hypertables + continuous aggregates for telemetry (spans, llm_calls, pipeline_events → observability dashboards); pgvector for the doc-search fallback and similar-doc suggestions. README honesty notes: business tables stay plain (tiny by design); pgvectorscale's DiskANN matters at scale. |
| Jobs/queue | **Procrastinate** (Postgres-native, Python) in the `worker` container | `defer()` in the same tx as the insert → LISTEN/NOTIFY pickup in milliseconds (the "instant pipeline" backbone); retries/backoff/periodic tasks built in; no Redis/Celery broker. The Drive poller runs as a 15s periodic task. |
| ORM/migrations | **SQLAlchemy 2 (async) + Alembic** | The Python standard; explicit queries for the hot dashboard paths. |
| LLM | **OpenAI only (owner decision)** — `openai` npm v6, Responses API, behind a thin internal `LLMClient` interface | Direct API use demonstrates the primitives (structured outputs, tool use, caching, logprobs) rather than a framework's wrapper. The `LLMClient` seam stays (one implementation) because the verification layer is provider-independent — the README ADR says so. See §2. |
| File storage | Postgres `bytea` or a bind-mounted `data/` volume | ~20 docs of 100-500KB; don't overbuild. |

**Considered and rejected:** single Next.js full-stack app (superseded by the owner's FastAPI decision — Python is where his backend speed is; the split costs one OpenAPI-codegen step); **browser→DB direct reads** (credentials in the client / second authz surface / browsers can't speak the PG wire protocol — one DB owner is both the clean and the secure answer); Auth.js for the Drive connection (beta + maintenance-mode in 2026; hand-rolled flow is less code for one stored token); Redis/Celery queues — Procrastinate gives ms pickup from the Postgres we already run.

**The LangChain/LangGraph ADR (write this in the project README):** the pipeline is a linear state machine and the query agent is a ~30-line tool loop. The orchestration value LangGraph would add — durable steps, retries, resumability, observability — is already provided *explicitly* by the DB status machine + graphile-worker + the traces tables, where a reviewer can read it. Direct SDK calls keep the API-level judgment visible (structured outputs, caching, verification), which is the signal this project should send. LangGraph earns its complexity at multi-agent DAGs, mid-graph human-in-the-loop interrupts, and long-lived stateful agents — none of which exist here. (Author uses LangGraph professionally; this is a scoping choice, not unfamiliarity — say exactly that.)

**Provider ADR (decided: OpenAI-only):** everything load-bearing (quote verification, arithmetic checks, voting, review queue, SQL guardrails) is deterministic and ours; the model only classifies, extracts, and narrates — so the provider choice is a swap, not a redesign. OpenAI brings strict structured outputs, PDF/vision input via `input_file`, **logprobs** as an additional per-field confidence signal, automatic prefix caching, and a 50%-off batch API. What we give up vs Claude: the Citations API's guaranteed verbatim quotes on the doc-Q&A fallback — replaced by prompt-quoted snippets string-verified against pgvector chunks (the same fail-closed discipline extraction already uses). The thin `LLMClient` interface stays with one implementation; the README ADR explains both the choice and why it's cheap to reverse.

**Library picks (post-FastAPI-pivot; JS picks remain for the frontend and the Node generator tool):**
- *Backend (Python)*: `openai` SDK · `sqlglot` (SQL guardrails — parse/SELECT-only/allowlist/LIMIT) · `rapidfuzz` (entity resolution `token_set_ratio`) · `pypdf` (text layer for quote verification) · stdlib `email`/`csv` (.eml/CSV) · `httpx` · `structlog` · `pgvector` python bindings.
- *Frontend (TS)*: `react-pdf` v10 (viewer + quote highlight; avoid archived `@react-pdf-viewer`) · shadcn/ui · TanStack Query + SSE · Recharts (and ECharts only if a heatmap is added).
- *Tools*: Playwright generator (`tools/generate-docs`, Node — already built and verified).

## 2. OpenAI API usage (owner decision: GPT-only; verified June 2026)

### Models

| Role | Model ID | $/1M in / cached / out | Notes |
|---|---|---|---|
| Extraction (vision/PDF) | `gpt-5.4` | $2.50 / $0.25 / $15.00 | OpenAI's own document-understanding recommendation; 1M ctx, 128K out |
| Classification / mapping | `gpt-5.4-nano` | $0.20 / $0.02 / $1.25 | `reasoning: {effort:'none'}` for latency |
| SQL tool-calling agent | `gpt-5.4-mini` | $0.75 / $0.075 / $4.50 | step up to `gpt-5.4` if needed |
| Embeddings (pgvector) | `text-embedding-3-small` | ~$0.02/1M | 1536 dims, `dimensions` shortenable |

Cost sanity: ~$0.03-0.08 per extraction pass on a 3-page factsheet; the full 120-doc corpus ≈ $10-15. Non-issue.

### The patterns (Responses API — the new-build path)

- **PDF input**: `input_file` block (`file_id` via Files API, `file_data` base64, or `file_url`); ≤50 MB; API extracts **text + page images** (budget vision tokens). Hard page limit undocumented — fine at 1-3 pages.
- **Structured outputs**: `client.responses.parse({ text: { format: zodTextFormat(Schema, 'name') } })` (`openai/helpers/zod`); strict schemas require `additionalProperties:false`; optional = nullable unions; recursion via `$ref` supported.
- **Provenance pattern (unchanged by the provider switch)**: schema carries `{value, source_quote, page, confidence}` per field → quotes verified programmatically against the PDF text layer. There's no citations-API equivalent and we never depended on one — the verification layer is ours.
- **Logprobs** = extra per-field confidence: Responses API `include: ["message.output_text.logprobs"]`, `exp(logprob)` → probability. Caveat: reasoning-model support unverified — test; extraction at `effort:'none'/'low'` if needed.
- **Tool calling**: `{type:'function', strict:true}` tools → `function_call` items with `call_id` → reply with `function_call_output`; `parallel_tool_calls` supported. Manual loop = logging/validation hooks per SQL call.
- **Caching**: automatic, ≥1024-token prefix, up to 90% off cached input — order prompts static-first (schema/instructions before the document), reuse `prompt_cache_key` per stage. **Batch API**: 50% off, ≤24h, `/v1/responses` supported — README production note.
- **Reasoning/verbosity knobs**: `reasoning.effort` (`none`→`xhigh`), `text.verbosity` (`low|medium|high`).
- **Streaming**: `stream: true` on `responses.create`, iterate events → bridge to SSE.

## 3. Sample data strategy (both apps)

Anyone running the app must be able to do so without hunting for fund documents. Commit a `sample-data/` directory plus the generator script that made it:

- **Option A**: ~20 documents across 6–8 fictional managers — varied-layout PDF factsheets (3–4 distinct HTML templates → PDF via Playwright/Chromium), HTML performance-estimate emails, CSV return files. Vary terminology per the domain primer ("incentive fee" vs "performance allocation"; "ITD" vs "SI"), include one "estimate, subject to final NAV" flag, one fund with missing months, one too-good-to-be-true fund (red-flag fixture).
- **Option B**: fund-universe CSV (~25 funds, 8 strategies from the Aurum taxonomy) with realistic terms (1.5–2% mgmt / 20% incentive, lockups, gates) and monthly returns drawn from per-strategy profiles (vol, correlation targets from the domain primer), plus injected dirt: missing months, mixed date formats, a duplicated fund under a name variant, one fund reporting returns in percent units while others use decimals.

Generating realistic synthetic data **is itself an LLM showcase** — call it out in the README.

## 4. Metric correctness without Python in production (Option B)

Metrics live in TypeScript (single deployable), but the **oracle** is Python:

1. `scripts/gen-fixtures.py` (run once, committed output): computes every metric for 3 reference return series using **empyrical-reloaded** → writes `fixtures/metrics-golden.json`.
2. Vitest golden tests assert the TS implementations match fixtures within 1e-9.
3. README documents the convention set.

This shows engineering judgment: conventions verified against the industry-standard library, no Python in the serving path.

## 5. Repo hygiene (both)

- **README**: what it is (2 sentences) → architecture diagram → setup (numbered, ≤10 steps, one key each: `OPENAI_API_KEY`, `FRED_API_KEY` (B only), Google OAuth creds) → design decisions & tradeoffs (the gold section — write it like an ADR) → what I'd do with more time.
- `.env.example` with every var + a comment each.
- One-command paths: `docker compose up -d && pnpm i && pnpm db:migrate && pnpm seed && pnpm dev`.
- `pnpm eval` (Option A) / `pnpm test` (Option B) — runnable proof of the quality claims.
- Seed script loads sample data so the app is *full* on first open — never demo an empty state.
- Conventional commits with a real history (not one giant commit) — reviewers read history.

## 6. The demo walkthrough (structure for either option)

1. **What it does**, in domain language ("an allocator drops manager factsheets into Drive; the system...").
2. **The money demo** (the live loop: file lands → row appears → query; or CSV → memo → audit click-through).
3. **Architecture + the 2–3 decisions worth noticing** (extraction-first vs RAG; provenance verification; metric conventions + golden tests).
4. **Honest limits + what's next** (eval results, production path: queue, webhooks, more doc types).

Run the demo against seeded data first, then live-drop one new file to show the sync pick it up live.
