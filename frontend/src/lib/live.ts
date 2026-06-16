export interface PipelineEvent {
  id: number;
  document_id: string;
  stage: string;
  status: string;
  detail: Record<string, unknown>;
  at: string | null;
}

export function parsePipelineEvent(data: string): PipelineEvent | null {
  try {
    const o = JSON.parse(data) as Partial<PipelineEvent>;
    if (typeof o.id !== "number" || typeof o.stage !== "string") return null;
    return {
      id: o.id,
      document_id: String(o.document_id ?? ""),
      stage: o.stage,
      status: String(o.status ?? ""),
      detail: (o.detail as Record<string, unknown>) ?? {},
      at: (o.at as string) ?? null,
    };
  } catch {
    return null;
  }
}

export function makeDedupe(): (id: number) => boolean {
  const seen = new Set<number>();
  return (id: number) => {
    if (seen.has(id)) return false;
    seen.add(id);
    return true;
  };
}

export interface LiveOptions {
  onEvent: (e: PipelineEvent) => void;
  onStatus?: (connected: boolean) => void;
  documentId?: string;
}

export function subscribeLive(opts: LiveOptions): () => void {
  const base = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";
  const qs = opts.documentId ? `?document_id=${encodeURIComponent(opts.documentId)}` : "";
  const seen = makeDedupe();
  const es = new EventSource(`${base}/api/events/stream${qs}`);
  es.addEventListener("open", () => opts.onStatus?.(true));
  es.addEventListener("error", () => opts.onStatus?.(false));
  es.addEventListener("pipeline", (m) => {
    const ev = parsePipelineEvent((m as MessageEvent).data);
    if (ev && seen(ev.id)) opts.onEvent(ev);
  });
  return () => es.close();
}

/* ── Memo Builder: POST-based SSE (fetch ReadableStream) ───────── */

/** One parsed SSE message: an `event:` name (defaults to "message") + its `data:` payload. */
export interface SseEvent {
  event: string;
  data: string;
}

/**
 * Pull complete SSE events out of an accumulating buffer. Events are separated by
 * a blank line (`\n\n`); each event is one or more `event:`/`data:` lines. Multiple
 * `data:` lines in one event are joined with "\n" per the SSE spec. Returns the
 * parsed events plus the unconsumed remainder of the buffer (a partial event that
 * hasn't been terminated yet), so the caller can carry it into the next chunk.
 *
 * Pure + synchronous so it can be unit-tested without a network or stream.
 */
export function parseSseBuffer(buffer: string): { events: SseEvent[]; rest: string } {
  // Normalise CRLF/CR to LF so the \n\n delimiter logic is uniform.
  const normalised = buffer.replace(/\r\n|\r/g, "\n");
  const parts = normalised.split("\n\n");
  // The trailing element is an incomplete event (no terminating blank line yet).
  const rest = parts.pop() ?? "";
  const events: SseEvent[] = [];
  for (const block of parts) {
    if (block.trim() === "") continue;
    let event = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split("\n")) {
      const line = rawLine.replace(/\r$/, "");
      if (line === "" || line.startsWith(":")) continue; // comment / blank
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      // A single leading space after the colon is stripped per the SSE spec.
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") event = value;
      else if (field === "data") dataLines.push(value);
    }
    if (dataLines.length > 0 || event !== "message") {
      events.push({ event, data: dataLines.join("\n") });
    }
  }
  return { events, rest };
}

export interface PostEventStreamOptions {
  /** JSON request body (omitted when undefined). */
  body?: unknown;
  /** Called for every parsed SSE event as it arrives. */
  onEvent: (e: SseEvent) => void;
  /** Optional abort signal so callers can cancel an in-flight stream. */
  signal?: AbortSignal;
}

/**
 * POST to an SSE endpoint and stream its `event:`/`data:` frames. EventSource can
 * only issue GETs, so POST-based SSE needs a manual fetch + ReadableStream reader.
 * We accumulate decoded text and hand complete frames to `parseSseBuffer`. Resolves
 * when the stream ends; rejects on a non-2xx response or a transport error so the
 * caller can show an error state. The HTTP error is surfaced before any event when
 * the server refuses the request (e.g. missing OPENAI_API_KEY → 5xx).
 */
export async function postEventStream(
  url: string,
  opts: PostEventStreamOptions,
): Promise<void> {
  const res = await fetch(url, {
    method: "POST",
    headers: {
      Accept: "text/event-stream",
      ...(opts.body !== undefined ? { "Content-Type": "application/json" } : {}),
    },
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    signal: opts.signal,
  });
  if (!res.ok) {
    throw new Error(`Stream request failed (${res.status})`);
  }
  if (!res.body) {
    throw new Error("Stream response had no body");
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const { events, rest } = parseSseBuffer(buffer);
    buffer = rest;
    for (const ev of events) opts.onEvent(ev);
  }
  // Flush any final buffered event that wasn't blank-line terminated.
  buffer += decoder.decode();
  const tail = parseSseBuffer(buffer + "\n\n");
  for (const ev of tail.events) opts.onEvent(ev);
}
