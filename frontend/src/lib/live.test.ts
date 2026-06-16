import { afterEach, describe, expect, it, vi } from "vitest";
import {
  makeDedupe,
  parsePipelineEvent,
  parseSseBuffer,
  postEventStream,
  type SseEvent,
} from "@/lib/live";

describe("live", () => {
  it("parsePipelineEvent parses the SSE data payload", () => {
    const ev = parsePipelineEvent(
      JSON.stringify({ id: 7, document_id: "d1", stage: "extract", status: "finished", detail: {}, at: "x" }),
    );
    expect(ev?.id).toBe(7);
    expect(ev?.stage).toBe("extract");
  });
  it("parsePipelineEvent returns null on garbage", () => {
    expect(parsePipelineEvent("not json")).toBeNull();
    expect(parsePipelineEvent(JSON.stringify({ stage: "x" }))).toBeNull();
  });
  it("makeDedupe drops already-seen ids", () => {
    const seen = makeDedupe();
    expect(seen(1)).toBe(true);
    expect(seen(1)).toBe(false);
    expect(seen(2)).toBe(true);
  });
});

describe("parseSseBuffer", () => {
  it("parses a complete event with named event + data", () => {
    const { events, rest } = parseSseBuffer("event: section\ndata: {\"x\":1}\n\n");
    expect(events).toEqual([{ event: "section", data: '{"x":1}' }]);
    expect(rest).toBe("");
  });

  it("defaults to the 'message' event name and joins multiple data lines", () => {
    const { events } = parseSseBuffer("data: a\ndata: b\n\n");
    expect(events).toEqual([{ event: "message", data: "a\nb" }]);
  });

  it("returns an unterminated trailing event as rest", () => {
    const { events, rest } = parseSseBuffer("event: done\ndata: 1\n\nevent: section\ndata: partial");
    expect(events).toEqual([{ event: "done", data: "1" }]);
    expect(rest).toBe("event: section\ndata: partial");
  });

  it("ignores comment lines and tolerates CRLF", () => {
    const { events } = parseSseBuffer(":keep-alive\r\nevent: error\r\ndata: boom\r\n\r\n");
    expect(events).toEqual([{ event: "error", data: "boom" }]);
  });
});

describe("postEventStream", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  function streamFrom(chunks: string[]): ReadableStream<Uint8Array> {
    const enc = new TextEncoder();
    let i = 0;
    return new ReadableStream<Uint8Array>({
      pull(controller) {
        if (i < chunks.length) {
          controller.enqueue(enc.encode(chunks[i]));
          i += 1;
        } else {
          controller.close();
        }
      },
    });
  }

  it("emits events as frames arrive across chunk boundaries", async () => {
    const body = streamFrom(["event: sec", "tion\ndata: hello\n\nevent: do", "ne\ndata: ok\n\n"]);
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } })),
    );
    const seen: SseEvent[] = [];
    await postEventStream("http://x/stream", { body: { a: 1 }, onEvent: (e) => seen.push(e) });
    expect(seen).toEqual([
      { event: "section", data: "hello" },
      { event: "done", data: "ok" },
    ]);
  });

  it("rejects on a non-2xx response", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("nope", { status: 500 })));
    await expect(
      postEventStream("http://x/stream", { onEvent: () => {} }),
    ).rejects.toThrow(/500/);
  });
});
