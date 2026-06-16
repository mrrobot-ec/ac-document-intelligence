# OpenAI API Surface — Verified June 2026 (GPT-only build)

> **Why this matters:** the project is now **OpenAI-only** (owner decision). This is the verified current surface — exact model IDs, pricing, the Responses API patterns the code will use, and the flagged gaps. Note: `platform.openai.com/docs/*` now redirects to `developers.openai.com/api/docs/*`.

## The picks

| Role | Model | Price (in/cached/out per 1M) | Why |
|---|---|---|---|
| **Extraction (vision/PDF)** | `gpt-5.4` | $2.50 / $0.25 / $15.00 — 1M ctx, 128K out | OpenAI's own document-understanding cookbook recommends GPT-5.4 for real-world multimodal/document workloads. `gpt-5.5` ($5/$30) is overkill for 1-3 page factsheets. |
| **Classification / header mapping** | `gpt-5.4-nano` | $0.20 / $0.02 / $1.25 | With `reasoning: {effort: "none"}` for latency. Step up to `gpt-5.4-mini` ($0.75/$4.50) if accuracy needs it. |
| **SQL tool-calling agent** | `gpt-5.4-mini` (or `gpt-5.4` if needed) | $0.75 / $0.075 / $4.50 | Strong tool use; `strict: true` function schemas; parallel tool calls. |
| **Embeddings (pgvector)** | `text-embedding-3-small` | ~$0.02/1M — 1536 dims (Matryoshka-shortenable via `dimensions`), 8192 max input | Still current, not replaced. `-3-large` only for max recall (⚠ price conflict between official pages: $0.13 vs $0.065/1M — check billing). |

Cost sanity: a 3-page factsheet (text + page-image tokens) ≈ $0.03-0.08 per extraction pass on gpt-5.4; the full 120-doc corpus with 5 calls/doc ≈ $10-15. Trivial.

## API patterns (Responses API — the path for new builds)

**PDF input** (`input_file` content block; ≤50 MB/file; the API extracts **both text and page images** so budget for vision tokens; hard page limit not documented):
```ts
import OpenAI from 'openai';                       // npm openai v6.x (v6.42.0, Jun 2026)
const file = await client.files.create({ file: fs.createReadStream('doc.pdf'), purpose: 'user_data' });
const r = await client.responses.create({
  model: 'gpt-5.4',
  input: [{ role: 'user', content: [
    { type: 'input_file', file_id: file.id },       // or file_data: 'data:application/pdf;base64,...' or file_url
    { type: 'input_text', text: 'Extract ...' },
  ]}],
});
```

**Structured outputs** (strict JSON schema; `additionalProperties: false` required; optional fields = nullable unions; recursion via `$ref` supported):
```ts
import { zodTextFormat } from 'openai/helpers/zod';   // zodResponseFormat is the Chat-Completions twin
const r = await client.responses.parse({
  model: 'gpt-5.4',
  input: [...],
  text: { format: zodTextFormat(ReturnsGridSchema, 'returns_grid') },
});
r.output_parsed; // typed
```

**Reasoning & verbosity controls:** `reasoning: { effort: 'none'|'minimal'|'low'|'medium'|'high'|'xhigh' }` (model-dependent; `none` = latency mode for classification) and `text: { verbosity: 'low'|'medium'|'high' }`.

**Tool calling (agent loop):** tools as `{type:'function', name, description, parameters, strict: true}`; model emits `function_call` items with `call_id`; feed back `{type:'function_call_output', call_id, output}` and re-call. `parallel_tool_calls` + `tool_choice` supported.

**Logprobs (per-field confidence signal):** Chat Completions: `logprobs: true, top_logprobs: 0-5`. Responses API: opt in via `include: ["message.output_text.logprobs"]`. Convert `exp(logprob)` → probability, threshold for auto-accept vs review. ⚠ **Gap: no official 2026 statement that reasoning models return logprobs** — validate empirically; run confidence-bearing extraction at `effort: 'none'/'low'` if needed.

**Economics:** automatic prompt caching — up to **90% off cached input**, triggers ≥1024-token prefix, no code change; put static content (instructions/schema/examples) first, volatile last; `prompt_cache_key` to stabilize routing; extended 24h retention on gpt-5.x. **Batch API: 50% off**, ≤24h, separate rate-limit pool, `/v1/responses` supported.

## Design implications for Option A (vs the old Claude-default notes)

- **No Citations API equivalent** — irrelevant for extraction (we always used provenance-in-schema + programmatic quote verification, provider-independent), and the doc-Q&A fallback uses pgvector chunks + quoted snippets verified by string-match instead.
- **Logprobs become an additional confidence input**: `logprob_confidence` column already in the ERD; combine with vote agreement + quote verification.
- **Caching strategy changes shape**: no explicit breakpoints — order prompts static-first and reuse `prompt_cache_key` per pipeline stage.
- Streaming: `stream: true` on `responses.create`, iterate events — bridge to SSE same as before.

## Flagged gaps (don't guess in code)
1. Hard PDF page limit — not documented; fine at 1-3 pages.
2. `gpt-5.4-nano` context window — not on the loaded model page.
3. Reasoning-model logprob support — unverified; test.
4. Rate-limit tier numbers — page not fetched.
5. `text-embedding-3-large` price — two official pages disagree.

## Sources
All fetched June 2026 unless noted: [Models](https://developers.openai.com/api/docs/models) · [Pricing](https://developers.openai.com/api/docs/pricing) · [PDF inputs guide](https://developers.openai.com/api/docs/guides/pdf-files) · [Structured outputs](https://developers.openai.com/api/docs/guides/structured-outputs) · [Function calling](https://developers.openai.com/api/docs/guides/function-calling) · [Reasoning](https://developers.openai.com/api/docs/guides/reasoning) · [Prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching) · [Batch](https://developers.openai.com/api/docs/guides/batch) · [Embeddings](https://developers.openai.com/api/docs/guides/embeddings) · [Responses API reference](https://developers.openai.com/api/reference/resources/responses/methods/create) · [openai-node](https://github.com/openai/openai-node) · [GPT-5.4 document-understanding cookbook](https://developers.openai.com/cookbook/examples/multimodal/document_and_multimodal_understanding_tips) · [logprobs cookbook (gpt-4o era)](https://developers.openai.com/cookbook/examples/using_logprobs) · search-only: embeddings price discrepancy ([community thread](https://community.openai.com/t/inconsistent-pricing-for-text-embedding-3-large-between-model-card-and-pricing-page/1338277)).
