"use client";
import Link from "next/link";
import { useMemos } from "@/lib/api/hooks";
import { fmtCreated } from "@/lib/universe-format";
import { PageHeader } from "@/components/shell/page-header";
import { MemoStatsChips } from "@/components/memo/memo-stats";

/* The memo list: every generated IC memo with its mandate/dataset context, model, and
 * per-status claim stats — click through to the audit view. */

export default function MemosPage() {
  const { data, isLoading, error } = useMemos();
  const items = data?.items ?? [];

  return (
    <div className="flex-1 overflow-auto">
      <PageHeader title="Memos" subtitle="Generated IC memos and their claim-level audit." />
      <div className="px-7 py-5">
        {isLoading ? (
          <div className="rounded-[13px] border border-linen bg-canvas px-4 py-8 text-center text-[12.5px] text-grey/50">
            Loading memos…
          </div>
        ) : error ? (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load memos. {error instanceof Error ? error.message : "Please try again."}
          </div>
        ) : items.length === 0 ? (
          <div className="rounded-[13px] border border-linen bg-canvas px-6 py-8 text-center">
            <div className="font-serif text-[18px] text-forest">No memos yet</div>
            <p className="mx-auto mt-1 max-w-md text-[13px] text-grey/60">
              Run a mandate and draft an IC memo to see it here, fully audited claim by claim.
            </p>
            <Link
              href="/mandate"
              className="mt-4 inline-block rounded-[10px] border border-linen bg-canvas px-3.5 py-2 text-[12px] font-semibold text-aston outline-none hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
            >
              Go to Mandate →
            </Link>
          </div>
        ) : (
          <ul className="flex flex-col gap-2.5">
            {items.map((m) => (
              <li key={m.memo_id}>
                <Link
                  href={`/memos/${m.memo_id}`}
                  className="block rounded-[13px] border border-linen bg-canvas px-4 py-3.5 outline-none transition-colors hover:border-aston/30 hover:bg-paper/40 focus-visible:ring-2 focus-visible:ring-gold"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-serif text-[16px] font-medium text-forest">
                        IC memo · {m.memo_id.slice(0, 8)}
                      </div>
                      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11.5px] text-grey/55">
                        <span>
                          Mandate <span className="font-mono text-grey/70">{m.mandate_id.slice(0, 8)}</span>
                        </span>
                        <span>
                          Dataset <span className="font-mono text-grey/70">{m.dataset_id.slice(0, 8)}</span>
                        </span>
                        <span className="font-mono text-grey/45">{m.model}</span>
                        <span>{fmtCreated(m.created_at)}</span>
                      </div>
                    </div>
                    <MemoStatsChips stats={m.stats} size="sm" />
                  </div>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
