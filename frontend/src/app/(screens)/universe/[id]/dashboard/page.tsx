"use client";
import { use } from "react";
import Link from "next/link";
import { useDataset, useDatasetMetrics } from "@/lib/api/hooks";
import { datasetDisplayName } from "@/lib/universe-format";
import { benchmarkBadge, rfNote } from "@/lib/dashboard-format";
import { MetricsTable } from "@/components/dashboard/metrics-table";
import { RecomputeButton } from "@/components/dashboard/recompute-button";

export default function DatasetDashboardPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: detail } = useDataset(id);
  const { data: metrics, isLoading, error } = useDatasetMetrics(id);

  const displayName = detail ? datasetDisplayName(detail.name) : "Dashboard";

  return (
    <div className="flex-1 overflow-auto">
      {/* Header — dataset name + benchmark/rf provenance + Recompute. */}
      <header className="header-wash border-b border-linen px-7 pb-5 pt-6">
        <div className="text-[11px] text-grey/55">
          <Link href="/universe" className="text-grey/70 outline-none hover:text-forest focus-visible:underline">
            Universe
          </Link>{" "}
          /{" "}
          <Link
            href={`/universe/${id}`}
            className="text-grey/70 outline-none hover:text-forest focus-visible:underline"
          >
            {displayName}
          </Link>{" "}
          / Dashboard
        </div>
        <div className="mt-1 flex items-end justify-between gap-4">
          <div>
            <h1 className="font-serif text-[26px] font-medium leading-tight text-forest">{displayName}</h1>
            {metrics && (
              <div className="mt-2 flex flex-wrap items-center gap-2.5">
                {metrics.benchmark && (
                  <span className="inline-flex items-center rounded-md bg-aston/[0.08] px-2 py-1 text-[11px] font-medium text-aston">
                    {benchmarkBadge(metrics.benchmark)}
                  </span>
                )}
                <span className="text-[11px] text-grey/60">{rfNote(metrics.rf_source)}</span>
              </div>
            )}
          </div>
          <RecomputeButton datasetId={id} />
        </div>
      </header>

      <div className="px-7 py-5">
        {isLoading && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">
            Loading metrics…
          </div>
        )}

        {error && !isLoading && (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load metrics. {error instanceof Error ? error.message : "Please try again."}
          </div>
        )}

        {!isLoading && !error && metrics && metrics.rows.length === 0 && (
          <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
            <div className="font-serif text-[15px] text-forest">No metrics yet</div>
            <p className="mt-1 max-w-sm text-[12.5px] text-grey/55">
              This universe has no computed metrics. Recompute to generate the table.
            </p>
          </div>
        )}

        {!isLoading && !error && metrics && metrics.rows.length > 0 && (
          <MetricsTable datasetId={id} table={metrics} />
        )}
      </div>
    </div>
  );
}
