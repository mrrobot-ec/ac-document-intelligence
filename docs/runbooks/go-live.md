# Go-live checklist — turning on real API keys

Everything in this repo runs and is fully tested **without any API keys** (FakeLLM in tests, scripted-LLM seeds for demos, live-Yahoo benchmarks need no key). This runbook is the exact sequence for switching on the real integrations.

## 1. Keys

| Key | Where to get it | Cost | Used by |
|---|---|---|---|
| `OPENAI_API_KEY` | platform.openai.com → API keys (fund $20–50; see budget note) | pay-as-you-go | A: extraction/classification/Ask · B: header mapping, ranking, memo |
| `FRED_API_KEY` | https://fred.stlouisfed.org/docs/api/api_key.html | **free** | B: DGS3MO risk-free series (Sharpe), SP500 price series |
| Google OAuth client | see `docs/runbooks/google-drive-setup.md` | free | A: Drive folder sync (and B's folder, if B2 is built) |

Budget reality (verified pricing): a full 120-doc Option-A corpus run ≈ $10–15; one Option-B memo generation ≈ $0.10–0.30. Set a monthly budget limit in the OpenAI dashboard (e.g. $60). The app tracks `cost_usd` per LLM call — watch it live in Observability.

## 2. Configure

Edit the root `.env` (never commit it; it's git-ignored once git exists):

```
OPENAI_API_KEY=sk-...
FRED_API_KEY=...
GOOGLE_CLIENT_ID=...        # per google-drive-setup.md
GOOGLE_CLIENT_SECRET=...
```

## 3. Rebuild + restart the stack

Docker images bake nothing secret (env at runtime) but must be rebuilt to pick up code:

```bash
API_PORT=8010 WEB_PORT=3001 WEB_ORIGIN=http://localhost:3001 \
  API_BASE=http://localhost:8010 docker compose up -d --build api worker web
```

(Alternate ports because `series-algorithm-service` occupies :3000/:8000. For the npm-dev setup instead: backend `uv run uvicorn app.api:app --host 127.0.0.1 --port 8000`, frontend `npm run dev`.)

## 4. Light up Option B live

1. `curl -X POST http://localhost:8010/api/benchmarks/refresh` → with the FRED key, `DGS3MO` lands; recompute the demo dataset (`POST /api/universe/{id}/recompute` or the Dashboard's Recompute button). Sharpe footnotes flip from "rf=0" to the real T-bill series; the benchmark badge stays/goes `fred`/`yahoo` (live).
2. Mandate screen → "Draft IC memo" → the SSE stream now runs **real gpt-5.4 generation** end-to-end: ranking rationale, six sections, the verifier checking every number, the regen pass. Watch the trace in Observability.
3. Upload a fresh universe CSV → the header-mapping LLM call goes live (gpt-5.4-mini); clean files auto-proceed, ambiguous ones hold for review.

## 5. Light up Option A live

1. Complete Google OAuth (`google-drive-setup.md`), pick the watch folder, upload `sample-data/generated-docs.zip` contents to it.
2. Files land → pipeline extracts with live voting/verification. Watch Documents + Observability. Note: OAuth Testing mode tokens expire after 7 days — re-auth before running a live demo.

## 6. Pre-demo sanity list

- [ ] Benchmarks: at least SP500TR `source=yahoo` or `fred`, fetched today
- [ ] One memo generated LIVE (not the seeded one) with ≥90% claims `verified`
- [ ] Observability shows the memo trace + per-call costs
- [ ] The seeded *mismatch* demo memo still exists (fail-closed honesty on display)
- [ ] Gate-fund mandate failure renders with the effective-liquidity explanation
- [ ] `pytest -q` green, `npm run e2e` green, both screenshots dirs current
