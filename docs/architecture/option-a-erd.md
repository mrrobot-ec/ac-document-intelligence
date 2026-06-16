# Option A — Database ERD (v3)

Mermaid renders on GitHub — paste the diagram into the project README. Conventions: all PKs are `uuid` (or `bigint identity` on hypertables), timestamps are `timestamptz`, money/returns are `numeric`. Tables marked ⏱ are TimescaleDB hypertables (append-only telemetry); `doc_chunks.embedding` is pgvector.

```mermaid
erDiagram
    %% ── Ingestion ──────────────────────────────────────────────
    google_connections {
        uuid id PK
        text refresh_token_enc "AES-256-GCM"
        text granted_scopes
        text watch_folder_id
        text status "active|stale"
        timestamptz created_at
    }
    documents {
        uuid id PK
        uuid connection_id FK "null for uploads"
        text drive_file_id "uniq, null for uploads"
        text name
        text mime_type
        text md5
        bigint size_bytes
        text source "drive|upload"
        bytea blob "or data/ path ref"
        text doc_type "factsheet|statement|estimate_email|returns_csv"
        text status "discovered..ready|needs_review|needs_ocr|error"
        text error
        timestamptz modified_at
        timestamptz created_at
    }
    pipeline_events {
        bigint id PK "hypertable ⏱"
        uuid document_id FK
        text stage
        text status
        jsonb detail
        timestamptz at
    }
    doc_chunks {
        uuid id PK
        uuid document_id FK
        int page
        text text
        vector embedding "pgvector"
    }

    %% ── Entities & facts ───────────────────────────────────────
    funds {
        uuid id PK
        text canonical_name
        text manager
        text strategy
        date inception_date
    }
    fund_share_classes {
        uuid id PK
        uuid fund_id FK
        text share_class
        text currency
    }
    fund_aliases {
        uuid id PK
        uuid fund_id FK
        text alias
        uuid source_document_id FK
        text decided_by "exact|fuzzy|llm|user"
    }
    monthly_returns {
        uuid id PK
        uuid share_class_id FK
        int year
        int month
        numeric return_decimal
        boolean is_estimate
        text status "verified|flagged|mismatch"
        text flag_reason
        int vote_agreement "of 3"
        uuid source_document_id FK
        int source_page
        text source_quote
        text confidence "high|medium|low"
        numeric logprob_confidence "GPT logprobs signal"
        uuid superseded_by FK "newer doc wins"
        uuid extraction_call_id FK "llm_calls"
    }
    fund_facts {
        uuid id PK
        uuid fund_id FK
        text key "management_fee_pct, lockup_months, aum_usd, ..."
        text value_text
        numeric value_numeric
        date as_of_date
        text status
        text flag_reason
        uuid source_document_id FK
        int source_page
        text source_quote
        text confidence
        uuid extraction_call_id FK
    }
    review_items {
        uuid id PK
        text kind "field|merge"
        uuid ref_id "monthly_returns|fund_facts|alias suggestion"
        text failing_check
        jsonb suggested_value
        text resolution "accepted|corrected|rejected"
        jsonb corrected_value
        timestamptz resolved_at
    }

    %% ── Ask ────────────────────────────────────────────────────
    conversations {
        uuid id PK
        timestamptz created_at
    }
    messages {
        uuid id PK
        uuid conversation_id FK
        text role "user|assistant"
        text content
        uuid trace_id FK "the ⓘ link"
        timestamptz created_at
    }
    message_claims {
        uuid id PK
        uuid message_id FK
        text claim_text
        text ref_kind "return|fact|chunk"
        uuid monthly_return_id FK "nullable"
        uuid fund_fact_id FK "nullable"
        uuid doc_chunk_id FK "nullable"
        text status "grounded|unverified"
    }

    %% ── Observability ──────────────────────────────────────────
    traces {
        uuid id PK
        text kind "pipeline|ask|eval"
        uuid ref_id "document|message|eval_run"
        text status
        timestamptz started_at
        timestamptz finished_at
    }
    spans {
        bigint id PK "hypertable ⏱"
        uuid trace_id FK
        bigint parent_id FK
        text name "classify|extract_grid|verify|sql_attempt|..."
        timestamptz started_at
        int duration_ms
        jsonb attrs
    }
    llm_calls {
        bigint id PK "hypertable ⏱"
        bigint span_id FK
        text purpose
        text provider "openai"
        text model
        text prompt_version "content hash"
        int input_tokens
        int output_tokens
        int cached_tokens
        numeric cost_usd
        int latency_ms
        text status
        text error
        timestamptz at
    }

    %% ── Evals ──────────────────────────────────────────────────
    eval_runs {
        uuid id PK
        text suite
        jsonb prompt_versions
        jsonb scores "aggregates"
        timestamptz started_at
    }
    eval_results {
        uuid id PK
        uuid run_id FK
        uuid document_id FK
        text field
        jsonb expected
        jsonb got
        text comparator "numeric_tol|fuzzy|exact"
        boolean pass
        jsonb detail
    }

    %% ── Relationships ──────────────────────────────────────────
    google_connections ||--o{ documents : "syncs"
    documents ||--o{ pipeline_events : "emits"
    documents ||--o{ doc_chunks : "chunked into"
    documents ||--o{ fund_aliases : "named in"
    documents ||--o{ monthly_returns : "provenance"
    documents ||--o{ fund_facts : "provenance"
    funds ||--o{ fund_share_classes : "has"
    funds ||--o{ fund_aliases : "aka"
    funds ||--o{ fund_facts : "described by"
    fund_share_classes ||--o{ monthly_returns : "earns"
    monthly_returns ||--o| monthly_returns : "superseded_by"
    review_items }o--|| monthly_returns : "flags (kind=field)"
    review_items }o--|| fund_facts : "flags (kind=field)"
    conversations ||--o{ messages : "contains"
    messages ||--o{ message_claims : "grounds"
    message_claims }o--o| monthly_returns : "cites"
    message_claims }o--o| fund_facts : "cites"
    message_claims }o--o| doc_chunks : "cites"
    traces ||--o{ spans : "contains"
    spans ||--o{ spans : "parent of"
    spans ||--o{ llm_calls : "makes"
    messages }o--|| traces : "ⓘ opens"
    documents }o--o{ traces : "pipeline runs (kind=pipeline)"
    eval_runs ||--o{ eval_results : "scores"
    eval_results }o--|| documents : "against golden"
    monthly_returns }o--|| llm_calls : "extracted by"
    fund_facts }o--|| llm_calls : "extracted by"
```

## Constraints & indexes that matter

| Where | Constraint / index | Why |
|---|---|---|
| `documents` | `UNIQUE (drive_file_id, md5)` partial (`drive_file_id IS NOT NULL`) | sync idempotency / dedup |
| `monthly_returns` | `UNIQUE (share_class_id, year, month) WHERE superseded_by IS NULL` | one live value per class-month; history preserved |
| `fund_facts` | `UNIQUE (fund_id, key, as_of_date)` | one fact per key per as-of |
| `fund_aliases` | `UNIQUE (lower(alias))` | alias lookups during ER |
| `spans`, `llm_calls`, `pipeline_events` | hypertable on time column + continuous aggregates (cost/day, p95 stage latency, auto-verified %/day) | observability dashboards |
| `doc_chunks.embedding` | pgvector index (`vectorscale` DiskANN at scale; flat/HNSW fine at demo size — say so in README) | `search_documents` fallback |
| Ask role | dedicated Postgres role with `SELECT`-only on business tables, `statement_timeout='5s'` | NL→SQL guardrail backstop |

## Flow in one sentence per subsystem
**Ingest**: `google_connections → documents → pipeline_events` (queue jobs keyed by `documents.id`). **Extract**: each LLM pass = `llm_calls` row under a `spans` tree in a `traces(kind=pipeline)`; outputs land in `monthly_returns`/`fund_facts` with document+page+quote provenance and the `extraction_call_id` back-link. **Verify/Review**: failed checks create `review_items` pointing at the offending row. **Ask**: `messages.trace_id` is the ⓘ; every claim in an answer is a `message_claims` row pointing at the exact return/fact/chunk it cites. **Evals**: `eval_runs/eval_results` scored against the generator's manifest ground truth, sliceable by `llm_calls.prompt_version`.
