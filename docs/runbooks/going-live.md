# Going live (API keys → the live pipeline)

The demo runs fully on [seeded data with no keys](local-dev.md). This runbook switches on the **live**
pipeline — real extraction on uploads and grounded Ask answers — by adding one API key and restarting two
services.

## 1 · Set the key

The only **required** key is `OPENAI_API_KEY`. Put it in the **root** `.env` (the file
`docker-compose.yml` reads via `env_file`):

```bash
# .env  (repo root)
OPENAI_API_KEY=sk-...        # required: enables ingestion (extract → verify) and the Ask agent
GOOGLE_CLIENT_ID=...         # optional: Google Drive folder sync (see the Drive runbook)
GOOGLE_CLIENT_SECRET=...     # optional
```

Google credentials are **optional** — the Upload button makes Drive entirely skippable. Add them only if you
want folder sync ([Google Drive setup](google-drive-setup.md)).

## 2 · Rebuild + restart the API and worker

```bash
docker compose up -d --build api worker
```

Two caveats worth knowing:

- **Stale image.** If the image isn't rebuilt, code/config changes won't take — always pass `--build` after a
  change (or `docker compose build api worker` first).
- **`env_file` is read at container start, not live.** Compose loads `.env` when the container is (re)created,
  so an edit to `.env` requires a restart of the affected services — `up -d` recreates them; a bare
  `docker compose restart` may not pick up a changed file. Recreate to be safe.

## 3 · What lights up

With the key present, the LLM paths that were dormant on seeded data come alive:

- **Live Ask.** A question now runs the real agent: a `memory_recall` span unions the conversation- and
  user-scope memories and injects a **"what I remember" standing-context block** into the schema prompt; the
  tool loop runs `sqlguard`-checked SQL under the read-only role; the answer is grounding-verified, the
  turn's message + claims are persisted, and — **after** the response, fail-soft — an async `extract_memories`
  task runs so the conversation's memories grow turn over turn.
- **Live ingestion.** Dropping PDFs via **Upload** (or syncing a Drive folder) runs the pipeline for real:
  classify → extract → **verify fail-closed** (quote-contains-figure, YTD ≈ ∏(1+mᵢ)−1) → resolve, with rows
  landing verified or routed to the review queue.

## 4 · What to watch

- **Cost.** Every model call lands in `llm_calls` (tokens, cached vs uncached, `cost_usd`) and rolls up in the
  Observability → Pipeline dashboard. Watch cost/day and cost/document.
- **The review queue.** Ingestion flags route here as usual; memory contradictions land here too as review
  items with `ref_table='memories'` — watch the unresolved count.
- **Worker logs.** The async `extract_memories` and the ingestion stages run in the worker, not the API:
  `docker compose logs -f worker`.

## 5 · Quick live smoke

The fastest proof the live loop works end-to-end:

1. In **Ask**, ask a question, then ask a **second** question **in the same conversation** that depends on the
   first (e.g. state a preference, then ask something that should honor it).
2. Open the second turn's **ⓘ trace** — its `memory_recall` should show **`recalled > 0`**: the first turn's
   async extraction was consolidated into memory and recalled on the second.

If `recalled` is still 0, the `extract_memories` task hasn't finished — give the worker a moment and check its
logs.

## 6 · Corpus run cost

Running the full sample corpus through the live pipeline costs about **$10–15** for the 120-document corpus on
gpt-5.4 (per the [cost row in the Option A design](../architecture/option-a-document-intelligence.md#9-risks-mitigations)).
A per-document budget circuit breaker aborts and flags past the per-doc cap, so a runaway document can't
silently rack up spend.

## Future · hosted docs

This documentation site builds strict-clean and is served locally today
([`make docs-serve`](local-dev.md#docs-site)). Once the repository is under git, the same `make docs-build`
output can publish to GitHub Pages via the existing strict CI build job — a `gh-pages` deploy step, not a
redesign.
