# Code Architecture — Clean, SOLID, Zero Ceremony (Option A)

Owner requirements: SOLID principles, clean-architecture *discipline* without abstraction *ceremony*, quickly iterable, easy to maintain and scale, very high unit-test coverage with mocks. This doc is the contract the code follows — and it doubles as the README's code-architecture ADR.

## 1. The shape: vertical slices + a strict one-way dependency rule

```
backend/                      # Python 3.12, uv-managed, one package
  app/
    domain/                   # PURE logic. Imports NOTHING from app/ except domain/.
      verification.py         #   quote matching, normalization, YTD arithmetic checks
      normalization.py        #   name fingerprinting, share-class/currency token extraction
      matching.py             #   ER scoring, thresholds, decisions
      sqlguard.py             #   sqlglot validation: single SELECT, allowlist, LIMIT clamp
      money.py, confidence.py #   parsing "(1.24)%", logprob→confidence math
    features/                 # vertical slices: each owns its routes+service+queries
      ingestion/              #   drive_sync.py, upload.py, dedup.py, routes.py
      pipeline/               #   classify.py, extract.py, verify.py, resolve.py, tasks.py
      review/                 #   service.py, routes.py
      ask/                    #   agent.py (tool loop), grounding.py, routes.py
      observability/          #   traces.py, dashboards.py (continuous-aggregate queries), routes.py
      evals/                  #   runner.py, comparators.py, routes.py
    adapters/                 # the ONLY code that talks to the outside world
      llm.py                  #   LLMClient: classify/extract_structured/answer_with_tools/embed (OpenAI impl)
      drive.py                #   DriveClient: list_folder/download/oauth
      db.py                   #   engine, session factory, the SQLAlchemy models
      blobs.py, clock.py
    api.py                    # FastAPI app assembly: mount feature routers, middleware, SSE
    worker.py                 # Procrastinate app: register feature tasks
  tests/                      # mirrors app/ 1:1
frontend/                     # Next.js: app/ routes by screen, components/, lib/api (generated client)
tools/generate-docs/          # already built (Node/Playwright)
```

**The one rule that is actually enforced** (a 10-line import-linter/ruff check in CI): `domain` imports nothing but `domain`; `features` import `domain` + `adapters`; `adapters` import neither `features` nor `domain` business logic; routes are thin (parse → call service → serialize). That single rule delivers the clean-architecture benefit — business logic independent of I/O — without layers of interfaces.

## 2. SOLID, translated to "no ceremony"

| Principle | How it shows up here — and what we deliberately DON'T do |
|---|---|
| **S**ingle responsibility | One module = one job (see tree). No `utils.py` dumping ground. |
| **O**pen/closed | New document type = new classifier label + one extraction schema + registry entry — no edits to the pipeline runner. The schema registry (a dict) is the extension point, not a class hierarchy. |
| **L**iskov | Arises only where a real seam exists (fakes must honor `LLMClient`'s contract in tests). No inheritance trees — there is almost no inheritance, period. |
| **I**nterface segregation | `LLMClient` exposes 4 small methods, not a god-client. Features import the function they need. |
| **D**ependency inversion | **`typing.Protocol` seams** (`LLMClient`, `DriveClient`, `BlobStore`, `Clock`) wired through a **`dependency-injector` IoC container** (`app/core/container.py`). The container owns construction; tests override providers (`container.llm.override(providers.Object(fake))`). No ABCs, no `IRepositoryFactory`. |

**DI reality (as built — owner chose `dependency-injector`):** the container holds singletons for engine/session-factory/llm/drive/blobs/clock. Two wiring patterns coexist by necessity:
- **Worker / task code** uses the container directly (`container.llm()`, etc.).
- **FastAPI routes** resolve the container from `request.app.state.container` (set in `create_app()`) rather than `@inject` + `Provide[...]`. Reason found during the build: `dependency-injector`'s `@inject` dispatches through a compiled C extension that hides route bodies from coverage's line tracer and didn't resolve `Provide` markers under the ASGI test transport. `app.state.container` is coverage-friendly, still container-backed, and overrides cleanly in tests — all feature routes converged on it.

Anti-ceremony commitments: no repository-interface-per-table (SQLAlchemy queries live in each feature's service); no mappers between identical DTOs (Pydantic models flow through); no speculative config flags; delete-friendly code over reusable-someday code.

## 3. Testing strategy — the honest 100%

**The rule that makes high coverage survivable: mock at process boundaries only, never internals.** Mock targets are exactly: OpenAI HTTP (via `respx` against `httpx`, with recorded fixture responses), Google HTTP (`respx`), the clock, and randomness. Everything else runs real.

| Layer | Test style | DB | LLM/Drive |
|---|---|---|---|
| `domain/` | pure pytest, property-based where cheap (hypothesis on parsers) | none | none |
| `features/` services | pytest-asyncio; real queries | **real Postgres** (the compose db; each test in a rolled-back transaction) | respx fixtures |
| routes | FastAPI TestClient end-to-end per feature | real | respx |
| `adapters/llm.py`, `drive.py` | respx-recorded contract tests | — | respx |
| frontend | vitest + Testing Library on components; the generated API client mocked with MSW | — | — |
| LLM *behavior* | **the eval harness, not unit tests** (golden corpus + manifest) | real | real (recorded mode for CI) |

**Coverage gate: `--cov-fail-under=100` on `domain/` and `features/`** (CI-enforced), with only mechanical exclusions (`worker.py`/`api.py`/`tasks.py` connector bootstrap, `if TYPE_CHECKING`). That is genuine 100% on every line that contains decisions. A blanket 100% including bootstrap/glue would be met by writing tests that assert nothing — the gate above is the version a senior reviewer respects, and the README says exactly this in one sentence.

**As built:** 525 tests pass, 100% branch coverage on `domain`+`features`, ruff clean, **mypy --strict clean on all 49 source files** (CI gates on full `mypy app`, not just domain), plus an adversarial-review regression layer (`tests/review_audit*`, `tests/e2e`) that drives the real DB. See `backend-review-log.md` for the bugs that review caught and fixed.

Why DB tests don't use mocks: a mocked SQLAlchemy session test asserts that the code calls the mock — a tautology that breaks on every refactor and catches zero SQL bugs. Real-Postgres-in-a-rolled-back-transaction is just as fast at this scale and tests the actual queries, indexes, and constraints.

## 4. Iterability mechanics

- **uv** for env/deps (fast, lockfile); `ruff` (lint+format) + `mypy --strict` on `domain/` and `features/`; pre-commit mirrors CI.
- **CI (GitHub Actions)**: lint → typecheck → unit+integration (compose db service) → eval suite in recorded mode → coverage gate. Green badge in README.
- **Prompts are code**: `features/pipeline/prompts/` with content-hash versions; changing a prompt re-runs evals in CI (the eval-gated-prompts story).
- **Errors**: one `AppError` hierarchy (3 classes max) mapped to HTTP/problem-details in one middleware; pipeline failures always land in `pipeline_events` + the review queue, never in logs alone.
- **Config**: pydantic-settings, one `Settings` object, `.env.example` exhaustive.

## 5. Frontend code shape (design pass comes later, structure now)

`app/(screens)/{documents,explorer,review,funds,ask,observability}/page.tsx` — one folder per screen; shared `components/` (provenance-panel, trace-drawer, status-chip); `lib/api/` is the OpenAPI-generated client + thin TanStack Query hooks (`useDocuments()`, `useTrace(id)`); SSE in one `lib/live.ts`. No Redux — server state via Query, the little UI state via component state. When the UI is built we run a dedicated frontend-design pass (skill-assisted) over a working-but-plain shadcn baseline — structure first, aesthetics second, so the design pass doesn't fight the data layer.
