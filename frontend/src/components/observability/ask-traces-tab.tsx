"use client";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { useConversations, type ConversationListItem } from "@/lib/api/hooks";
import { TraceDrawer } from "@/components/trace/trace-drawer";

function fmtWhen(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

export function AskTracesTab() {
  const { data, isLoading, error } = useConversations();
  const [traceId, setTraceId] = useState<string | null>(null);
  const [open, setOpen] = useState(false);

  function viewTrace(id: string) {
    setTraceId(id);
    setOpen(true);
  }

  if (error) {
    return (
      <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
        Couldn’t load Ask history. {error instanceof Error ? error.message : "Please try again."}
      </div>
    );
  }
  if (isLoading) {
    return <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading Ask history…</div>;
  }

  const conversations = data?.conversations ?? [];

  if (conversations.length === 0) {
    return (
      <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
        <div className="font-serif text-[18px] text-forest">No Ask conversations yet</div>
        <p className="mt-1.5 max-w-sm text-[13px] text-grey/55">
          Every Ask turn is traced — questions you run will appear here with a full ⓘ trace of retrieval, SQL, and model calls.
        </p>
      </div>
    );
  }

  return (
    <>
      <div className="overflow-hidden rounded-[13px] border border-linen bg-canvas">
        {conversations.map((c: ConversationListItem, i) => (
          <div
            key={c.id}
            className={cn(
              "flex items-center gap-3 px-4 py-3",
              i < conversations.length - 1 && "border-b border-[#f4f2ea]",
            )}
          >
            <div className="min-w-0 flex-1">
              <div className="flex items-center gap-2">
                <span className="truncate text-[13px] font-semibold text-forest">{c.title ?? "Untitled conversation"}</span>
                <span className="shrink-0 rounded-[6px] bg-linen/70 px-1.5 py-0.5 font-mono text-[9.5px] text-grey/60 tnum">
                  {c.message_count} msg
                </span>
                {fmtWhen(c.created_at) && <span className="shrink-0 text-[10.5px] text-grey/45">{fmtWhen(c.created_at)}</span>}
              </div>
              {c.last_message_preview && (
                <p className="mt-1 truncate text-[12px] text-grey/60">{c.last_message_preview}</p>
              )}
            </div>

            {c.trace_id ? (
              <button
                type="button"
                onClick={() => viewTrace(c.trace_id as string)}
                className="shrink-0 rounded-[9px] border border-linen bg-paper/60 px-3 py-1.5 text-[12px] font-semibold text-aston outline-none transition-colors hover:bg-linen/60 focus-visible:ring-2 focus-visible:ring-gold"
              >
                View trace ⓘ
              </button>
            ) : (
              <span className="shrink-0 text-[11px] text-grey/35">no trace</span>
            )}
          </div>
        ))}
      </div>

      <TraceDrawer traceId={traceId} open={open} onOpenChange={setOpen} />
    </>
  );
}
