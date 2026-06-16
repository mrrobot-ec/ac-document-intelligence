"use client";
import { useMemo, useState } from "react";
import { cn } from "@/lib/cn";
import { fmtPct, fmtSignedPct } from "@/lib/format";
import { useFundStrategies, useReturns, type ReturnsFilters, type ReturnsResponse } from "@/lib/api/hooks";
import { KpiCard } from "@/components/patterns/kpi-card";
import { PivotTable, type SelectedCell } from "@/components/returns/pivot-table";
import { ProvenanceDrawer } from "@/components/returns/provenance-drawer";
import { downloadReturnsCsv } from "@/components/returns/csv";

interface Stats {
  funds: number;
  verifiedPct: number | null;
  bestMonth: number | null;
  flagged: number;
}

function computeStats(data: ReturnsResponse): Stats {
  let total = 0;
  let verified = 0;
  let flagged = 0;
  let bestMonth: number | null = null;
  for (const row of data.rows) {
    for (const cell of Object.values(row.cells)) {
      total += 1;
      if (cell.status === "verified") verified += 1;
      else flagged += 1;
      if (bestMonth === null || cell.value > bestMonth) bestMonth = cell.value;
    }
  }
  return {
    funds: data.rows.length,
    verifiedPct: total > 0 ? verified / total : null,
    bestMonth,
    flagged,
  };
}

export function ReturnsExplorer() {
  const [filters, setFilters] = useState<ReturnsFilters>({});
  const [selected, setSelected] = useState<SelectedCell | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const { data, isLoading, error } = useReturns(filters);
  const { data: strategies } = useFundStrategies();

  // The KPI strip reads as portfolio-level headline stats, so it must stay global
  // even when the table is narrowed to "Flagged only". The `status` filter makes the
  // backend drop verified cells from rows (e.g. 13 funds/95% verified collapses to
  // 5 funds/88% over the flagged slice), which would silently corrupt the headline.
  // Derive the strip from a status-unfiltered fetch (year/strategy still scope it, as
  // a user would expect); the pivot table below keeps the full filter incl. status.
  const kpiFilters = useMemo<ReturnsFilters>(
    () => ({ year: filters.year, strategy: filters.strategy }),
    [filters.year, filters.strategy],
  );
  const { data: kpiData } = useReturns(kpiFilters);

  const stats = useMemo(() => (kpiData ? computeStats(kpiData) : null), [kpiData]);

  function openCell(sel: SelectedCell) {
    setSelected(sel);
    setDrawerOpen(true);
  }

  const isEmpty = !!data && (data.year === null || data.rows.length === 0);

  return (
    <div className="flex-1 overflow-auto px-7 py-5">
      {/* Stat strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <KpiCard label="Funds" value={stats ? stats.funds : "—"} />
        <KpiCard
          label="Auto-verified"
          tone="none"
          value={stats && stats.verifiedPct !== null ? fmtPct(stats.verifiedPct, 0) : "—"}
          sub={<span className="text-golddk">across all cells</span>}
        />
        <KpiCard
          label="Best month"
          tone="pos"
          value={stats && stats.bestMonth !== null ? fmtSignedPct(stats.bestMonth) : "—"}
        />
        <KpiCard label="Flagged" tone={stats && stats.flagged > 0 ? "neg" : "none"} value={stats ? stats.flagged : "—"} />
      </div>

      {/* Filter bar */}
      <div className="mt-5 flex flex-wrap items-center gap-2.5">
        {/* Year segmented control */}
        {data && data.years.length > 0 && (
          <div className="inline-flex overflow-hidden rounded-[9px] border border-linen bg-canvas">
            {data.years.map((y) => {
              const active = (filters.year ?? data.year) === y;
              return (
                <button
                  key={y}
                  type="button"
                  onClick={() => setFilters((f) => ({ ...f, year: y }))}
                  className={cn(
                    "px-3 py-1.5 text-[12px] font-medium tnum outline-none transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-gold",
                    active ? "bg-aston text-canvas" : "text-grey/70 hover:bg-linen/50",
                  )}
                >
                  {y}
                </button>
              );
            })}
          </div>
        )}

        {/* Strategy dropdown */}
        <select
          value={filters.strategy ?? ""}
          onChange={(e) => setFilters((f) => ({ ...f, strategy: e.target.value || undefined }))}
          className="rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] text-grey/80 outline-none focus-visible:ring-2 focus-visible:ring-gold"
          aria-label="Strategy"
        >
          <option value="">All strategies</option>
          {(strategies ?? []).map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>

        {/* Flagged-only toggle */}
        <button
          type="button"
          onClick={() => setFilters((f) => ({ ...f, status: f.status === "flagged" ? undefined : "flagged" }))}
          aria-pressed={filters.status === "flagged"}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-[9px] border px-3 py-1.5 text-[12px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
            filters.status === "flagged"
              ? "border-clay/40 bg-clay/10 text-clay"
              : "border-linen bg-canvas text-grey/70 hover:bg-linen/50",
          )}
        >
          <span className={cn("h-1.5 w-1.5 rounded-full", filters.status === "flagged" ? "bg-clay" : "bg-grey/30")} />
          Flagged only
        </button>

        {/* CSV export */}
        <button
          type="button"
          onClick={() => {
            if (data && data.year !== null) downloadReturnsCsv(data.rows, data.year);
          }}
          disabled={!data || data.year === null || data.rows.length === 0}
          className="ml-auto inline-flex items-center gap-1.5 rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] font-medium text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-40"
        >
          Export CSV ↓
        </button>
      </div>

      {/* Body */}
      <div className="mt-4">
        {isLoading && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading…</div>
        )}

        {error && !isLoading && (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load returns. {error instanceof Error ? error.message : "Please try again."}
          </div>
        )}

        {!isLoading && !error && isEmpty && (
          <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
            <div className="font-serif text-[15px] text-forest">No returns yet</div>
            <p className="mt-1 max-w-sm text-[12.5px] text-grey/55">
              Ingest documents to populate the pivot.
            </p>
          </div>
        )}

        {!isLoading && !error && data && !isEmpty && data.year !== null && (
          <PivotTable rows={data.rows} year={data.year} selected={selected} onSelect={openCell} />
        )}
      </div>

      {/* Provenance drawer */}
      <ProvenanceDrawer
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
        target={
          selected
            ? {
                fundName: selected.row.name,
                shareClass: selected.row.share_class,
                ym: selected.ym,
                cell: selected.cell,
              }
            : null
        }
      />
    </div>
  );
}
