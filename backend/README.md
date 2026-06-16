# DocIntel — Backend

FastAPI backend for **Document Intelligence**: connect Google Drive → watch a folder of
messy fund documents (PDF factsheets, HTML emails, CSVs) → LLM-extract structured data with
per-field provenance → verify fail-closed → browse / filter / query. See the full design in
[`docs/architecture/`](../docs/architecture/) — start with
[`option-a-document-intelligence.md`](../docs/architecture/option-a-document-intelligence.md)
and [`code-architecture.md`](../docs/architecture/code-architecture.md).

## Stack

| Layer | Choice |
|---|---|
| API + worker | FastAPI (Python 3.12, async) — one package, two processes |
| Database | `timescale/timescaledb-ha` (PostgreSQL 17 + TimescaleDB + pgvector) |
| Queue | Procrastinate (Postgres-native; LISTEN/NOTIFY pickup, retries, periodic tasks) |
| ORM / migrations | SQLAlchemy 2 (async) + Alembic |
| LLM | OpenAI only, behind a thin `LLMClient` seam (structured outputs, logprobs, caching) |
| Env / deps | `uv` (lockfile-driven) |
| Quality | `ruff` (lint+format), `mypy --strict` on `domain/`, `pytest` with a 100% coverage gate |

The `api` service is the **only** process with DB write access; the `worker` runs the
pipeline jobs and the 15s Drive poller. Architecture rationale (no-LangGraph, OpenAI-only,
extraction-first vs RAG, Timescale/pgvector honesty notes) lives in the docs above.

## One-command setup

From the **repository root** (not `backend/`):

```bash
cp .env.example .env          # set OPENAI_API_KEY (the only required value)
docker compose up --build     # db + api + worker; migrations run on api/worker start
# open http://localhost:8000/docs   (Swagger UI)   ·   GET /healthz → {"status":"ok"}
```

The compose DB publishes host port **5433**. The `api`/`worker` containers run
`alembic upgrade head` automatically before starting (see `entrypoint.sh`).

## Local development (without Docker for the app)

Run from `backend/` with uv on PATH (`export PATH="$HOME/.local/bin:$PATH"`):

```bash
make up          # start just the Postgres service
make migrate     # alembic upgrade head
make dev-api     # uvicorn with --reload on :8000
make dev-worker  # procrastinate consumer + Drive poller
```

## Make targets

| Target | What it does |
|---|---|
| `up` | `docker compose up -d db` — start the Postgres (TimescaleDB) service |
| `migrate` | `alembic upgrade head` |
| `dev-api` | Run the API with autoreload on `:8000` |
| `dev-worker` | Run the worker (procrastinate consumer + Drive poller) |
| `test` | `pytest -q` |
| `cov` | `pytest` with the 100% coverage gate on `domain` + `features` |
| `lint` | `ruff check app tests` |
| `type` | `mypy app/domain` |
| `eval` | Run the eval harness on a small sample (`--limit 3`) |
| `fmt` | `ruff check --fix` + `ruff format` |

## Environment variables

All settings are env-driven (pydantic-settings); the full template is
[`.env.example`](../.env.example) at the repo root. The DB URLs differ between local
(`localhost:5433`) and compose (`db:5432`, injected by `docker-compose.yml`).

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://postgres:postgres@localhost:5433/docintel` | App DB (async driver) |
| `QUEUE_DATABASE_URL` | `postgresql://postgres:postgres@localhost:5433/docintel` | Procrastinate DB (sync psycopg driver) |
| `OPENAI_API_KEY` | `sk-...` | **Required.** OpenAI API key |
| `MODEL_EXTRACT` | `gpt-5.4` | Extraction model (PDF/vision) |
| `MODEL_CLASSIFY` | `gpt-5.4-nano` | Classification / header mapping |
| `MODEL_AGENT` | `gpt-5.4-mini` | NL→SQL tool-calling agent |
| `MODEL_EMBED` | `text-embedding-3-small` | Embeddings for pgvector |
| `LLM_CONCURRENCY` | `8` | Global LLM concurrency cap |
| `GRID_VOTES` | `3` | Self-consistency votes per returns grid |
| `DOC_BUDGET_USD` | `0.50` | Per-document cost circuit breaker |
| `GOOGLE_CLIENT_ID` | _(empty)_ | Google OAuth client id (Drive optional; upload path works without it) |
| `GOOGLE_CLIENT_SECRET` | _(empty)_ | Google OAuth client secret |
| `GOOGLE_REDIRECT_URI` | `http://localhost:8000/api/google/callback` | OAuth redirect |
| `DRIVE_POLL_SECONDS` | `15` | Drive poller interval |
| `TOKEN_ENCRYPTION_KEY` | `00…00` (64 hex) | AES-256-GCM key for at-rest token encryption (`openssl rand -hex 32`) |
| `DATA_DIR` | `./data` | Blob store root (bind-mounted volume in compose) |
| `WEB_ORIGIN` | `http://localhost:3000` | CORS allowed origin (the Next.js frontend) |
| `ENVIRONMENT` | `dev` | Deployment environment label |

## Migrations

```bash
DATABASE_URL=postgresql://postgres:postgres@localhost:5433/docintel uv run alembic upgrade head
```

`alembic/env.py` runs synchronously and rewrites the async `+asyncpg` driver to `+psycopg`.
The initial migration creates the schema from the SQLAlchemy ORM metadata, enables
`pgvector`, and best-effort-creates TimescaleDB hypertables on the append-only telemetry
tables (`spans`, `llm_calls`, `pipeline_events`).

## Testing

Tests run against a **real Postgres** (the compose DB), each test in a rolled-back
transaction; only process boundaries (OpenAI/Drive HTTP, clock) are faked. The coverage
gate is `--cov-fail-under=100` on `domain/` and `features/` — genuine 100% on every line
with a decision in it (bootstrap glue in `api.py`/`worker.py` is excluded by design). CI
(`.github/workflows/ci.yml`) runs lint → typecheck → the gated test suite on every push/PR.
