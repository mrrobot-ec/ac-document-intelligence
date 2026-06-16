# Local development

How to run the stack, seed it, run the gates, and serve these docs — on a machine where the default ports may
already be taken.

Everything that uses `uv` needs it on the PATH (the Makefile reminds you of this too):

```bash
export PATH="$HOME/.local/bin:$PATH"
```

## Ports

The full stack is `docker compose up --build -d` (db + api + worker + web). Host ports are parametrized so you
can dodge collisions:

| Service | Container port | Default host | Override env | This machine |
|---|---|---|---|---|
| `db` (TimescaleDB) | 5432 | **5433** | `DB_PORT` | 5433 |
| `api` (FastAPI) | 8000 | 8000 | `API_PORT` | **8010** |
| `web` (Next.js) | 3000 | 3000 | `WEB_PORT` | **3001** |

> **This machine's gotcha:** `:8000` and `:3000` are already squatted, so the stack is brought up on
> **8010 / 3001**. The web app needs to reach the API at its *host* URL, so override the origins together:
>
> ```bash
> API_PORT=8010 WEB_PORT=3001 WEB_ORIGIN=http://localhost:3001 \
>   API_BASE=http://localhost:8010 docker compose up --build
> ```
>
> Then open `http://localhost:3001`. `docker compose down` stops everything.

For backend-only work, `make up` starts just the `db` service on `:5433` (the dev database `docintel` and the
test database `docintel_test` both live in it).

## Seed demo data

Two equivalent ways to load the realistic demo (idempotent — re-runs yield the same rows):

```bash
# In the running api container (the README's quickstart path):
docker compose exec api python -m tools.seed_demo

# Or locally against the dev DB (set DATABASE_URL; default is the compose DB on :5433):
DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5433/docintel \
  uv run python -m tools.seed_demo
```

The seed prints a **deep-link** to the otherwise-undiscoverable demo user's agent-memories:

```
demo memories: GET /api/memories?scope_type=user&scope_id=<DEMO_USER_ID>
```

`DEMO_USER_ID` is sourced from the app's single-tenant `SINGLE_TENANT_USER_ID` constant (not a duplicated
literal), so re-runs and the live Ask path land user-scope memories under the **same** id — and the audit UI
can deep-link straight to them.

## Test DB vs dev DB

Both databases live in the one compose Postgres on **`:5433`**:

- **`docintel`** — the dev database `make migrate` / the seed / the running app use.
- **`docintel_test`** — auto-created by `tests/conftest.py`; the suite runs here in rolled-back transactions.

DB-bound tests **skip** if the database is down, so start it (`make up`) before running coverage.

## Backend gates

From `backend/` (the test DB must be up):

```bash
export PATH="$HOME/.local/bin:$PATH"

# Full suite — point Procrastinate at the test DB via QUEUE_DATABASE_URL:
QUEUE_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/docintel_test uv run pytest -q
# -> 795 passed, 1 skipped

make cov     # 100% branch coverage gate on domain + features
make type    # mypy --strict
make lint    # ruff check app tests
```

See the [backend implementation guide](../implementation/backend.md#quality-gates) for what each gate
enforces. Frontend gates are in the [frontend guide](../implementation/frontend.md#gates).

## Docs site

From `backend/`:

```bash
make docs-build    # strict build (must be zero-warning) into ../site
make docs-serve    # live-reload server
```

> **Heads up:** `make docs-serve` serves on MkDocs' default **`:8000`**, which is squatted on this machine
> (same reason the API runs on 8010). When `:8000` is taken, serve on an alternate port instead — this does
> **not** require editing the Makefile (its portable default stays as is):
>
> ```bash
> uv run --group docs mkdocs serve -f ../mkdocs.yml -a 127.0.0.1:8123
> ```
>
> Then open `http://127.0.0.1:8123`.

## Frontend dev

From `frontend/`:

```bash
npm run dev        # Next dev server on :3000
```

The app reads `NEXT_PUBLIC_API_BASE` from `.env.local` (default `http://localhost:8000`) — point it at your
API's host URL if you moved the API port. The Playwright e2e suite boots its **own** web server on **`:3137`**
with `NEXT_PUBLIC_API_BASE=http://127.0.0.1:8000`, so it needs the API running. After a backend contract
change, regenerate the typed client: `cd backend && make openapi` then `cd ../frontend && npm run gen:api`.
