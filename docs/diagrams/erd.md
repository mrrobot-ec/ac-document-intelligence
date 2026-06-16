# ERD — current schema

> Derived from `backend/app/adapters/orm.py` and the hypertable / readonly-role definitions in `backend/alembic/versions/0001_initial.py`, read on 2026-06-12. This is the live schema, including the `memories` table and the Memo-Builder (Option B) tables — it supersedes the design-time `architecture/option-a-erd.md`.

The diagram shows every table the ORM declares, grouped by slice. To stay readable each entity lists its **primary key, foreign keys, and the 3–5 most semantic columns** — not the full column set (timestamps, provenance columns, vote/confidence scalars and JSONB blobs are deliberately elided; read `orm.py` for the exhaustive list). Cross-telemetry references (`parent_id`, `span_id`, `extraction_call_id`) are plain `bigint` columns, **not** DB foreign keys, because the telemetry tables are TimescaleDB hypertables — see the legend.

```mermaid
erDiagram
    %% ── Ingestion ──────────────────────────────────────────────
    google_connections {
        uuid id PK
        bytea refresh_token_enc "encrypted refresh token"
        text watch_folder_id
        text status "active | stale"
    }
    documents {
        uuid id PK
        uuid connection_id FK "null for uploads"
        uuid superseded_by FK "self → documents.id"
        text source "drive | upload"
        text doc_type "factsheet | statement | ..."
        text status "discovered..ready | needs_review | error"
    }
    doc_chunks {
        uuid id PK
        uuid document_id FK
        int page
        text text
        vector embedding "pgvector 1536"
    }
    pipeline_events {
        bigint id PK "hypertable"
        timestamptz at PK "partition key"
        uuid document_id FK
        text stage
        text status "started | finished | failed"
    }

    %% ── Entities & facts ───────────────────────────────────────
    funds {
        uuid id PK
        text canonical_name
        text manager
        text strategy
    }
    fund_share_classes {
        uuid id PK
        uuid fund_id FK
        text share_class "A | I | ''"
        text currency "USD"
    }
    fund_aliases {
        uuid id PK
        uuid fund_id FK
        uuid source_document_id FK
        text alias
        text decided_by "exact | fuzzy | llm | user"
    }
    monthly_returns {
        uuid id PK
        uuid share_class_id FK
        uuid source_document_id FK
        uuid superseded_by FK "self → monthly_returns.id"
        numeric return_decimal "fraction, 0.0124 = 1.24%"
        text status "verified | flagged | mismatch"
    }
    fund_facts {
        uuid id PK
        uuid fund_id FK
        uuid source_document_id FK
        text key "management_fee_pct | lockup_months | ..."
        numeric value_numeric
        text value_text
    }
    review_items {
        uuid id PK
        text kind "field | merge"
        text ref_table "monthly_returns | fund_facts | fund_aliases | memories"
        uuid ref_id "soft ref (polymorphic)"
        text failing_check
        text resolution "accepted | corrected | rejected"
    }

    %% ── Ask ────────────────────────────────────────────────────
    conversations {
        uuid id PK
        text title
    }
    messages {
        uuid id PK
        uuid conversation_id FK
        uuid trace_id FK "ask trace"
        text role "user | assistant"
        text content
    }
    message_claims {
        uuid id PK
        uuid message_id FK
        uuid monthly_return_id FK
        uuid fund_fact_id FK
        uuid doc_chunk_id FK
        text status "grounded | unverified"
    }

    %% ── Memory ─────────────────────────────────────────────────
    memories {
        uuid id PK
        uuid source_message_id FK
        uuid source_claim_id FK
        uuid superseded_by FK "self → memories.id"
        text scope_type "user | conversation | global"
        text fact_text
        timestamptz valid_to "NULL = live"
    }

    %% ── Memo Builder (Option B) ────────────────────────────────
    universe_watch {
        uuid id PK
        uuid connection_id FK "unique per connection"
        text folder_id
        text folder_name
    }
    datasets {
        uuid id PK
        uuid supersedes FK "self → datasets.id"
        text source "drive | upload"
        text status "received..validated | blocked | ready"
        jsonb mapping_json
    }
    universe_funds {
        uuid id PK
        uuid dataset_id FK
        text name
        text strategy
        int source_row
    }
    universe_returns {
        uuid id PK
        uuid universe_fund_id FK
        date month "first-of-month"
        numeric return_decimal
        text raw_value "verbatim CSV cell"
    }
    benchmarks {
        uuid id PK
        text series "SP500TR | AGG | DGS3MO"
        text source "fred | yahoo | snapshot"
    }
    benchmark_returns {
        uuid id PK
        uuid benchmark_id FK
        date month
        numeric return_decimal
    }
    metric_facts {
        uuid id PK
        uuid universe_fund_id FK
        uuid benchmark_id FK
        uuid run_id "metrics run grouping"
        text metric
        numeric value
    }
    mandates {
        uuid id PK
        uuid dataset_id FK
        jsonb params
    }
    screenings {
        uuid id PK
        uuid mandate_id FK
        uuid universe_fund_id FK
        bool passed
    }
    memos {
        uuid id PK
        uuid mandate_id FK
        uuid trace_id FK
        text model
        jsonb sections
    }
    memo_claims {
        uuid id PK
        uuid memo_id FK
        text section
        text claim_text
        text status "verified | mismatch | unverified | sourced | opinion"
    }
    memo_claim_refs {
        uuid id PK
        uuid claim_id FK
        uuid metric_fact_id FK
        uuid universe_return_id FK
        uuid universe_fund_id FK "nullable"
        uuid benchmark_id FK
        text ref_type "fact | field | benchmark"
    }

    %% ── Observability ──────────────────────────────────────────
    traces {
        uuid id PK
        text kind "pipeline | ask | eval"
        uuid ref_id "soft ref to the subject"
        text status "running | ok | error"
    }
    spans {
        bigint id PK "hypertable"
        timestamptz started_at PK "partition key"
        uuid trace_id FK
        bigint parent_id "soft ref (hypertable)"
        text name
    }
    llm_calls {
        bigint id PK "hypertable"
        timestamptz at PK "partition key"
        bigint span_id "soft ref (hypertable)"
        text purpose
        text model
        numeric cost_usd
    }

    %% ── Evals ──────────────────────────────────────────────────
    eval_runs {
        uuid id PK
        text suite
        text model
        jsonb scores
    }
    eval_results {
        uuid id PK
        uuid run_id FK
        uuid document_id FK
        text field
        bool passed
    }

    %% ── Relationships ──────────────────────────────────────────
    google_connections |o--o{ documents : "owns (drive)"
    google_connections ||--o| universe_watch : "watched folder"
    documents ||--o{ doc_chunks : "chunked into"
    documents ||--o{ pipeline_events : "emits"
    documents ||--o| documents : "superseded_by"

    funds ||--o{ fund_share_classes : "has"
    funds ||--o{ fund_aliases : "known as"
    funds ||--o{ fund_facts : "described by"
    fund_share_classes ||--o{ monthly_returns : "reports"
    monthly_returns ||--o| monthly_returns : "superseded_by"
    documents ||--o{ monthly_returns : "source of"
    documents ||--o{ fund_facts : "source of"
    documents ||--o{ fund_aliases : "first seen in"

    conversations ||--o{ messages : "contains"
    messages ||--o{ message_claims : "grounds"
    traces |o--o{ messages : "traced by"
    monthly_returns |o--o{ message_claims : "cited by"
    fund_facts |o--o{ message_claims : "cited by"
    doc_chunks |o--o{ message_claims : "cited by"

    messages |o--o{ memories : "extracted from"
    message_claims |o--o{ memories : "provenance"
    memories ||--o| memories : "superseded_by"

    datasets ||--o{ universe_funds : "contains"
    datasets ||--o| datasets : "supersedes"
    datasets ||--o{ mandates : "scoped by"
    universe_funds ||--o{ universe_returns : "monthly cells"
    universe_funds ||--o{ metric_facts : "computed for"
    universe_funds ||--o{ screenings : "screened"
    benchmarks ||--o{ benchmark_returns : "monthly series"
    benchmarks |o--o{ metric_facts : "compared to"
    mandates ||--o{ screenings : "applies"
    mandates ||--o{ memos : "drafts"
    memos ||--o{ memo_claims : "asserts"
    memo_claims ||--o{ memo_claim_refs : "backed by"
    metric_facts ||--o{ memo_claim_refs : "evidence"
    universe_returns ||--o{ memo_claim_refs : "evidence"
    universe_funds |o--o{ memo_claim_refs : "evidence"
    benchmarks ||--o{ memo_claim_refs : "evidence"
    traces ||--o{ memos : "traced by"

    traces ||--o{ spans : "groups"
    eval_runs ||--o{ eval_results : "scores"
    documents |o--o{ eval_results : "graded against"
```

## Legend & schema notes

**Hypertables (TimescaleDB, append-only telemetry).** `0001_initial.py` calls `create_hypertable` on three tables — they carry a composite `(id, time)` primary key because Timescale requires the partitioning column in every unique/primary key:

| Table | Partition column | Notes |
|---|---|---|
| `pipeline_events` | `at` | per-stage ingestion events |
| `spans` | `started_at` | trace spans; `parent_id` is an app-maintained `bigint`, not a FK |
| `llm_calls` | `at` | one row per model call; `span_id` is an app-maintained `bigint`, not a FK |

A continuous aggregate `llm_cost_daily` (cost/day per model) is created best-effort over `llm_calls` by the migration, but **nothing in the app reads it** yet — `ObservabilityService.llm()` always aggregates live with `date_trunc('day', at)` over `llm_calls`. On plain Postgres (no TimescaleDB) all three hypertables degrade to regular tables; the live `date_trunc` path is unaffected.

**Soft (non-FK) references.** Because the telemetry tables are hypertables, `monthly_returns.extraction_call_id` and `fund_facts.extraction_call_id` reference `llm_calls.id` as plain `bigint`s. `review_items.ref_id`, `traces.ref_id` and `datasets.current_metrics_run_id`/`metric_facts.run_id` are likewise polymorphic UUIDs with no DB-level FK — referential integrity is maintained in app code.

**Partial-unique indexes (the append + supersede invariant).** Two partial-unique indexes enforce "at most one live row":

| Index | On | Predicate | Caveat |
|---|---|---|---|
| `uq_live_return` | `monthly_returns(share_class_id, year, month)` | `WHERE superseded_by IS NULL` | one live return per (share class, month); corrected rows point `superseded_by` at their replacement |
| `uq_memory_live` | `memories(scope_type, scope_id, subject, predicate)` | `WHERE valid_to IS NULL` | **NULL caveat:** Postgres treats NULLs as distinct, so this only bites when all four key columns are non-NULL (`scope_id` is NULL for global scope; `subject`/`predicate` are nullable). It is a race backstop only — the real dedup is app-level via `app.domain.memory_math.dedup_key`. |

Other uniqueness: `uq_documents_drive_md5` (partial, `WHERE drive_file_id IS NOT NULL`), `uq_share_class`, `uq_fund_fact`, `uq_fund_alias_lower` (functional, `lower(alias)`), `uq_universe_return`, `uq_benchmark_return`.

**Least-privilege read role.** As provisioned by the migration (prod), `docintel_readonly` (NOLOGIN) is granted `SELECT` on six business tables — `funds`, `fund_share_classes`, `monthly_returns`, `fund_facts`, `documents`, `fund_aliases` — and nothing else, so `memories` and all telemetry/Memo-Builder tables are unreadable by the NL→SQL path even if the static SQL guard were bypassed. The Ask agent runs every generated query under `SET LOCAL ROLE docintel_readonly`. (In test DBs, `tests/conftest.py` additionally grants the role `SELECT` on six Memo-Builder tables — `datasets`, `universe_funds`, `universe_returns`, `benchmarks`, `benchmark_returns`, `metric_facts` — so the prod-role guarantee is narrower in the test fixture.)
