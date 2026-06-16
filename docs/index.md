# AC · Document Intelligence

**Turn a folder of messy fund documents into structured, _verifiable_ data — where every
extracted number is one click from the exact sentence it came from.**

The product is branded **AC** so it stands on its own, with a deliberate, locked design language.

!!! quote "The thesis"
    In finance, the LLM feature isn't generation — it's _defensibility_. We extract with
    per-field provenance, verify fail-closed (the quote must contain the figure; YTD must
    reconcile to ∏(1+mᵢ)−1; a 3× self-consistency vote must agree), route anything that fails
    to a human review queue instead of hiding it, and make every figure click-to-source. An
    allocator can trust a number because they can see where it came from and how it was checked.

This site is the engineering record behind that product — architecture, current-code diagrams,
the load-bearing decisions, the full research library, runbooks, and an honest changelog.

> **Run it / read the code.** The one-command quickstart, repository layout, and quality gates
> live in the repo `README.md`. This site documents the *why* and the *how*.

---

## What to read first

A suggested path through the site, roughly outermost (product) to innermost (code):

| Section | What you'll find |
|---|---|
| **[Architecture](architecture/option-a-document-intelligence.md)** | The system design — shared stack, the Document Intelligence app (Option A), the clean/SOLID code architecture, the agent-memory design, and the historical ERD. |
| **[Diagrams](diagrams/index.md)** | Five current-code views — ERD, classes, sequences, system topology, and the folder-structure tree — each derived from the source, not the design docs. |
| **[Key decisions](decisions.md)** | The 12 ADRs that shaped AC — context, decision, and the consequences we accepted — each linking to its long-form rationale. |
| **[Implementation](implementation/backend.md)** | How it's actually built — the backend and frontend guides, the API reference, and the annotated screenshots. |
| **[Runbooks](runbooks/going-live.md)** | Operational guides — going live (API keys), local development, and Google Drive OAuth connection setup. |
| **[API reference](reference/api.md)** | The complete OpenAPI 3.1 surface of the FastAPI backend, browsable via Swagger UI. |

---

## What you're looking at

Six screens, all on real data, all sharing one provenance / verification language.

### Returns Explorer — the centerpiece

The funds × months pivot with YTD. Click any cell → the **provenance drawer**: the value, a
VERIFIED card (quote-found, value-matches-quote, YTD reconciles, self-consistency votes + model
confidence), and the **source quote** with the figure highlighted.

![Returns Explorer with the provenance drawer open, showing a VERIFIED card and the highlighted source quote](screenshots/returns-drawer.png)

### Funds — the full extracted profile

Identity, a growth-of-$1000 chart vs a committed S&P 500 TR benchmark, the monthly heat-grid, and
**key terms where every figure carries a `p.N` provenance chip** (AUM, fees, hurdle, lock-up…) —
each click-to-source, the same as returns.

![Fund profile page with growth chart, monthly heat-grid, and provenance-chipped key terms](screenshots/fund-profile.png)

### Observability — cost, latency, and the agent's actual SQL

Spend by model, p95 by stage, an eval model-comparison table, and the ⓘ **trace drawer** showing
the exact SQL the agent ran with its **guardrail badges** (SELECT-only · read-only role ·
statement_timeout), tokens, and cost.

![Observability trace drawer showing the agent's executed SQL, guardrail badges, tokens and cost](screenshots/observability-trace.png)

---

## How it's built (one paragraph)

**Backend:** FastAPI + Python 3.12, OpenAI-only behind a thin `LLMClient` seam, Procrastinate
(Postgres-native queue with LISTEN/NOTIFY), SQLAlchemy 2 async + Alembic, `dependency-injector`
IoC, TimescaleDB hypertables for telemetry — organized as clean vertical slices (`app/features/*`)
with 100% branch coverage gated in CI. **Frontend:** Next.js 16 + React 19 + TypeScript, Tailwind
v4 themed to the brand's forest/gold palette, with types generated from the API's OpenAPI schema so the
client can't drift from the contract. See **[Architecture](architecture/code-architecture.md)** for
the full story.
