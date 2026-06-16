# Frontend implementation guide

The `frontend/` app is the AC web client — Next.js talking **only** to the FastAPI backend, in the AC brand
language. This page covers the stack, the visual system, the gates, and the codegen flow; the
[screenshots gallery](screenshots.md) shows the result.

## Stack

- **Next.js 16** (App Router) + **React 19** + TypeScript. SSR for first paint; the browser never touches the
  database — it speaks only typed HTTP + SSE to the API ([decision 4](../decisions.md#4-the-browser-never-reads-the-database-directly)).
- **Tailwind v4**, CSS-first (`@theme inline` in `globals.css`) — the design tokens are CSS variables, not a
  config file, and not the default shadcn/zinc theme.
- **Typed API client generated from `openapi.json`** — `openapi-typescript` emits `src/lib/api/schema.d.ts`
  and an `openapi-fetch` client wraps it, so the frontend cannot drift from the backend contract.
- **TanStack Query v5** for server state (thin hooks: `useReturns()`, `useTrace(id)`, …); small UI state in
  components — no Redux.
- **Radix primitives used directly** (`@radix-ui/react-dialog`) for the shared drawer — themed by hand, **no
  shadcn CLI / generator**. `recharts` for charts; `react-pdf` v10 for the source-document viewer with quote
  highlighting; one `lib/live.ts` over the browser `EventSource` for SSE.

Code rules mirror the backend: thin pages under `app/(screens)/`, focused single-responsibility components,
shared client + hooks in `lib/api/`, formatting in `lib/format.ts`.

## Visual system

The palette and type system are **locked** (lifted verbatim from `globals.css`; the same forest/gold tokens
back the docs theme you're reading):

- **Palette:** `forest #0f2319` · `aston #194e3b` · `gold #e0a920` · `golddk #b07d0a` · `linen #eeece4` ·
  `beige #c9b69a` · `lime #dff9ba` · `clay #a8462f` · `grey #404040` · canvas `#ffffff` / paper `#f7f6f1`.
- **Colour logic** (because green is the brand): positive returns = `aston`, negatives = `clay`, YTD & key
  figures = `gold`, gold-text-on-light uses `golddk` — keeping brand green from colliding with P&L green.
- **Type:** UI/body **Inter** (`--font-sans`); display/headings + the `AC` monogram **Fraunces**
  (`--font-serif`, the single swap-point for the licensed Rizoma face); figures/SQL/IDs **Spline Sans Mono**
  (`--font-mono`); dense-table numbers use Inter + `font-variant-numeric: tabular-nums`. Negatives render
  accounting-style `(1.49)`.
- **Brand:** the in-app product is **AC** — a gold-on-forest serif monogram with a "Document Intelligence"
  descriptor.

The forest-green rail + gold accent are constant; a subtle gold radial wash sits behind page headers, and the
ⓘ trace drawer uses the dark forest surface to mark it as the "system" layer.

## Gates

Run from `frontend/`:

```bash
npm run typecheck   # tsc --noEmit
npm run lint        # eslint
npm test            # vitest run (component + client tests)
npm run build       # next build
npm run e2e         # Playwright smokes — boots its own web server on :3137
```

The e2e suite (`playwright.config.ts`) starts Next on **`:3137`** with `NEXT_PUBLIC_API_BASE` pointed at
`http://127.0.0.1:8000`, so it needs the API running. In normal dev the app reads `NEXT_PUBLIC_API_BASE`
from `.env.local` (default `http://localhost:8000`); see [local dev](../runbooks/local-dev.md) for the dev
server and port overrides.

## Codegen flow

Types are generated, never hand-synced. When the backend contract changes:

```bash
cd backend && make openapi        # writes backend/openapi.json
cd ../frontend && npm run gen:api  # openapi-typescript -> src/lib/api/schema.d.ts
```

`gen:api` reads `../backend/openapi.json`, so regenerate the schema first. Because the client is typed from
that file, a removed or renamed endpoint surfaces as a TypeScript error at build time rather than a runtime
404.
