# Backend implementation guide

A working-knowledge map of the FastAPI backend — how it's shaped, how to run its gates, and how to add a
feature. The deep rationale lives in [Code architecture](../architecture/code-architecture.md) and the
[review log](../architecture/backend-review-log.md); this page summarises and points there rather than
repeating them. The current schema and DI wiring are best seen as the [ERD](../diagrams/erd.md) and the
[class diagrams](../diagrams/classes.md).

Run everything from `backend/` with `uv` on the PATH:

```bash
export PATH="$HOME/.local/bin:$PATH"
```

## Shape: vertical slices + one import rule

The backend is one `uv`-managed Python 3.12 package. Code is organised by **vertical slice**, not by layer —
each feature in `app/features/<slice>/` owns its own `routes` + `service` + queries (`ingestion`, `pipeline`,
`review`, `ask`, `memory`, `search`, `observability`, `evals`, `funds`, `universe`). Pure logic lives in
`app/domain/` (verification, normalization, matching, `sqlguard`, the metrics engine); the only code that
talks to the outside world lives in `app/adapters/`.

The **one rule that is actually enforced** (a small import check in CI): `domain` imports nothing but
`domain`; `features` import `domain` + `adapters`; `adapters` import neither; routes stay thin (parse → call
service → serialize). That single constraint delivers clean-architecture's payoff — business logic
independent of I/O — without layers of interfaces. See the annotated tree on the
[folder structure](../diagrams/folder-structure.md) page.

Dependency injection is a `dependency-injector` container (`app/core/container.py`) holding the
engine / session-factory / `llm` / `drive` / `blobs` / `clock`. Worker and task code use the container
directly; **FastAPI routes resolve it from `request.app.state.container`** (not `@inject` + `Provide[...]`,
which hid route bodies from coverage's line tracer under the ASGI test transport). Tests override providers
(`container.llm.override(providers.Object(fake))`).

## Quality gates

The gates that CI enforces, with the exact commands. The coverage gate is the
[honest 100 %](../architecture/code-architecture.md#3-testing-strategy-the-honest-100): 100 % **branch**
coverage on `app/domain` + `app/features` only, with mechanical exclusions for connector bootstrap.

| Gate | Command (from `backend/`) | Bar |
|---|---|---|
| Tests | `QUEUE_DATABASE_URL=postgresql://postgres:postgres@localhost:5433/docintel_test uv run pytest -q` | 795 passed / 1 skipped |
| Coverage | `make cov` | `--cov-fail-under=100` branch on `domain` + `features` |
| Types | `make type` → `uv run mypy app` | `--strict`, clean on every source file |
| Lint | `make lint` → `uv run ruff check app tests` | clean (line length 110) |

The test database (`docintel_test`) must be up first — `make up` starts the compose `db` on `:5433`. Without
it, DB-bound tests **skip** and the 100 % gate cannot be met. The `QUEUE_DATABASE_URL` env var points
Procrastinate at the test database (the queue uses a sync DSN; the app uses the `+asyncpg` one); see
[local dev](../runbooks/local-dev.md) for the port and DB details.

## Test philosophy: real Postgres, mocks only at the edges

The rule that makes high coverage survivable: **mock at process boundaries only, never internals.** Mock
targets are exactly the OpenAI HTTP client, the Google HTTP client, the clock, and randomness — everything
else runs real.

- `domain/` tests are pure pytest (property-based with hypothesis where cheap).
- `features/` service + route tests run against **real Postgres** — the compose `db`, each test in a
  rolled-back transaction — with a `FakeLLM` injected at the seam. `FakeLLM.queue(obj)` returns a queued
  Pydantic object keyed on its schema name, and `embed()` returns a deterministic 1536-d vector from a text
  hash so cosine *ordering* is testable without a network call.

A mocked-SQLAlchemy-session test only asserts that the code calls the mock — a tautology that breaks on every
refactor and catches zero SQL bugs. Real-Postgres-in-a-rolled-back-transaction is just as fast at this scale
and tests the actual queries, indexes, and constraints. The adversarial-review regression layer
(`tests/review_audit*`, `tests/e2e`) drives the real DB end-to-end.

## Adding a feature slice

Mirror an existing read slice (`funds` is the cleanest template):

1. **`read_models.py`** — Pydantic request/response models (typed OpenAPI → typed TS client).
2. **`service.py`** — one service class whose constructor takes the `session_factory` (+ `llm` / `clock` only
   if needed); one async method per operation, returning Pydantic models. SQL lives here — no
   repository-per-table.
3. **`routes.py`** — a thin `APIRouter` that resolves the session factory off `app.state.container` via
   `Depends(get_session_factory)` and constructs the service inline.
4. **Register** the router in `FEATURE_ROUTERS` (`app/api.py`) and add the module to `WIRE_MODULES`
   (`app/core/container.py`) — done only in the final step so intermediate work keeps the suite green.
5. **Wiring hygiene** — `tests/e2e/test_wiring_hygiene.py` asserts the exact route count and required paths;
   bump it to the new number and add the new paths.

Write the tests as you go (real DB + `FakeLLM`, `pytestmark = pytest.mark.asyncio(loop_scope="session")`) so
the slice lands at 100 % branch coverage. Then `make openapi` and, in the frontend, `npm run gen:api` to
refresh the typed client.

## Migrations

Schema is metadata-driven. Migration `0001` runs `Base.metadata.create_all`, so a fresh database already has
every table the ORM declares — which means later migrations must be **idempotent / defensive**: guard each
`create_table` with `sa.inspect(bind).has_table(...)` so the create is a no-op on a create-all database but
issues real DDL (including the CHECK constraints the ORM omits) on a legacy one. `0002` adds the `memories`
table + its partial-unique and HNSW indexes; `0003` adds the Memo-Builder tables. Apply with
`make migrate` (Alembic upgrade **and** the idempotent Procrastinate queue-schema install). The review log
documents the [ship-blocker](../architecture/backend-review-log.md#fixed) that made the idempotent
queue-schema guard non-negotiable.
