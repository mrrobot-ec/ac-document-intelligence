"use client";
import { use } from "react";
import Link from "next/link";
import { useDataset, useDatasetMetrics, useFundSeries } from "@/lib/api/hooks";
import { datasetDisplayName } from "@/lib/universe-format";
import { FundKpis } from "@/components/dashboard/fund-kpis";
import { GrowthChart, DrawdownChart } from "@/components/dashboard/series-charts";
import { MonthlyHeatmap } from "@/components/dashboard/monthly-heatmap";

function Card({ title, right, children }: { title: string; right?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="rounded-[13px] border border-linen bg-canvas px-4 py-3.5">
      <h3 className="mb-3 flex items-center text-[13px] font-bold text-forest">
        {title}
        {right && <span className="ml-auto text-[10.5px] font-medium text-grey/55">{right}</span>}
      </h3>
      {children}
    </div>
  );
}

export default function FundDrillInPage({ params }: { params: Promise<{ id: string; fundId: string }> }) {
  const { id, fundId } = use(params);
  const { data: detail } = useDataset(id);
  const { data: metrics } = useDatasetMetrics(id);
  const { data: series, isLoading, error } = useFundSeries(id, fundId);

  const row = metrics?.rows.find((r) => r.fund_id === fundId);
  const displayName = detail ? datasetDisplayName(detail.name) : "Dashboard";
  const fundName = row?.name ?? "Fund";

  return (
    <div className="flex-1 overflow-auto">
      <header className="header-wash border-b border-linen px-7 pb-5 pt-6">
        <div className="text-[11px] text-grey/55">
          <Link href="/universe" className="text-grey/70 outline-none hover:text-forest focus-visible:underline">
            Universe
          </Link>{" "}
          /{" "}
          <Link
            href={`/universe/${id}/dashboard`}
            className="text-grey/70 outline-none hover:text-forest focus-visible:underline"
          >
            {displayName}
          </Link>{" "}
          / {fundName}
        </div>
        <h1 className="mt-1 font-serif text-[26px] font-medium leading-tight text-forest">{fundName}</h1>
        {row && (
          <p className="mt-1 text-[12.5px] text-grey/60">
            {row.strategy ?? "—"} · {row.n_months} months
          </p>
        )}
      </header>

      <div className="flex flex-col gap-3.5 px-7 py-5">
        {row && <FundKpis row={row} />}

        {isLoading && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">
            Loading series…
          </div>
        )}

        {error && !isLoading && (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load this fund’s series. {error instanceof Error ? error.message : "Please try again."}
          </div>
        )}

        {!isLoading && !error && series && series.months.length === 0 && (
          <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
            <div className="font-serif text-[15px] text-forest">No return history</div>
            <p className="mt-1 max-w-sm text-[12.5px] text-grey/55">
              This fund has no monthly returns to chart.
            </p>
          </div>
        )}

        {!isLoading && !error && series && series.months.length > 0 && (
          <>
            <Card title="Growth of $1,000" right="Fund vs. benchmark, net">
              <GrowthChart series={series} />
            </Card>
            <Card title="Drawdown" right="Peak-to-trough">
              <DrawdownChart series={series} />
            </Card>
            <Card title="Monthly returns" right="% per month">
              <MonthlyHeatmap months={series.months} returns={series.returns} />
            </Card>
          </>
        )}
      </div>
    </div>
  );
}
