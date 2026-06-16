"use client";
import { useRecompute } from "@/lib/api/hooks";

/**
 * "Recompute" action for the dashboard header. Posts to the recompute endpoint
 * (202) and lets the hook handle the metrics/dataset invalidations. Disabled +
 * relabelled while the request is in flight; a one-shot confirmation/error note
 * sits to the left of the button.
 */
export function RecomputeButton({ datasetId }: { datasetId: string }) {
  const recompute = useRecompute(datasetId);

  return (
    <div className="flex items-center gap-2">
      {recompute.isSuccess && !recompute.isPending && (
        <span className="text-[11px] text-aston">Recompute queued ✓</span>
      )}
      {recompute.isError && (
        <span className="text-[11px] text-clay">
          {recompute.error instanceof Error ? recompute.error.message : "Recompute failed."}
        </span>
      )}
      <button
        type="button"
        onClick={() => recompute.mutate()}
        disabled={recompute.isPending}
        className="inline-flex items-center gap-1.5 rounded-[10px] border border-linen bg-canvas px-3.5 py-2 text-[12px] font-semibold text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
      >
        {recompute.isPending ? "Recomputing…" : "↻ Recompute"}
      </button>
    </div>
  );
}
