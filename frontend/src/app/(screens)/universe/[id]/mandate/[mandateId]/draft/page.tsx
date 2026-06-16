"use client";
import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { postEventStream, type SseEvent } from "@/lib/live";
import { cn } from "@/lib/cn";
import { statusTone } from "@/lib/memo-format";

/* The streaming draft view. POSTs to /api/mandates/{id}/memo and renders `section`
 * events as they arrive (a shimmer skeleton stands in for sections not yet written).
 * `done` → replace into /memos/{memo_id}; `error` (or an HTTP failure, e.g. no
 * OPENAI_API_KEY) → a clay banner with the keyless-demo guidance + retry.
 *
 * The stream lives in DraftStream, remounted via a `key` on each retry so every attempt
 * starts from fresh state (no synchronous state-reset inside the effect). */

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

/* The section outline the service writes, in order, so we can show titled skeletons
 * before each section's event lands (mirrors memo/service.py SECTION_OUTLINE + appendix). */
const OUTLINE: { name: string; title: string }[] = [
  { name: "exec_summary", title: "Executive Summary" },
  { name: "key_terms", title: "Key Terms" },
  { name: "performance", title: "Performance vs Benchmark" },
  { name: "risks_mitigants", title: "Risks and Mitigating Factors" },
  { name: "fees_liquidity_vs_mandate", title: "Fees & Effective Liquidity vs Mandate" },
  { name: "recommendation", title: "Recommendation" },
  { name: "data_appendix", title: "Data Appendix" },
];

interface ClaimLite {
  claim_text: string;
  status: string;
}
interface BlockLite {
  text: string;
  claims: ClaimLite[];
}
interface SectionEvent {
  name: string;
  title: string;
  index: number;
  regenerated: boolean;
  blocks: BlockLite[];
}

type Phase = "streaming" | "done" | "error";

function StreamedBlock({ block }: { block: BlockLite }) {
  return (
    <p className="text-[13px] leading-relaxed text-grey/90">
      {block.text}
      {block.claims.map((c, i) => {
        const tone = statusTone(c.status);
        return (
          <sup
            key={i}
            title={c.status}
            className={cn(
              "ml-0.5 rounded px-1 text-[9px] font-bold",
              tone === "good" && "bg-aston/12 text-aston",
              tone === "sourced" && "bg-gold/20 text-golddk",
              tone === "neutral" && "bg-grey/10 text-grey/70",
              tone === "loud" && "bg-clay text-canvas",
            )}
          >
            {i + 1}
          </sup>
        );
      })}
    </p>
  );
}

function Skeleton({ title }: { title: string }) {
  return (
    <section>
      <h2 className="mb-2.5 font-serif text-[19px] font-medium text-grey/40">{title}</h2>
      <div className="space-y-2 motion-safe:animate-pulse">
        <div className="h-3 w-full rounded bg-linen" />
        <div className="h-3 w-11/12 rounded bg-linen" />
        <div className="h-3 w-9/12 rounded bg-linen" />
      </div>
    </section>
  );
}

function DraftStream({
  id,
  mandateId,
  onRetry,
}: {
  id: string;
  mandateId: string;
  onRetry: () => void;
}) {
  const router = useRouter();
  const [sections, setSections] = useState<Map<string, SectionEvent>>(new Map());
  const [phase, setPhase] = useState<Phase>("streaming");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const onEvent = useCallback(
    (e: SseEvent) => {
      if (e.event === "section") {
        try {
          const payload = JSON.parse(e.data) as SectionEvent;
          setSections((prev) => {
            const next = new Map(prev);
            next.set(payload.name, payload);
            return next;
          });
        } catch {
          /* ignore a malformed frame; the stream continues */
        }
      } else if (e.event === "done") {
        try {
          const payload = JSON.parse(e.data) as { memo_id?: string };
          if (payload.memo_id) {
            setPhase("done");
            router.replace(`/memos/${payload.memo_id}`);
            return;
          }
        } catch {
          /* fall through to error */
        }
        setPhase("error");
        setErrorMsg("The memo finished but no id was returned.");
      } else if (e.event === "error") {
        setPhase("error");
        let detail = "";
        try {
          const p = JSON.parse(e.data) as { detail?: string; title?: string };
          detail = p.detail ?? p.title ?? "";
        } catch {
          /* keep generic */
        }
        setErrorMsg(detail || null);
      }
    },
    [router],
  );

  useEffect(() => {
    const controller = new AbortController();
    postEventStream(`${API_BASE}/api/mandates/${mandateId}/memo`, {
      onEvent,
      signal: controller.signal,
    }).catch((err: unknown) => {
      if (controller.signal.aborted) return;
      // HTTP failure (e.g. missing OPENAI_API_KEY → 5xx) surfaces here before any event.
      setPhase("error");
      setErrorMsg(err instanceof Error ? err.message : null);
    });
    return () => controller.abort();
  }, [mandateId, onEvent]);

  const written = OUTLINE.filter((o) => sections.has(o.name)).length;

  return (
    <>
      <header className="header-wash border-b border-linen px-7 pb-5 pt-6">
        <div className="text-[11px] text-grey/55">
          <Link
            href={`/universe/${id}/mandate?mandate=${mandateId}`}
            className="text-grey/70 outline-none hover:text-forest focus-visible:underline"
          >
            ← Mandate results
          </Link>
        </div>
        <h1 className="mt-1 font-serif text-[26px] font-medium leading-tight text-forest">
          Drafting IC memo
        </h1>
        <p className="mt-1 text-[13px] text-grey/70">
          {phase === "streaming"
            ? `Writing and verifying section by section… ${written}/${OUTLINE.length}`
            : phase === "done"
              ? "Done — opening the memo…"
              : "Generation stopped."}
        </p>
      </header>

      <div className="px-7 py-5">
        {phase === "error" ? (
          <div className="rounded-[13px] border border-clay/30 bg-clay/[0.06] p-5">
            <div className="text-[14px] font-semibold text-clay">Live generation needs an OpenAI key</div>
            <p className="mt-1.5 max-w-prose text-[12.5px] leading-relaxed text-clay/90">
              The memo service couldn’t complete this draft. Live generation requires an
              <span className="font-mono"> OPENAI_API_KEY</span> on the API — see{" "}
              <span className="font-mono">docs/runbooks/go-live.md</span>. The seeded demo memo shows
              the finished result (sections, claims, and the audit drawer) without a key.
            </p>
            {errorMsg && <p className="mt-2 font-mono text-[11px] text-clay/70">{errorMsg}</p>}
            <div className="mt-3 flex items-center gap-2">
              <button
                type="button"
                onClick={onRetry}
                className="rounded-[10px] bg-clay px-3 py-1.5 text-[12px] font-semibold text-canvas outline-none hover:bg-clay/90 focus-visible:ring-2 focus-visible:ring-gold"
              >
                Retry
              </button>
              <Link
                href="/memos"
                className="rounded-[10px] border border-linen bg-canvas px-3 py-1.5 text-[12px] font-semibold text-aston outline-none hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
              >
                View memos
              </Link>
            </div>
          </div>
        ) : (
          <article className="space-y-6">
            {OUTLINE.map((o) => {
              const s = sections.get(o.name);
              if (!s) return <Skeleton key={o.name} title={o.title} />;
              return (
                <section key={o.name} aria-labelledby={`draft-${o.name}`}>
                  <h2
                    id={`draft-${o.name}`}
                    className="mb-2.5 flex items-center gap-2 font-serif text-[19px] font-medium text-forest"
                  >
                    {s.title}
                    {s.regenerated && (
                      <span className="rounded bg-gold/20 px-1.5 py-0.5 text-[9.5px] font-semibold uppercase tracking-wide text-golddk">
                        regenerated
                      </span>
                    )}
                  </h2>
                  <div className="space-y-2.5">
                    {s.blocks.map((b, i) => (
                      <StreamedBlock key={i} block={b} />
                    ))}
                  </div>
                </section>
              );
            })}
          </article>
        )}
      </div>
    </>
  );
}

export default function DraftPage({
  params,
}: {
  params: Promise<{ id: string; mandateId: string }>;
}) {
  const { id, mandateId } = use(params);
  // Bump `attempt` to remount DraftStream with fresh state on retry.
  const [attempt, setAttempt] = useState(0);
  return (
    <div className="flex-1 overflow-auto">
      <DraftStream
        key={attempt}
        id={id}
        mandateId={mandateId}
        onRetry={() => setAttempt((a) => a + 1)}
      />
    </div>
  );
}
