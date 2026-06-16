# Classes — ORM & services

> Derived from `backend/app/adapters/orm.py` (models), `backend/app/core/container.py` (providers) and each `backend/app/features/*/service.py` constructor + public methods, read on 2026-06-12.

Two diagrams: the **ORM mixin/inheritance shape** (which tables carry timestamps and provenance), and the **DI container + feature services** (constructor dependencies + the key public methods of each service).

## ORM models — inheritance & mixins

`Base` is the SQLAlchemy `DeclarativeBase`. `TimestampMixin` adds `created_at`; `ProvenanceMixin` adds the per-field provenance columns (`source_page`, `source_quote`, `confidence`, `logprob_confidence`, `status`, `flag_reason`). Only the two extraction-fact tables (`MonthlyReturn`, `FundFact`) mix in provenance. The diagram shows the inheritance plus the load-bearing relationships; per-column detail lives in the [ERD](erd.md).

```mermaid
classDiagram
    class Base
    class TimestampMixin {
        +datetime created_at
    }
    class ProvenanceMixin {
        +int source_page
        +str source_quote
        +str confidence
        +str status
        +str flag_reason
    }

    class Document {
        +uuid id
        +str source
        +str doc_type
        +str status
        +uuid superseded_by
    }
    class DocChunk {
        +uuid id
        +int page
        +Vector embedding
    }
    class PipelineEvent {
        +int id
        +datetime at
        +str stage
        +str status
    }
    class Fund {
        +uuid id
        +str canonical_name
        +str strategy
    }
    class FundShareClass {
        +uuid id
        +str share_class
        +str currency
    }
    class FundAlias {
        +uuid id
        +str alias
        +str decided_by
    }
    class MonthlyReturn {
        +uuid id
        +int year
        +int month
        +Numeric return_decimal
        +bool is_estimate
        +uuid superseded_by
    }
    class FundFact {
        +uuid id
        +str key
        +Numeric value_numeric
        +str value_text
    }
    class ReviewItem {
        +uuid id
        +str kind
        +str ref_table
        +uuid ref_id
        +str resolution
    }
    class Conversation
    class Message {
        +uuid id
        +str role
        +str content
        +uuid trace_id
    }
    class MessageClaim {
        +uuid id
        +str ref_kind
        +str status
    }
    class Memory {
        +uuid id
        +str scope_type
        +str fact_text
        +datetime valid_to
        +uuid superseded_by
    }
    class Trace {
        +uuid id
        +str kind
        +str status
    }
    class Span {
        +int id
        +datetime started_at
        +int parent_id
        +str name
    }
    class LLMCall {
        +int id
        +datetime at
        +str purpose
        +Numeric cost_usd
    }

    Base <|-- Document
    Base <|-- DocChunk
    Base <|-- PipelineEvent
    Base <|-- Fund
    Base <|-- FundShareClass
    Base <|-- FundAlias
    Base <|-- MonthlyReturn
    Base <|-- FundFact
    Base <|-- ReviewItem
    Base <|-- Conversation
    Base <|-- Message
    Base <|-- MessageClaim
    Base <|-- Memory
    Base <|-- Trace
    Base <|-- Span
    Base <|-- LLMCall

    TimestampMixin <|.. Document
    TimestampMixin <|.. Fund
    TimestampMixin <|.. FundAlias
    TimestampMixin <|.. MonthlyReturn
    TimestampMixin <|.. FundFact
    TimestampMixin <|.. ReviewItem
    TimestampMixin <|.. Conversation
    TimestampMixin <|.. Message
    TimestampMixin <|.. Memory
    ProvenanceMixin <|.. MonthlyReturn
    ProvenanceMixin <|.. FundFact

    Document "1" --> "*" DocChunk
    Document "1" --> "*" PipelineEvent
    Fund "1" --> "*" FundShareClass
    Fund "1" --> "*" FundAlias
    Fund "1" --> "*" FundFact
    FundShareClass "1" --> "*" MonthlyReturn
    Conversation "1" --> "*" Message
    Message "1" --> "*" MessageClaim
    Message "1" --> "*" Memory : source
    Trace "1" --> "*" Span
    Trace "1" --> "*" Message : ask trace
```

*(Memo-Builder ORM classes — `Dataset`, `UniverseFund`, `UniverseReturn`, `Benchmark`, `BenchmarkReturn`, `MetricFact`, `Mandate`, `Screening`, `Memo`, `MemoClaim`, `MemoClaimRef`, `UniverseWatch` — also derive from `Base` (+ `TimestampMixin` on most; `BenchmarkReturn` is `Base`-only). They are shown in full in the [ERD](erd.md); omitted here to keep the inheritance picture legible. `GoogleConnection` (Ingestion; `Base` + `TimestampMixin`) is likewise not drawn. `EvalRun`/`EvalResult` derive from `Base` only.)*

## DI container & feature services

The `Container` (dependency-injector) owns singletons for the engine, session factory, and the four `Protocol` seams (`LLMClient`, `DriveClient`, `BlobStore`, `Clock`). Each service is constructed from a subset of those providers. Constructor params and public methods below are taken verbatim from each service's `__init__` and `async def` signatures.

```mermaid
classDiagram
    class Container {
        +Singleton settings
        +Singleton engine
        +Singleton session_factory
        +Singleton clock
        +Singleton blobs
        +Singleton llm
        +Singleton drive
    }

    class IngestionService {
        +sessionfactory, drive, blobs, clock, settings, enqueue
        +connect_url(state) str
        +handle_callback(code) uuid
        +sync_once() SyncReport
        +upload(data, name, mime) uuid
        +list_documents(...) dict
        +reprocess(document_id)
    }
    class PipelineService {
        +sessionfactory, llm, blobs, settings, clock
        +process_document(document_id)
        -classify / extract_all / merge_grid
        -verify_cells / resolve_entity / persist
    }
    class AskService {
        +sessionfactory, llm, settings, enqueue_memories
        +answer(question, conversation_id) AskAnswer
        +build_schema_prompt(session) str
        -recall_block / enqueue_extraction
    }
    class MemoryService {
        +sessionfactory, llm
        +recall(scopes, query_text, as_of, limit)
        +remember(scope_type, scope_id, facts, ...)
        +extract(turn_text, model)
        +list_memories(...) MemoryListResponse
        +correct(memory_id)
    }
    class FundsService {
        +sessionfactory
        +returns_pivot(...)
        +list_funds(...)
        +get_fund(fund_id) FundProfile
        +fund_returns(...)
    }
    class ReviewService {
        +sessionfactory
        +list_items(unresolved_only) list
        +stats() dict
        +resolve(item_id, action, corrected_value)
    }
    class ObservabilityService {
        +sessionfactory, poll_interval, max_iterations
        +pipeline() dict
        +llm() dict
        +evals() dict
        +stream_events(...) AsyncIterator
    }
    class UniverseService {
        +sessionfactory, llm, blobs, clock
        +create_from_upload(data, name) uuid
        +process_dataset(dataset_id)
        +confirm_mapping(dataset_id, mapping, ...)
        +list_datasets() DatasetList
        +get_dataset(dataset_id) DatasetDetail
    }

    class LLMClient {
        <<Protocol>>
        +extract_structured(...)
        +embed(texts)
        +tool_turn(...)
    }
    class DriveClient {
        <<Protocol>>
    }
    class BlobStore {
        <<Protocol>>
    }
    class Clock {
        <<Protocol>>
    }

    Container ..> LLMClient : llm provides
    Container ..> DriveClient : drive provides
    Container ..> BlobStore : blobs provides
    Container ..> Clock : clock provides

    Container --> IngestionService : session_factory, drive, blobs, clock, settings
    Container --> PipelineService : session_factory, llm, blobs, settings, clock
    Container --> AskService : session_factory, llm, settings
    Container --> MemoryService : session_factory, llm
    Container --> FundsService : session_factory
    Container --> ReviewService : session_factory
    Container --> ObservabilityService : session_factory
    Container --> UniverseService : session_factory, llm, blobs, clock

    AskService --> MemoryService : builds (recall + enqueue)
    IngestionService ..> PipelineService : enqueue process_document
    AskService ..> MemoryService : enqueue extract_memories
```

**Notes from the code.** `AskService` constructs its own `MemoryService(session_factory, llm)` from the deps it already holds — no extra provider wiring — and takes an injectable `enqueue_memories` (defaults to the real deferral, like `IngestionService` takes `enqueue`). `MemoryService` deliberately has **no `clock`**: both temporal paths read DB `now()` so a superseded row's `valid_to` and its replacement's `created_at` sit on one exact bi-temporal seam. The cross-process task glue (`pipeline.tasks`, `memory.tasks`, `universe.tasks`) builds these services from a lazily-cached `Container` so the long-lived worker reuses one engine/pool.
