"use client";
import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { cn } from "@/lib/cn";
import { fmtMetric, metricLabel, sortRows, type SortDir } from "@/lib/dashboard-format";
import type { MetricRow, MetricsTable as MetricsTableData } from "@/lib/api/hooks";

/**
 * Long-form labels for the metric columns, shown as a `title` tooltip on the
 * header. Keyed on the RAW backend metric key (the API's `columns` entries).
 */
const METRIC_TITLES: Record<string, string> = {
  cumulative_return: "Cumulative return over the full period (geometric)",
  annualized_return: "Compound annual growth rate (annualised)",
  annualized_vol: "Annualised volatility of monthly returns",
  sharpe: "Sharpe ratio (excess return / volatility)",
  sortino: "Sortino ratio (excess return / downside volatility)",
  max_drawdown: "Maximum peak-to-trough drawdown",
  calmar: "Calmar ratio (CAGR / |MaxDD|)",
  pct_positive_months: "Share of positive months",
  lag1_autocorr: "Lag-1 autocorrelation (return-smoothing proxy)",
  smoothing_adj_sharpe: "Smoothing-adjusted Sharpe (Lo 2002)",
  correlation: "Correlation to the benchmark",
  beta: "Beta to the benchmark",
  alpha_ann: "Annualised alpha vs. the benchmark",
  tracking_error: "Tracking error vs. the benchmark (annualised)",
  information_ratio: "Information ratio (active return / tracking error)",
};

/** Chips for the per-fund data-quality flags. */
function FlagChips({ flags, smoothingNote }: { flags: MetricRow["flags"]; smoothingNote?: string }) {
  if (!flags.smoothing && !flags.short_track) return null;
  return (
    <span className="ml-2 inline-flex items-center gap-1 align-middle">
      {flags.smoothing && (
        <span
          title={smoothingNote ?? "Returns show smoothing (autocorrelation) — risk metrics may understate."}
          className="rounded-md bg-clay/15 px-1.5 py-0.5 text-[9.5px] font-semibold text-clay"
        >
          Smoothing
        </span>
      )}
      {flags.short_track && (
        <span
          title="Short track record (under 12 months) — metrics are provisional."
          className="rounded-md bg-gold/20 px-1.5 py-0.5 text-[9.5px] font-semibold text-golddk"
        >
          Short track
        </span>
      )}
    </span>
  );
}

/** Arrow glyph for the active sort column. */
function SortArrow({ active, dir }: { active: boolean; dir: SortDir }) {
  if (!active) return <span className="ml-1 text-grey/25" aria-hidden>↕</span>;
  return (
    <span className="ml-1 text-aston" aria-hidden>
      {dir === "asc" ? "↑" : "↓"}
    </span>
  );
}

export function MetricsTable({ datasetId, table }: { datasetId: string; table: MetricsTableData }) {
  const router = useRouter();
  // Default: sort by the first metric column, descending (best first).
  const firstCol = table.columns[0] ?? "name";
  const [sortKey, setSortKey] = useState<string>(firstCol);
  const [sortDir, setSortDir] = useState<SortDir>("desc");

  const sorted = useMemo(() => sortRows(table.rows, sortKey, sortDir), [table.rows, sortKey, sortDir]);

  function onSort(col: string) {
    if (col === sortKey) {
      setSortDir((d) => (d === "asc" ? "desc" : "asc"));
    } else {
      setSortKey(col);
      // Names default ascending (A→Z); metrics default descending (high→low).
      setSortDir(col === "name" ? "asc" : "desc");
    }
  }

  function ariaSort(col: string): "ascending" | "descending" | "none" {
    if (col !== sortKey) return "none";
    return sortDir === "asc" ? "ascending" : "descending";
  }

  return (
    <div className="overflow-x-auto rounded-[12px] border border-linen bg-canvas">
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th aria-sort={ariaSort("name")} className="sticky left-0 z-[1] bg-canvas px-3 py-2 text-left">
              <button
                type="button"
                onClick={() => onSort("name")}
                className="eyebrow inline-flex items-center font-semibold outline-none hover:text-forest focus-visible:underline"
              >
                Fund
                <SortArrow active={sortKey === "name"} dir={sortDir} />
              </button>
            </th>
            {table.columns.map((col) => (
              <th key={col} aria-sort={ariaSort(col)} className="px-3 py-2 text-right">
                <button
                  type="button"
                  onClick={() => onSort(col)}
                  title={METRIC_TITLES[col] ?? col}
                  className="inline-flex items-center text-[10.5px] font-semibold tracking-[0.04em] outline-none hover:text-forest focus-visible:underline"
                >
                  {metricLabel(col)}
                  <SortArrow active={sortKey === col} dir={sortDir} />
                </button>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sorted.map((row) => (
            <tr
              key={row.fund_id}
              onClick={() => router.push(`/universe/${datasetId}/funds/${row.fund_id}`)}
              className="cursor-pointer transition-colors hover:bg-paper/60"
            >
              <td className="sticky left-0 z-[1] border-b border-t border-linen bg-canvas px-3 py-2">
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    router.push(`/universe/${datasetId}/funds/${row.fund_id}`);
                  }}
                  className="text-left outline-none focus-visible:underline"
                >
                  <span className="block font-serif text-[12.5px] font-medium text-forest">
                    {row.name}
                    <FlagChips flags={row.flags} smoothingNote={row.values["smoothing_adj_sharpe"]?.note} />
                  </span>
                  <span className="mt-0.5 block text-[10.5px] text-grey/55">
                    {row.strategy ?? "—"} · {row.n_months}m
                  </span>
                </button>
              </td>
              {table.columns.map((col) => {
                const cell = row.values[col] ?? null;
                return (
                  <td
                    key={col}
                    title={cell?.note || undefined}
                    className={cn(
                      "border-b border-linen px-3 py-2 text-right font-mono text-[11.5px] tnum",
                      cell === null ? "text-grey/35" : "text-grey/75",
                    )}
                  >
                    {fmtMetric(col, cell?.value ?? null)}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
