"use client";
import { useMemo } from "react";
import dynamic from "next/dynamic";
import { cn } from "@/lib/cn";
import { usePipelineStats, useLlmStats } from "@/lib/api/hooks";
import { KpiCard } from "@/components/patterns/kpi-card";
import type { DayRow, DocRow, StageRow } from "@/components/observability/pipeline-charts";

const chartFallback = (h = 150) => <div className="w-full animate-pulse rounded-lg bg-linen/40" style={{ height: h }} />;

// Recharts is client-only — load each chart without SSR (Next 16 RSC).
const CostPerDayChart = dynamic(() => import("@/components/observability/pipeline-charts").then((m) => m.CostPerDayChart), {
  ssr: false,
  loading: () => chartFallback(),
});
const CostPerDocChart = dynamic(() => import("@/components/observability/pipeline-charts").then((m) => m.CostPerDocChart), {
  ssr: false,
  loading: () => chartFallback(),
});
const StageLatencyChart = dynamic(() => import("@/components/observability/pipeline-charts").then((m) => m.StageLatencyChart), {
  ssr: false,
  loading: () => chartFallback(),
});

/* ── card shells (light surface, matches funds/review) ───────────── */

function Card({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("rounded-[13px] border border-linen bg-canvas px-4 py-3.5", className)}>{children}</div>;
}

function CardHead({ title, sub }: { title: string; sub?: React.ReactNode }) {
  return (
    <div className="mb-3">
      <h3 className="text-[13px] font-bold text-forest">{title}</h3>
      {sub && <div className="mt-0.5 text-[10.5px] text-grey/55">{sub}</div>}
    </div>
  );
}

const STAGE_LABELS: Record<string, string> = {
  classify: "Classify",
  extract: "Extract",
  verify: "Verify",
  resolve: "Resolve",
  embed: "Embed",
  ingest: "Ingest",
};

function stageLabel(stage: string): string {
  return STAGE_LABELS[stage] ?? stage.charAt(0).toUpperCase() + stage.slice(1);
}

function fmtMs(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`;
}

function docShort(name: string): string {
  const base = name.replace(/\.[a-z0-9]+$/i, "");
  return base.length > 8 ? `${base.slice(0, 8)}…` : base;
}

/* ── tab ─────────────────────────────────────────────────────────── */

export function PipelineTab() {
  const { data: pipeline, isLoading: pLoading, error: pError } = usePipelineStats();
  const { data: llm } = useLlmStats();

  /* KPI figures */
  const docsProcessed = useMemo(
    () => (pipeline ? Object.values(pipeline.documents).reduce((a, b) => a + b, 0) : 0),
    [pipeline],
  );
  const avgCostPerDoc = useMemo(() => {
    const rows = pipeline?.cost_per_doc ?? [];
    if (rows.length === 0) return null;
    return rows.reduce((a, r) => a + r.cost_usd, 0) / rows.length;
  }, [pipeline]);
  const extractP95 = useMemo(
    () => pipeline?.stage_p95_ms.find((s) => s.stage.toLowerCase() === "extract")?.p95 ?? null,
    [pipeline],
  );

  /* cost-per-day series, pivoted to one row per day with a column per model */
  const { dayRows, models } = useMemo(() => {
    const src = llm?.cost_per_day ?? [];
    const modelSet = new Set<string>();
    const byDay = new Map<string, DayRow>();
    for (const r of src) modelSet.add(r.model);
    const orderedModels = [...modelSet];
    for (const r of src) {
      const key = r.day;
      let row = byDay.get(key);
      if (!row) {
        const d = new Date(r.day);
        const label = Number.isNaN(d.getTime())
          ? r.day
          : d.toLocaleString("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
        row = { day: key, label };
        for (const m of orderedModels) row[m] = 0;
        byDay.set(key, row);
      }
      row[r.model] = (Number(row[r.model]) || 0) + r.cost_usd;
    }
    const rows = [...byDay.values()].sort((a, b) => a.day.localeCompare(b.day));
    return { dayRows: rows, models: orderedModels };
  }, [llm]);

  /* top-N cost per document */
  const docRows: DocRow[] = useMemo(() => {
    const rows = pipeline?.cost_per_doc ?? [];
    return [...rows]
      .sort((a, b) => b.cost_usd - a.cost_usd)
      .slice(0, 8)
      .map((r) => ({ name: r.name, short: docShort(r.name), cost: r.cost_usd }));
  }, [pipeline]);

  /* p95 by stage */
  const stageRows: StageRow[] = useMemo(() => {
    const rows = pipeline?.stage_p95_ms ?? [];
    const max = rows.reduce((m, r) => Math.max(m, r.p95), 0);
    return [...rows]
      .sort((a, b) => b.p95 - a.p95)
      .map((r) => ({ stage: r.stage, label: stageLabel(r.stage), ms: r.p95, hot: r.p95 === max && max > 0 }));
  }, [pipeline]);

  /* spend by model (sum cost_per_day) */
  const spend = useMemo(() => {
    const src = llm?.cost_per_day ?? [];
    const byModel = new Map<string, number>();
    for (const r of src) byModel.set(r.model, (byModel.get(r.model) ?? 0) + r.cost_usd);
    const rows = [...byModel.entries()].map(([model, cost]) => ({ model, cost })).sort((a, b) => b.cost - a.cost);
    const max = rows.reduce((m, r) => Math.max(m, r.cost), 0);
    return { rows, max };
  }, [llm]);

  const totalSpend = llm?.totals.cost_usd ?? 0;

  if (pError) {
    return (
      <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
        Couldn’t load pipeline stats. {pError instanceof Error ? pError.message : "Please try again."}
      </div>
    );
  }

  if (pLoading) {
    return <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading pipeline stats…</div>;
  }

  return (
    <div className="flex flex-col gap-3">
      {/* KPI strip */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <KpiCard label="Documents processed" value={docsProcessed} sub="across all statuses" />
        <KpiCard
          label="Auto-verified rate"
          tone="pos"
          value={<span className="text-golddk">{pipeline ? `${pipeline.auto_verified_pct.toFixed(1)}%` : "—"}</span>}
          sub="verified without human review"
        />
        <KpiCard label="Avg cost / document" value={avgCostPerDoc != null ? `$${avgCostPerDoc.toFixed(3)}` : "—"} sub="mean pipeline LLM spend" />
        <KpiCard label="p95 extract latency" value={extractP95 != null ? fmtMs(extractP95) : "—"} sub="extraction hot path" />
      </div>

      {/* row 1: cost per day + cost per doc */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[1.55fr_1fr]">
        <Card>
          <CardHead
            title="Cost per day"
            sub={
              <>
                {docsProcessed} docs · <b className="text-golddk">${totalSpend.toFixed(2)}</b> total · grouped by model
              </>
            }
          />
          {dayRows.length > 0 ? (
            <CostPerDayChart data={dayRows} models={models} />
          ) : (
            <div className="grid h-[150px] place-items-center text-[12px] text-grey/45">No spend recorded yet.</div>
          )}
        </Card>

        <Card>
          <CardHead title="Cost per document" sub="top 8 by spend" />
          {docRows.length > 0 ? (
            <CostPerDocChart data={docRows} />
          ) : (
            <div className="grid h-[150px] place-items-center text-[12px] text-grey/45">No documents costed yet.</div>
          )}
        </Card>
      </div>

      {/* row 2: p95 latency + spend by model */}
      <div className="grid grid-cols-1 gap-3 lg:grid-cols-[1.55fr_1fr]">
        <Card>
          <CardHead title="p95 latency by stage" sub="extraction dominates — parallel model calls" />
          {stageRows.length > 0 ? (
            <StageLatencyChart data={stageRows} />
          ) : (
            <div className="grid h-[150px] place-items-center text-[12px] text-grey/45">No stage timings yet.</div>
          )}
        </Card>

        <Card>
          <CardHead title="Spend by model" sub={`$${totalSpend.toFixed(2)} total`} />
          {spend.rows.length > 0 ? (
            <div className="flex flex-col gap-2.5 py-1">
              {spend.rows.map(({ model, cost }) => (
                <div key={model} className="flex items-center gap-2.5 text-[11.5px]">
                  <span className="w-[92px] shrink-0 truncate font-semibold text-forest">{model}</span>
                  <span className="h-[7px] flex-1 overflow-hidden rounded-[4px] bg-beige/25">
                    <span
                      className="block h-full rounded-[4px] bg-aston"
                      style={{ width: `${spend.max > 0 ? Math.max(2, (cost / spend.max) * 100) : 0}%` }}
                    />
                  </span>
                  <span className="w-[58px] shrink-0 text-right font-mono font-semibold text-golddk tnum">${cost.toFixed(2)}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="py-6 text-center text-[12px] text-grey/45">No model spend yet.</div>
          )}
        </Card>
      </div>
    </div>
  );
}
