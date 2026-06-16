# Next.js/Vercel Background Work & Streaming — Verified Limits (June 2026)

> **Why this matters (Option A, sync + pipeline):** the original sketch said "Vercel cron every 1 min" — **that's impossible on the free tier**. This doc has the verified plan limits and the corrected trigger architecture, plus the streaming pattern for the Ask feature. ⚠️ This research **changed the Option A architecture** (see D1 there).

## Key Takeaways

- **Vercel Cron limits (verified, docs updated 2026-03):** Hobby = **once per day** with ±59min jitter — more frequent expressions **fail at deployment**. Pro = once per minute. 100 jobs/project on all plans. Cron never runs under `next dev`.
- **Corrected trigger architecture: client-side `setInterval` → `POST /api/sync` every ~60s while the dashboard is open**, plus a "Sync now" button. Zero infra, identical behavior under `pnpm dev` and deployed Hobby, no Pro plan needed. Known limitation to state in the README (only polls while a tab is open); name Vercel Cron (Pro) / a queue as the production path. Add a server-side "already processing" guard since multiple tabs = multiple triggers.
- **Function duration is NOT a problem:** with Fluid Compute (default since 2025-04), **Hobby default and max `maxDuration` = 300s**; Pro max 800s. A 30–90s per-doc LLM pipeline fits comfortably. Set `export const maxDuration = 300` on pipeline routes.
- **`after()`/`waitUntil` don't extend time** — post-response work shares the route's `maxDuration` and is cancelled at timeout. Use `after()` to return 200 to the poller fast while a doc processes, not as a durable queue.
- **Process one document per invocation** (sync route claims the oldest pending doc) — keeps each invocation well under limits and makes retries natural.
- **Queues are overkill here** but for reference: Upstash QStash free = 1,000 msgs/day, 10 schedules (simplest hosted cron without Pro); Inngest has the best local-dev story (real dev server) with ~50k executions/mo free (third-party figure); Trigger.dev free ≈ 10k runs/mo.
- **Streaming Anthropic → client (vanilla, no AI SDK):** bridge `anthropic.messages.stream()` events into a `ReadableStream`; there is **no `.toReadableStream()` helper**. Headers: `Content-Type: text/event-stream`, `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no` (last one community-sourced). Return the stream — don't await completion first, or Next buffers the whole response.

## Implementation notes

**Sync trigger (works locally + deployed):**
```ts
// dashboard component
useEffect(() => {
  const id = setInterval(() => fetch('/api/sync', { method: 'POST' }), 60_000);
  return () => clearInterval(id);
}, []);
// /api/sync: list Drive folder → upsert new files → claim ONE pending doc → process (≤300s)
// concurrency guard: UPDATE documents SET status='processing' WHERE id=(SELECT ... FOR UPDATE SKIP LOCKED)
```

**Streaming route (composed from documented SDK APIs — verify event names against installed SDK):**
```ts
export const maxDuration = 300;
export async function POST(req: Request) {
  const stream = anthropic.messages.stream({ model, max_tokens: 64000, messages });
  const enc = new TextEncoder();
  const rs = new ReadableStream({
    start(c) {
      stream.on('text', d => c.enqueue(enc.encode(d)));
      stream.on('end', () => c.close());
      stream.on('error', e => c.error(e));
    },
    cancel() { stream.abort(); },
  });
  return new Response(rs, { headers: {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    'X-Accel-Buffering': 'no',
  }});
}
```

## Sources

- [Vercel Cron usage & pricing](https://vercel.com/docs/cron-jobs/usage-and-pricing) — Hobby once/day ±59min, Pro once/min, deploy-fail error text (doc dated 2026-03-04).
- [Vercel function duration](https://vercel.com/docs/functions/configuring-functions/duration) / [Fluid Compute](https://vercel.com/docs/fluid-compute) — 300s Hobby default+max, 800s Pro max, `maxDuration` syntax (2026-05-14).
- [Next.js `after()`](https://nextjs.org/docs/app/api-reference/functions/after) / [@vercel/functions waitUntil](https://vercel.com/docs/functions/functions-api-reference/vercel-functions-package) — post-response work shares timeout, cancelled at limit.
- [Vercel streaming functions](https://vercel.com/docs/functions/streaming-functions) — official streaming guidance (AI SDK path).
- [Anthropic TS SDK helpers.md](https://github.com/anthropics/anthropic-sdk-typescript/blob/main/helpers.md) — `messages.stream()`, `.on('text')`, `abort()`; no toReadableStream.
- [QStash pricing](https://upstash.com/pricing/qstash) (verified) / [Inngest usage limits](https://www.inngest.com/docs/usage-limits/inngest) (partial) / [Trigger.dev pricing](https://trigger.dev/pricing) (search-sourced) — queue free tiers.
- [vercel-cron local pinger](https://github.com/saiichihashimoto/vercel-cron) — dev-time cron simulation (alternative to client interval).
- Community: X-Accel-Buffering/no-transform SSE mitigations (Next.js discussions #47076/#48427, Medium posts) — buffering fixes, community-sourced.
