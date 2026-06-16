"use client";
import { KpiCard } from "@/components/patterns/kpi-card";

/** Statuses that count as "in flight" through the pipeline. */
const PROCESSING_STATES = ["extracting", "verifying", "classifying", "downloading", "resolving"] as const;

export function SummaryCards({ counts }: { counts: { [status: string]: number } | undefined }) {
  const c = counts ?? {};
  const ready = c.ready ?? 0;
  const processing = PROCESSING_STATES.reduce((sum, s) => sum + (c[s] ?? 0), 0);
  const needsReview = c.needs_review ?? 0;
  const total = Object.values(c).reduce((sum, n) => sum + n, 0);

  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      <KpiCard label="Ready" tone="pos" value={ready} />
      <KpiCard
        label="Processing"
        value={<span className="text-golddk">{processing}</span>}
        sub={processing > 0 ? <span className="text-golddk">in the pipeline</span> : undefined}
      />
      <KpiCard label="Needs review" tone={needsReview > 0 ? "neg" : "none"} value={needsReview} />
      <KpiCard label="Total" value={total} />
    </div>
  );
}
