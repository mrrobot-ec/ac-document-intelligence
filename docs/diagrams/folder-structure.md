# Folder structure

> Derived from the live repository tree (`find`, 2–3 levels) and per-package responsibilities read from the source on 2026-06-12. Test directories, `__pycache__`, `node_modules`, `.next`, `site/` and build artifacts are omitted.

The backend is one Python package with **vertical slices** under `features/`; each slice owns its routes, service and read-models. The frontend mirrors the slices as screens. The enforced import rule (bottom of page) is what keeps business logic independent of I/O.

```text
ultimate-rag/
├── docker-compose.yml          # web · api · worker · db (TimescaleDB+pgvector); host ports parametrized
├── mkdocs.yml                  # this documentation site (strict build)
├── README.md                   # product thesis + quickstart
│
├── backend/                    # Python 3.12, uv-managed, one package
│   ├── entrypoint.sh           # role dispatch (api|worker): migrate + queue schema, then exec
│   ├── alembic/                # migrations; 0001_initial builds schema from ORM metadata,
│   │                           #   creates hypertables + docintel_readonly role
│   └── app/
│       ├── api.py              # FastAPI assembly: wire container, CORS, mount FEATURE_ROUTERS, lifespan
│       ├── worker.py           # Procrastinate consumer + Drive poller (the only long-running consumer)
│       ├── export_openapi.py   # dumps openapi.json (consumed by the frontend codegen + docs)
│       │
│       ├── adapters/           # the ONLY code that talks to the outside world (Protocol impls)
│       │   ├── orm.py          #   SQLAlchemy 2.0 models — every table (see ERD)
│       │   ├── protocols.py    #   LLMClient / DriveClient / BlobStore / Clock seams
│       │   ├── llm.py          #   OpenAILLMClient (extract_structured / embed / tool_turn)
│       │   ├── drive.py        #   GoogleDriveClient (oauth / list / download)
│       │   ├── blobs.py        #   FsBlobStore (document/CSV bytes on disk)
│       │   ├── clock.py        #   SystemClock
│       │   └── crypto.py       #   refresh-token encryption (AES-GCM)
│       │
│       ├── core/               # cross-cutting wiring (no business logic)
│       │   ├── container.py    #   dependency-injector Container + WIRE_MODULES
│       │   ├── settings.py     #   pydantic-settings (one Settings object) + SINGLE_TENANT_USER_ID
│       │   ├── tracing.py      #   start_trace / span / record_llm_call helpers
│       │   ├── errors.py       #   AppError hierarchy → problem-details middleware
│       │   └── queue_schema.py #   idempotent Procrastinate schema apply
│       │
│       ├── domain/             # PURE logic — imports NOTHING from app/ except domain/
│       │   ├── verification.py #   quote_in_text, value_matches_quote, YTD ∏(1+mᵢ)−1, sanity
│       │   ├── normalization.py#   fund-name fingerprint, share-class/currency tokens
│       │   ├── matching.py     #   ER scoring + AUTO/GRAY/REJECT decision thresholds
│       │   ├── sqlguard.py     #   sqlglot: single SELECT, table allowlist, LIMIT clamp
│       │   ├── confidence.py   #   logprob→confidence combination
│       │   ├── memory_math.py  #   dedup_key + hybrid memory_score (relevance/recency/importance)
│       │   ├── metrics.py      #   Memo-Builder performance metrics (parallel workstream)
│       │   └── csv_normalize.py#   Memo-Builder CSV cell normalization (parallel workstream)
│       │
│       ├── schemas/            # Pydantic extraction schemas (FundIdentity, ReturnsGrid, ...)
│       │   └── extraction.py
│       │
│       └── features/           # vertical slices: routes + service (+ tasks/read_models)
│           ├── ingestion/      #   Drive OAuth, folder sync, upload → documents + enqueue
│           ├── pipeline/       #   classify→extract→vote→verify→resolve→persist; prompts; tasks
│           ├── review/         #   review-queue list/stats/resolve
│           ├── funds/          #   read-side: returns pivot, fund list/profile/returns
│           ├── ask/            #   NL→SQL agent: schema prompt, tool loop, grounding
│           ├── memory/         #   recall + remember (extract/consolidate); extract_memories task
│           ├── search/         #   semantic chunk search (routes only)
│           ├── observability/  #   telemetry read-side: pipeline/llm/evals dashboards + SSE
│           ├── evals/          #   golden-corpus runner + comparators (extraction accuracy)
│           └── universe/       #   Memo-Builder B1: CSV dataset ingestion (parallel workstream)
│
├── frontend/                   # Next.js 16, React 19, Tailwind v4, typed openapi-fetch client
│   └── src/
│       ├── app/
│       │   └── (screens)/      #   one folder per screen: documents · returns · review ·
│       │                       #     funds · ask · observability
│       ├── components/         #   per-slice UI + shared: shell, patterns, trace (ⓘ drawer)
│       ├── lib/
│       │   ├── api/            #   generated client + schema.d.ts + TanStack Query hooks
│       │   ├── live.ts         #   SSE subscription (observability stream)
│       │   └── format.ts       #   number/date formatting
│       └── data/               #   bundled SP500-TR benchmark series
│
├── docs/                       # this site's content (mkdocs docs_dir)
│   ├── architecture/           #   design ADRs + design-time ERD (historical)
│   ├── diagrams/               #   THIS pack — current-code diagrams
│   ├── research/               #   18 numbered research docs + 5 memory surveys
│   ├── runbooks/               #   operational guides
│   ├── screenshots/            #   product screenshots
│   └── reference/              #   openapi.json (copied artifact) + Swagger page
│
├── sample-data/                # generated 120-PDF corpus + ground truth (evals)
│   └── generated/{pdfs,extras}
└── tools/
    └── generate-docs/          # Node/Playwright synthetic-document generator
```

## The one enforced import rule

From `architecture/code-architecture.md` — a ~10-line import check in CI enforces a strict one-way dependency:

- **`domain/` imports nothing but `domain/`.** Pure logic — quote matching, fingerprinting, ER thresholds, SQL guarding, memory math — testable with no DB and no network.
- **`features/` import `domain/` + `adapters/`** (and `core/` wiring). Each slice's service holds its own SQLAlchemy queries; there is no repository-interface-per-table.
- **`adapters/` import neither `features/` nor `domain/` business logic.** They are the only code that talks to the outside world, behind `typing.Protocol` seams the container wires.
- **Routes stay thin:** parse → call service → serialize. Cross-process task glue (`*/tasks.py`) builds services from a lazily-cached `Container`.

That single rule delivers the clean-architecture benefit — business logic independent of I/O — without layers of interfaces. The `(parallel workstream)` markers above flag the Memo-Builder source and the two domain metrics modules, which are documented here but owned by a separate workstream.
