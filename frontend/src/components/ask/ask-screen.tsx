"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/cn";
import {
  useAsk,
  useConversation,
  useConversations,
  type ClaimOut,
  type MessageOut,
} from "@/lib/api/hooks";
import { TraceDrawer } from "@/components/trace/trace-drawer";

/* ── small helpers / guards (schema types role & ref_kind as plain string) ── */

function isAssistant(role: string): boolean {
  return role.toLowerCase() === "assistant";
}

function isGroundedRef(claim: ClaimOut): boolean {
  return claim.ref_kind.toLowerCase() !== "none";
}

/** Which grounded source a claim points at — for the chip note. */
function groundedToLabel(claim: ClaimOut): string {
  switch (claim.ref_kind.toLowerCase()) {
    case "return":
      return "verified monthly return";
    case "fact":
      return "verified fund fact";
    case "chunk":
      return "verified document passage";
    default:
      return "verified source";
  }
}

/** The concrete row id a claim is grounded to (whichever ref it carries). */
function claimRefId(claim: ClaimOut): string | null {
  return claim.monthly_return_id ?? claim.fund_fact_id ?? claim.doc_chunk_id ?? null;
}

/** Distinct verified sources referenced by a message's grounded claims. */
function distinctSourceCount(claims: ClaimOut[]): number {
  const ids = new Set<string>();
  for (const c of claims) {
    if (!isGroundedRef(c)) continue;
    const id = claimRefId(c);
    if (id) ids.add(`${c.ref_kind}:${id}`);
  }
  return ids.size;
}

function pluralize(n: number, one: string, many = `${one}s`): string {
  return n === 1 ? one : many;
}

const SUGGESTIONS = [
  // All four must be answerable from the extracted fund data (the Ask agent queries
  // monthly_returns / fund_facts only — there is no benchmark series in this schema,
  // and "this year" has no rows until current-year docs are ingested). Keep these
  // grounded in concrete, in-data questions.
  "Which funds had the best YTD return in 2025?",
  "Show flagged returns for the macro funds",
  "What are Brightwater's fees?",
  "Compare YTD across strategies",
];

/* ── citation chip (click reveals an inline grounding note) ───────── */

function CitationChip({
  label,
  claim,
  open,
  onToggle,
}: {
  label: string;
  claim: ClaimOut;
  open: boolean;
  onToggle: () => void;
}) {
  const ref = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    function onDoc(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) onToggle();
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") onToggle();
    }
    document.addEventListener("mousedown", onDoc);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, onToggle]);

  const isGrounded = claim.status.toLowerCase() === "grounded";

  return (
    <span ref={ref} className="relative inline-block">
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        className={cn(
          "cursor-pointer rounded-[5px] border px-1 font-mono text-[10px] font-semibold leading-none outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
          "border-[#f0e0b0] bg-[#fbf1d6] text-golddk hover:border-gold",
        )}
      >
        {label}
      </button>
      {open && (
        <span
          role="tooltip"
          className="absolute bottom-[calc(100%+6px)] left-0 z-30 block w-64 rounded-[10px] border border-linen bg-canvas p-3 text-left shadow-xl"
        >
          <span className="flex items-center gap-1.5">
            <span className="rounded-[5px] bg-[#fbf1d6] px-1 font-mono text-[9.5px] font-semibold text-golddk">{label}</span>
            <span
              className={cn(
                "inline-flex items-center gap-1 text-[10.5px] font-semibold",
                isGrounded ? "text-aston" : "text-clay",
              )}
            >
              <span className="h-1.5 w-1.5 rounded-full" style={{ background: "currentColor" }} aria-hidden />
              {isGrounded ? "Grounded" : "Unverified"}
            </span>
          </span>
          <span className="mt-1.5 block text-[12px] leading-snug text-grey/85">{claim.claim_text}</span>
          <span className="mt-1.5 block text-[11px] text-grey/55">
            → {groundedToLabel(claim)}
            {claimRefId(claim) && (
              <span className="ml-1 font-mono text-[10px] text-grey/40">
                {claimRefId(claim)!.slice(0, 8)}
              </span>
            )}
          </span>
        </span>
      )}
    </span>
  );
}

/* ── assistant message card ───────────────────────────────────────── */

function AssistantCard({
  message,
  onTrace,
}: {
  message: MessageOut;
  onTrace: (traceId: string) => void;
}) {
  const [openChip, setOpenChip] = useState<string | null>(null);

  const groundedRefs = message.claims.filter(isGroundedRef);
  const groundedCount = message.claims.filter((c) => c.status.toLowerCase() === "grounded").length;
  const sourceCount = distinctSourceCount(message.claims);

  return (
    <div className="max-w-[90%] self-start">
      <div className="mb-1.5 flex items-center gap-2 text-[11px] font-semibold text-grey/55">
        <span className="grid h-[18px] w-[18px] place-items-center rounded-[6px] bg-aston text-[10px] text-white">✦</span>
        AC · DocIntel
      </div>

      <div className="rounded-[13px] rounded-tl-[4px] border border-linen bg-canvas px-4 py-3">
        <p className="whitespace-pre-wrap text-[13.5px] leading-relaxed text-[#2c3530]">{message.content}</p>

        {/* citation chips — one per grounded claim */}
        {groundedRefs.length > 0 && (
          <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
            <span className="mr-0.5 text-[10.5px] text-grey/45">Citations</span>
            {groundedRefs.map((claim, i) => {
              const label = `F${i + 1}`;
              return (
                <CitationChip
                  key={claim.id}
                  label={label}
                  claim={claim}
                  open={openChip === claim.id}
                  onToggle={() => setOpenChip((cur) => (cur === claim.id ? null : claim.id))}
                />
              );
            })}
          </div>
        )}

        {/* answer footer */}
        <div className="mt-3 flex flex-wrap items-center gap-3 text-[11.5px]">
          {message.trace_id ? (
            <button
              type="button"
              onClick={() => onTrace(message.trace_id as string)}
              className="inline-flex items-center gap-1.5 rounded-[8px] bg-[#f0f5ef] px-2.5 py-1.5 font-semibold text-aston outline-none transition-colors hover:bg-aston/10 focus-visible:ring-2 focus-visible:ring-gold"
            >
              <span className="grid h-[15px] w-[15px] place-items-center rounded-full border-[1.5px] border-aston font-serif text-[10px] italic">
                i
              </span>
              How I got this
            </button>
          ) : (
            <span className="text-[11px] text-grey/35">no trace</span>
          )}

          {groundedCount > 0 && (
            <span className="inline-flex items-center gap-1.5 font-semibold text-aston">
              <span aria-hidden>✓</span>
              {groundedCount} {pluralize(groundedCount, "claim")} grounded
            </span>
          )}

          {sourceCount > 0 && (
            <span className="text-grey/55">
              · {sourceCount} {pluralize(sourceCount, "source")}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

/* ── one message (user bubble or assistant card) ─────────────────── */

function MessageRow({
  message,
  onTrace,
}: {
  message: MessageOut;
  onTrace: (traceId: string) => void;
}) {
  if (isAssistant(message.role)) {
    return <AssistantCard message={message} onTrace={onTrace} />;
  }
  return (
    <div className="max-w-[78%] self-end rounded-[13px] rounded-br-[4px] bg-forest px-3.5 py-2.5 text-[13px] text-linen">
      <p className="whitespace-pre-wrap">{message.content}</p>
    </div>
  );
}

/* ── screen ───────────────────────────────────────────────────────── */

export function AskScreen() {
  const { data: list, isLoading: listLoading } = useConversations();
  const conversations = useMemo(() => list?.conversations ?? [], [list]);

  // Selection: `undefined` = nothing chosen yet → default to the most recent
  // conversation (so the seeded grounded thread shows on mount); `null` = the
  // user explicitly opened a fresh "+ New" thread; a string = an explicit pick.
  const [selectedId, setSelectedId] = useState<string | null | undefined>(undefined);

  // Effective active conversation, derived during render (no effect needed).
  const activeId = selectedId === undefined ? conversations[0]?.id ?? null : selectedId;

  const { data: detail, isLoading: detailLoading, error: detailError } = useConversation(
    activeId ?? undefined,
  );

  const [draft, setDraft] = useState("");
  // Optimistic user bubble — kept visible even if the live answer errors.
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);

  const ask = useAsk((conversationId) => {
    setSelectedId(conversationId);
    setPendingQuestion(null);
  });

  // Trace drawer state.
  const [traceId, setTraceId] = useState<string | null>(null);
  const [traceOpen, setTraceOpen] = useState(false);
  function openTrace(id: string) {
    setTraceId(id);
    setTraceOpen(true);
  }

  // Autoscroll to newest message.
  const threadRef = useRef<HTMLDivElement>(null);
  const messages = detail?.messages ?? [];
  useEffect(() => {
    const el = threadRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages.length, pendingQuestion, ask.isPending]);

  function submit() {
    const q = draft.trim();
    if (!q || ask.isPending) return;
    setPendingQuestion(q);
    setDraft("");
    ask.reset();
    ask.mutate({ question: q, conversationId: activeId });
  }

  function newThread() {
    setSelectedId(null); // explicit empty thread — opt out of the default
    setPendingQuestion(null);
    setDraft("");
    ask.reset();
  }

  function selectConversation(id: string) {
    setSelectedId(id);
    setPendingQuestion(null);
    ask.reset();
  }

  const showEmpty = !activeId && !pendingQuestion && !ask.isPending && messages.length === 0;

  return (
    <div className="flex min-h-0 flex-1">
      {/* history rail (optional affordance) */}
      <aside className="hidden w-56 shrink-0 flex-col border-r border-linen bg-paper/40 md:flex">
        <div className="px-3 pt-4">
          <button
            type="button"
            onClick={newThread}
            className="flex w-full items-center justify-center gap-1.5 rounded-[9px] border border-linen bg-canvas px-3 py-2 text-[12.5px] font-semibold text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
          >
            <span aria-hidden>+</span> New question
          </button>
        </div>
        <div className="eyebrow mt-4 px-4 pb-1.5">History</div>
        <div className="min-h-0 flex-1 overflow-auto px-2 pb-3">
          {listLoading ? (
            <div className="px-2 py-2 text-[12px] text-grey/45">Loading…</div>
          ) : conversations.length === 0 ? (
            <div className="px-2 py-2 text-[12px] text-grey/40">No conversations yet.</div>
          ) : (
            conversations.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => selectConversation(c.id)}
                className={cn(
                  "mb-0.5 block w-full rounded-[8px] px-2.5 py-2 text-left outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
                  c.id === activeId ? "bg-linen/70" : "hover:bg-linen/40",
                )}
              >
                <div className="truncate text-[12.5px] font-semibold text-forest">{c.title ?? "Conversation"}</div>
                {c.last_message_preview && (
                  <div className="mt-0.5 truncate text-[11px] text-grey/55">{c.last_message_preview}</div>
                )}
              </button>
            ))
          )}
        </div>
      </aside>

      {/* chat column */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* thread */}
        <div ref={threadRef} className="flex min-h-0 flex-1 flex-col gap-4 overflow-auto px-6 py-6">
          {detailError ? (
            <div className="self-center rounded-[12px] border border-clay/30 bg-clay/[0.06] px-5 py-4 text-[13px] text-clay">
              Couldn’t load this conversation. {detailError instanceof Error ? detailError.message : "Please try again."}
            </div>
          ) : detailLoading && messages.length === 0 ? (
            <div className="self-center text-[13px] text-grey/45">Loading conversation…</div>
          ) : showEmpty ? (
            <div className="m-auto max-w-md text-center">
              <div className="mx-auto grid h-11 w-11 place-items-center rounded-[12px] bg-aston text-[18px] text-white">✦</div>
              <div className="mt-3 font-serif text-[19px] text-forest">Ask anything about your funds</div>
              <p className="mt-1.5 text-[13px] leading-relaxed text-grey/60">
                Ask a question about the funds, returns, or terms — every answer is grounded and traced.
              </p>
            </div>
          ) : (
            <>
              {messages.map((m) => (
                <MessageRow key={m.id} message={m} onTrace={openTrace} />
              ))}

              {/* optimistic user bubble for an in-flight / failed live question */}
              {pendingQuestion && (
                <div className="max-w-[78%] self-end rounded-[13px] rounded-br-[4px] bg-forest px-3.5 py-2.5 text-[13px] text-linen">
                  <p className="whitespace-pre-wrap">{pendingQuestion}</p>
                </div>
              )}
              {ask.isPending && (
                <div className="self-start text-[12px] text-grey/45">
                  <span className="inline-flex items-center gap-1.5">
                    <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-aston" />
                    Thinking…
                  </span>
                </div>
              )}
            </>
          )}
        </div>

        {/* composer */}
        <div className="border-t border-linen bg-[#fcfbf8] px-6 pb-4 pt-3.5">
          {/* suggested questions */}
          <div className="mb-2.5 flex flex-wrap gap-1.5">
            {SUGGESTIONS.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => setDraft(s)}
                className="rounded-full border border-linen bg-canvas px-3 py-1.5 text-[11.5px] text-grey/70 outline-none transition-colors hover:border-beige focus-visible:ring-2 focus-visible:ring-gold"
              >
                {s}
              </button>
            ))}
          </div>

          {/* input row */}
          <div className="flex items-end gap-2.5 rounded-[13px] border border-[#dcd8cc] bg-canvas px-3.5 py-2">
            <textarea
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  submit();
                }
              }}
              rows={1}
              placeholder="Ask about any fund, return, or term…"
              className="max-h-32 min-h-[24px] flex-1 resize-none bg-transparent py-1 text-[13.5px] text-forest outline-none placeholder:text-grey/40"
            />
            <button
              type="button"
              onClick={submit}
              disabled={!draft.trim() || ask.isPending}
              aria-label="Send"
              className="grid h-9 w-9 shrink-0 place-items-center rounded-[9px] bg-aston text-[15px] text-white outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:cursor-not-allowed disabled:opacity-40"
            >
              ↑
            </button>
          </div>

          {/* graceful live-failure note — no OPENAI_API_KEY on the API in dev */}
          {ask.isError && (
            <div className="mt-2.5 flex items-start gap-2 rounded-[10px] border border-clay/30 bg-clay/[0.07] px-3 py-2 text-[12px] text-clay">
              <span className="mt-0.5 shrink-0" aria-hidden>
                ⚑
              </span>
              <span>
                Live answers need an <code className="font-mono text-[11.5px]">OPENAI_API_KEY</code> on the API — the
                conversation above is a saved example.
              </span>
            </div>
          )}
        </div>
      </div>

      <TraceDrawer traceId={traceId} open={traceOpen} onOpenChange={setTraceOpen} />
    </div>
  );
}
