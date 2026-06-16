# System — container view

> Derived from `docker-compose.yml`, `backend/entrypoint.sh`, `backend/app/api.py`, `backend/app/worker.py` and `backend/app/core/container.py`, read on 2026-06-12. Ports, env vars and the boot sequence are taken verbatim from those files.

Four containers: a Next.js **web** app, a FastAPI **api**, a single long-running **worker**, and one **db** (TimescaleDB + pgvector). The browser talks only to the api; the api and worker both talk to the db and to OpenAI. Google Drive is optional. The api and worker share the same image (`backend/`); `entrypoint.sh` selects the role.

```mermaid
flowchart LR
    browser["Browser (allocator)"]
    drive["Google Drive<br/>(optional source)"]
    openai["OpenAI API<br/>(needs OPENAI_API_KEY)"]

    subgraph compose["docker compose stack"]
        direction LR
        web["web · Next.js<br/>host :3000 (WEB_PORT)<br/>NEXT_PUBLIC_API_BASE baked at build"]
        api["api · FastAPI / uvicorn<br/>host :8000 (API_PORT) → 8000<br/>routes under /api, /healthz, /docs"]
        worker["worker · Procrastinate consumer<br/>+ Drive poller (sync_once loop)"]
        db[("db · TimescaleDB pg17 + pgvector<br/>host :5433 (DB_PORT) → 5432<br/>db = docintel")]
    end

    browser -->|"HTTP (CORS: WEB_ORIGIN)"| api
    web -.->|"serves SPA to"| browser
    api -->|"SQLAlchemy asyncpg pool"| db
    worker -->|"SQLAlchemy asyncpg pool"| db
    worker <-->|"Procrastinate LISTEN / NOTIFY<br/>(job queue in Postgres)"| db
    api -->|"defer process_document /<br/>extract_memories jobs"| db
    api -->|"embeddings, classify/extract,<br/>NL→SQL tool loop"| openai
    worker -->|"pipeline extraction,<br/>memory extract/remember"| openai
    drive -.->|"poll + download<br/>(GoogleDriveClient)"| worker
```

## Who talks to whom

| Edge | Transport | Notes |
|---|---|---|
| browser → api | HTTPS/JSON | Only path from the browser. The api allows the single `WEB_ORIGIN` via CORS (`http://localhost:3000` by default). |
| web → browser | HTML/JS | `NEXT_PUBLIC_API_BASE` is **baked at build time** (build arg `API_BASE`, default `http://localhost:8000`) because the browser, not the container, calls the api. |
| api ↔ db | asyncpg (`DATABASE_URL`) | `create_async_engine` with `pool_size=10, max_overflow=5` (`container.py`). |
| worker ↔ db | asyncpg + Procrastinate (`QUEUE_DATABASE_URL`) | The queue lives in Postgres; the worker uses `LISTEN/NOTIFY` for instant job pickup (`run_worker_async(listen_notify=True)`). |
| api → queue | Procrastinate `defer_async` | The api enqueues `process_document` (on upload/sync) and `extract_memories` (after an answered Ask turn); it does not run them. |
| api / worker → OpenAI | HTTPS | Behind the `LLMClient` seam (`OpenAILLMClient`). **Both** roles need `OPENAI_API_KEY` (the api for the live Ask path + ingestion uploads; the worker for pipeline extraction and memory extract/remember). |
| Drive → worker | HTTPS (Google) | Optional. The worker's poller calls `IngestionService.sync_once()` every `drive_poll_seconds`; uploads work with no Drive connection at all. |

## Ports (compose defaults + local-dev overrides)

| Service | In-container | Host (default) | Override |
|---|---|---|---|
| api | 8000 | 8000 | `API_PORT` (and set `API_BASE` so the web build points at it) |
| web | 3000 | 3000 | `WEB_PORT` (and set `WEB_ORIGIN` so api CORS allows it) |
| db | 5432 | 5433 | `DB_PORT` |

Example alternate run (from the compose file's own comment):

```
API_PORT=8010 WEB_PORT=3001 \
  WEB_ORIGIN=http://localhost:3001 \
  API_BASE=http://localhost:8010 docker compose up --build
```

## Boot sequence (entrypoint.sh)

Both the api and worker roles run the **same bootstrap** before `exec`-ing their long-running process (so it becomes PID 1 and receives signals for clean shutdown):

1. `alembic upgrade head` — idempotent; no-ops when already at head. Creates the whole schema from ORM metadata, the `docintel_readonly` role, and (on TimescaleDB) the hypertables + `llm_cost_daily` continuous aggregate.
2. `python -m app.core.queue_schema` — applies the Procrastinate queue schema, **guarded** to run only when absent (Procrastinate's own `schema --apply` is not idempotent). Without it the first `defer()` on a fresh DB would fail.
3. `exec uvicorn app.api:app` (api) **or** `exec python -m app.worker` (worker).

The api boots even if feature modules are missing: router includes and the Procrastinate lifespan tolerate `ImportError` so `/healthz` and `/docs` are always up. The worker runs two coroutines concurrently — the Procrastinate worker and the Drive poller — and shuts both down gracefully on `SIGTERM`/`SIGINT`.
