"use client";
import { use } from "react";
import Link from "next/link";
import { useMemoDetail } from "@/lib/api/hooks";
import { fmtCreated } from "@/lib/universe-format";
import { MemoStatsChips } from "@/components/memo/memo-stats";
import { MemoBody } from "@/components/memo/memo-body";
import { ExportMarkdownButton } from "@/components/memo/export-markdown";

/* The audit view: header stats + Export Markdown, then the memo body (sections with
 * inline claim markers, the audit drawer, and the all-claims table). */

export default function MemoDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: memo, isLoading, error } = useMemoDetail(id);

  if (isLoading) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="header-wash border-b border-linen px-7 pb-5 pt-6 text-[13px] text-grey/50">
          Loading memo…
        </div>
      </div>
    );
  }

  const notFound =
    !!error &&
    ((error as { status?: number }).status === 404 ||
      /not found|404/i.test(error instanceof Error ? error.message : ""));

  if (notFound) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="header-wash grid min-h-[180px] place-items-center border-b border-linen px-7 text-center">
          <div>
            <div className="font-serif text-[20px] text-forest">Memo not found</div>
            <p className="mt-1 text-[13px] text-grey/60">This memo doesn’t exist or was removed.</p>
            <Link
              href="/memos"
              className="mt-3 inline-block rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] font-medium text-aston outline-none hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
            >
              ← Back to Memos
            </Link>
          </div>
        </div>
      </div>
    );
  }

  if (error || !memo) {
    return (
      <div className="flex-1 overflow-auto px-7 py-6">
        <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
          Couldn’t load this memo. {error instanceof Error ? error.message : "Please try again."}
        </div>
      </div>
    );
  }

  const sections = memo.sections ?? [];

  return (
    <div className="flex-1 overflow-auto">
      <header className="header-wash border-b border-linen px-7 pb-5 pt-6">
        <div className="text-[11px] text-grey/55">
          <Link href="/memos" className="text-grey/70 outline-none hover:text-forest focus-visible:underline">
            Memos
          </Link>{" "}
          / {memo.memo_id.slice(0, 8)}
        </div>
        <div className="mt-1 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="font-serif text-[26px] font-medium leading-tight text-forest">IC memo</h1>
            <div className="mt-1 flex flex-wrap items-center gap-x-3 text-[11.5px] text-grey/55">
              <span>
                Mandate <span className="font-mono text-grey/70">{memo.mandate_id.slice(0, 8)}</span>
              </span>
              <span className="font-mono text-grey/45">{memo.model}</span>
              <span>{fmtCreated(memo.created_at)}</span>
            </div>
          </div>
          <ExportMarkdownButton memoId={memo.memo_id} />
        </div>
        <div className="mt-3">
          <MemoStatsChips stats={memo.stats} />
        </div>
      </header>

      <div className="px-7 py-5">
        {sections.length === 0 ? (
          <div className="rounded-[13px] border border-linen bg-canvas px-6 py-8 text-center text-[12.5px] text-grey/50">
            This memo has no sections.
          </div>
        ) : (
          <MemoBody sections={sections} />
        )}
      </div>
    </div>
  );
}
