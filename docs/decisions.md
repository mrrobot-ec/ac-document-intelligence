# Key decisions

The architectural decisions that shaped AC, each in the same shape: the **context** that forced a
choice, the **decision** taken, and the **consequences** we accepted. They are an index, not the full
argument — every entry links to its long-form rationale in the architecture docs, the
[review log](architecture/backend-review-log.md), or the [memory design](architecture/agent-memory-design.md).
Several were proven right (or corrected) by adversarial review; those carry a review-log pointer.

The through-line: **in finance the LLM feature is not generation, it is defensibility** — so almost
every decision trades raw capability for something auditable, verifiable, or fail-closed.

---

### 1 · OpenAI-only behind a thin `LLMClient` seam

**Context.** The build needs structured extraction (classification rides on it), an agent tool-call loop,
and embeddings; the owner wanted one provider's ecosystem, not a framework's abstraction tax.
**Decision.** Use OpenAI exclusively (`gpt-5.4` / `-mini` / `-nano` + `text-embedding-3-small`) behind a
3-method `LLMClient` Protocol — `extract_structured` / `tool_turn` / `embed` — with a
single concrete implementation. No LangChain, no provider-router.
**Consequences.** The verification layer stays provider-independent and tests inject a `FakeLLM` at the
seam; swapping providers is one adapter, not a rewrite. We accept coupling to OpenAI's Responses API
surface in exchange for less ceremony.
[Long form →](architecture/option-a-document-intelligence.md#d3-extraction-openai-only-owner-decision-grid-hardened-recipe)

### 2 · No agent framework — the DB status machine *is* the orchestrator

**Context.** The pipeline has ordered, resumable stages; the temptation is LangGraph / a workflow engine.
**Decision.** Orchestrate with a Postgres status machine (`discovered → … → ready | needs_review | error`)
+ the Procrastinate queue + the traces tables. Stages are pure functions of stored inputs; "Reprocess"
re-enqueues.
**Consequences.** Orchestration is explicit, observable (every transition lands in `pipeline_events` and a
span) and resumable, with no opaque framework state. The cost is that we hand-write the wiring a framework
would give us — which is exactly what makes it inspectable.
[Long form →](architecture/option-a-document-intelligence.md#d7-status-machine-idempotency)

### 3 · FastAPI / Python for the backend

**Context.** The app is a dashboard with an async LLM pipeline; either Node or Python would serve the HTTP
layer indistinguishably at this scale.
**Decision.** FastAPI + Python 3.12 — the honest rationale is that Python is the author's fastest, cleanest
backend language and the asyncio + OpenAI SDK ecosystem fit it naturally.
**Consequences.** FastAPI's OpenAPI schema generates the typed TS client, so the frontend can't drift.
Dashboard speed comes from indexes / continuous aggregates / SSR — **not** from the framework choice, which
the docs state plainly to avoid overclaiming.
[Long form →](architecture/option-a-document-intelligence.md#1-topology-docker-compose-all-local)

### 4 · The browser never reads the database directly

**Context.** A "thin" design might let the frontend query Postgres (PostgREST / a SQL proxy / client creds).
**Decision.** The API is the **only** process with DB access; the browser talks solely to it over typed
HTTP + SSE.
**Consequences.** One owner of DB access is both the clean-architecture move and the security move — no DB
credentials in the client, no second authorization surface. Reads stay fast via indexed per-screen queries,
not by deleting a ~2 ms hop.
[Long form →](architecture/option-a-document-intelligence.md#1-topology-docker-compose-all-local)

### 5 · Procrastinate (Postgres-native) for the job queue

**Context.** The pipeline needs durable background work, retries, and periodic tasks (the 15 s Drive poll).
**Decision.** Use Procrastinate — a Postgres-backed queue — and `defer()` the `process_document` task **in the
same transaction** as the document insert, so the worker wakes via `LISTEN/NOTIFY` in milliseconds.
**Consequences.** No Redis, no Celery broker — the durability/retry story lives in the database we already
run. We accept Postgres as the queue substrate (fine at this scale) and gain near-instant, transactional
job pickup.
[Long form →](architecture/option-a-document-intelligence.md#queue-procrastinate-postgres-native-python)

### 6 · Extraction-first with per-field provenance, not pure RAG

**Context.** Allocator questions are aggregations over structured facts ("best January return", "fees across
the book"), not passage lookup.
**Decision.** Turn documents into typed rows (`monthly_returns`, `fund_facts`) where every leaf carries
`source_quote` / `source_page` / `confidence`, and compile NL questions to SQL. RAG over text chunks is a
fallback tool, not the spine.
**Consequences.** Numbers are click-to-source and aggregations are exact; a plain RAG chatbot
can't answer "where did this figure come from?". The cost is a real extraction + verification pipeline
instead of an embed-and-retrieve loop.
[Long form →](architecture/option-a-document-intelligence.md#0-the-thesis)

### 7 · Fail-closed verification + a human review queue

**Context.** An extracted number that is wrong but presented as trusted is worse than one that abstains.
**Decision.** Verify deterministically — quote ∈ PDF text, value == parse(quote), YTD ≈ ∏(1+mᵢ)−1, 3×
self-consistency vote — and route anything that fails to a first-class **review queue** instead of hiding it.
Status is `verified | flagged | mismatch`.
**Consequences.** "94 % auto-verified · 6 % flagged" becomes a trust feature, not a defect. Review found a
real gap here: a fact could be `verified` while its prose quote contradicted the value — now closed
(value-matches-quote scans every number token in prose).
[Long form →](architecture/backend-review-log.md#fixed)

### 8 · The honest 100 % coverage gate

**Context.** A blanket "100 % coverage" is gameable by tests that assert nothing on bootstrap/glue.
**Decision.** Gate `--cov-fail-under=100` **on `app/domain` + `app/features` only**, with mechanical
exclusions for connector bootstrap (`worker.py` / `api.py` / `tasks.py`, `TYPE_CHECKING`). Mock only at
process boundaries (LLM / Drive / clock); everything else runs against real Postgres in a rolled-back
transaction.
**Consequences.** 100 % on every line that contains a *decision* — the version a senior reviewer respects.
Real-DB tests catch actual SQL/constraint/index bugs that a mocked session never would.
[Long form →](architecture/code-architecture.md#3-testing-strategy-the-honest-100)

### 9 · Append + supersede everywhere — never overwrite

**Context.** Fund returns get restated and learned facts get refined; overwriting destroys the audit trail.
**Decision.** Both `monthly_returns` and `memories` use a `superseded_by` self-FK + a partial-unique index
on the live row (`WHERE superseded_by IS NULL` / `WHERE valid_to IS NULL`). An update = insert the new row,
retire the old; exactly one live row survives.
**Consequences.** History is a queryable audit trail (estimate → final, refinement chains) and the schema
structurally enforces single-liveness. Storage grows append-only — the intended trade for auditability.
[Long form →](architecture/agent-memory-design.md#22-write-consolidate-retrieve-forget-the-loop)

### 10 · A single database time source for memory (no injected clock)

**Context.** Bi-temporal memory needs a retired row's `valid_to` and its replacement's `created_at` to sit on
one seam; an injected clock drifts against the DB's `server_default=now()`.
**Decision.** `MemoryService(session_factory, llm)` — **no clock**. Both temporal paths read `func.now()`, so
`old.valid_to == new.created_at` is transaction-stable. Recall's `as_of` is a pure transaction-time window.
**Consequences.** No pinned-fake-clock-predates-DB-now bugs and no production skew opening gaps or
two-live-row overlaps. Review proved this matters: an `as_of` recall was being falsified by a later
correction until the live-only `review_status` exclusion was separated from the temporal window.
[Long form →](architecture/backend-review-log.md#decisions)

### 11 · Read-scope union for single-tenant cross-conversation recall

**Context.** A durable user fact ("'the macro fund' = Aurelius Global Macro") must reach the agent in a new
conversation, but writes should stay scoped.
**Decision.** `recall` takes `scopes: Sequence[(scope_type, scope_id)]` and ORs over them; Ask recalls
`[("conversation", id), ("user", SINGLE_TENANT_USER_ID)]`. Writes stay conversation-scoped — user-scope
promotion is the phase-2 lever.
**Consequences.** User-scope facts reach every conversation today without a promotion mechanism, while write
blast-radius stays small. `SINGLE_TENANT_USER_ID` lives as one constant in `settings.py` (the seed sources
`DEMO_USER_ID` from it).
[Long form →](architecture/backend-review-log.md#decisions)

### 12 · Single-tenant honesty — no readonly grant on `memories`

**Context.** The NL→SQL agent runs under a least-privilege `docintel_readonly` role; the plan's draft would
have granted it SELECT on `memories`.
**Decision.** **Do not** grant it. The `sqlguard` allowlist deliberately excludes `memories`, so the agent
can never read raw memory rows — only the curated "what I remember" block injected into its prompt. Granting
SELECT on a guard-forbidden table would be dead privilege at best, an exfiltration surface at worst.
**Consequences.** Memory reaches the agent through one auditable seam, not arbitrary SQL. The app remains
single-tenant by design (no auth/SSO); the production path — org SSO, per-user connections, RLS — is stated
rather than faked.
[Long form →](architecture/backend-review-log.md#decisions)
