# Changelog

> **A reconstructed narrative.** This repository is not (yet) under git, so there is no commit history to
> render. The timeline below is reconstructed from dated artifacts — the
> [backend build & review log](architecture/backend-review-log.md) and the root `README`. Test counts and
> outcomes are quoted from those sources, not invented; where two workstreams ran in parallel (Document
> Intelligence and Memo Builder) it says so.
> Newest first.

---

## 2026-06-12

### Agent memory — Phase 1

Provenance-stamped semantic memory for the Ask agent, built then put through the same whole-feature
adversarial review as the pipeline (reviewers attacked the temporal guarantees against real Postgres).

**Added**

- A `memories` table + `app/features/memory/` vertical slice: synchronous `recall` on the hot path; async
  `extract` + `remember` (consolidation) in a Procrastinate `extract_memories` task after an Ask turn.
- Bi-temporal, append + supersede memory (`valid_to` / `superseded_by`, partial-unique on the live row);
  a transaction-time `as_of` recall window; contradictions routed fail-closed to the review queue.
- Read-scope **union** recall so durable user-scope facts ("'the macro fund' = Aurelius Global Macro") reach
  the agent across conversations; a `GET /api/memories` audit surface + `POST /api/memories/{id}/correct`.
- ~5 demo memories seeded under the fixed `DEMO_USER_ID` with deterministic local embeddings, with a curl
  deep-link printed by the seed.

**Changed**

- `MemoryService` constructed as `(session_factory, llm)` with **no injected clock** — both temporal paths
  read the DB clock so a retired row's `valid_to` and its replacement's `created_at` share one seam.
- Decided **against** granting `docintel_readonly` SELECT on `memories` (a conscious deviation from the
  plan): the `sqlguard` allowlist already excludes the table, so the grant would be dead privilege / an
  exfil surface.

**Fixed** (found by review, kept as regression guards)

- `as_of` recall was falsified by a later correction — the `review_status` exclusion now applies to **live**
  recalls only; `flagged` is also excluded from live recall (fail-closed).
- Memory `ReviewItem`s could be permanently unresolvable — the `correct()` audit item is now born resolved,
  and the review guard allows the non-mutating *dismiss* action while still blocking every mutating action.
- `remember`'s retire-UPDATE gained a `valid_to IS NULL` liveness gate; a lost supersede race now fails
  closed to a `concurrent_supersede_conflict` review item instead of silently overwriting.

### Memo Builder (Option B) — B1 foundation *(parallel workstream)*

Built in parallel with the Document Intelligence track as an isolated vertical slice on the shared spine
(B-owned tables only, zero changes to A's tables). Documented here for the full timeline; see the
[Memo Builder architecture](architecture/option-b-memo-builder.md).

**Added**

- All Option-B tables in migration `0003` (datasets / universe funds + returns, benchmarks, metric facts,
  mandates, screenings, memos + claims), following the same defensive-migration style as `0002`.
- A pure-numpy fund-performance **metrics engine** (`app/domain/metrics.py`) golden-tested to 1e-9 against
  empyrical-reloaded; pure CSV validators (`app/domain/csv_normalize.py`).
- A realistic fund-universe CSV generator and the `universe` slice's manual-upload arrival path
  (parse → LLM column mapping → auto-gate → validation report → persist with cell provenance).

### Documentation site (MkDocs)

**Added**

- A strict-clean **MkDocs Material** site over the existing `docs/` tree: brand-matched forest/gold theme,
  a landing page, current-code Mermaid [diagrams](diagrams/index.md), this changelog, the
  [key decisions](decisions.md) index, [implementation guides](implementation/backend.md),
  [runbooks](runbooks/going-live.md), and an embedded Swagger UI [API reference](reference/api.md).
- A `docs` dependency group + `make docs-build` / `make docs-serve` targets and a strict CI build job.

---

## 2026-06-11

### Frontend — the six screens

The Next.js app for AC, built on the locked visual system over five plans (F1 foundation → F5), then
wired to the live backend.

**Added**

- F1 foundation & shell: forest-green rail, the design token system (Tailwind v4 CSS-first), `Inter` /
  `Fraunces` / `Spline Sans Mono` via `next/font`, the typed `openapi-fetch` client generated from
  `openapi.json`, and the shared primitives (right-drawer, pagination, status chips, KPI card).
- The **Returns Explorer** (centerpiece) — funds × months pivot + YTD, filters, and the shared
  click-to-source **provenance drawer**.
- **Documents** (live SSE pipeline + preview drawer), **Review** (A/C/R keyboard queue), **Ask** (grounded
  answers + citation chips + the ⓘ trace drawer), **Observability** (Pipeline / Evals / Ask-traces), and
  **Funds** (full profile with per-field `p.N` provenance chips + a growth-of-$1000 chart vs a committed
  S&P 500 TR snapshot).

### Backend — funds read endpoints (Phase 0)

**Added**

- A read-only `funds` vertical slice exposing `GET /api/returns`, `GET /api/funds`, `GET /api/funds/{id}`,
  and `GET /api/funds/{id}/returns` — thin SELECTs over existing tables with provenance columns included,
  YTD reusing `app.domain.verification.compound` — plus a committed `openapi.json` for typed-client codegen.

**Changed**

- The suite grew from **568 → 796 tests** across this stretch (funds endpoints, the six screens' backing,
  and the memory slice), holding the 100 % branch-coverage gate on `app/domain` + `app/features`.

---

## 2026-06-10

The Document Intelligence backend was implemented by parallel Opus agents over a hand-written spine
(settings, ORM, protocols, DI container, tracing, schemas, test fakes), then integrated and put through a
two-reviewer adversarial pass. See the [build & review log](architecture/backend-review-log.md).

**Added**

- The verified [research sweep](research/index.md): 18 numbered deep-dives (extraction, OAuth, NL→SQL,
  quant metrics, the OpenAI surface, …) plus the 5-part agent-memory survey — the source-checked basis for
  every architectural choice.
- The backend itself: FastAPI + Python 3.12, fully-local Docker Compose (`db` + `api` + `worker`),
  TimescaleDB hypertables + pgvector, SQLAlchemy 2 async + Alembic, the `dependency-injector` container, and
  the classify → extract (3× vote) → verify → resolve pipeline with traces/`llm_calls` recorded.
- A sample corpus of **120 synthetic documents** + `manifest.json` ground truth (factsheets / statements /
  estimate emails, including adversarial fixtures), and the eval harness behind the model-comparison table.

**Changed**

- Architecture iterated v1 → v3: the **FastAPI / Python pivot** (over a serverless Node variant), fully-local
  Compose with a long-running worker + Postgres queue, observability promoted to a product feature, and the
  **OpenAI-only** LLM layer locked behind the thin `LLMClient` seam.

**Fixed** (the first adversarial review — 1 ship-blocker, 2 criticals, 1 high, all proven with failing tests)

- **Ship-blocker:** first upload/sync failed to enqueue on a fresh deploy (the Procrastinate schema was never
  installed) → an idempotent `queue_schema` guard.
- **Critical:** the SQL agent's allowlist was bypassable via `query_to_xml(...)` (reading password hashes)
  → blocklisted the dynamic-SQL family **and** added a real `docintel_readonly` NOLOGIN role; every agent
  query runs under `SET LOCAL ROLE`.
- **Critical:** entity resolution silently auto-merged different funds → `similarity()` now caps below AUTO
  whenever token sets differ (precision-first), comparing base-to-base names.
- **High:** a fact could be `verified` while its own quote contradicted the value → `value_matches_quote`
  now scans every number token in a prose quote.
