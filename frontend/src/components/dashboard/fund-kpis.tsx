"use client";
import { KpiCard } from "@/components/patterns/kpi-card";
import { fmtMetric } from "@/lib/dashboard-format";
import { ytdTone } from "@/lib/format";
import type { MetricRow } from "@/lib/api/hooks";

/**
 * The headline metrics surfaced as KPI cards on the drill-in, in display order.
 * `key` is the RAW backend metric key (how `row.values` is keyed); `label` is
 * the human-facing card title.
 */
const HEADLINE: { key: string; label: string }[] = [
  { key: "annualized_return", label: "CAGR" },
  { key: "annualized_vol", label: "Volatility" },
  { key: "sharpe", label: "Sharpe" },
  { key: "max_drawdown", label: "Max drawdown" },
];

/**
 * KPI strip for a fund drill-in: CAGR / Vol / Sharpe / MaxDD pulled from the
 * fund's metrics row. Each card shows the value, a sign-tinted tone for CAGR &
 * MaxDD, and the metric's convention `note` as an 11px footnote so the
 * methodology travels with the number.
 */
export function FundKpis({ row }: { row: MetricRow }) {
  return (
    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {HEADLINE.map(({ key, label }) => {
        const cell = row.values[key] ?? null;
        const value = cell?.value ?? null;
        // Tone only where a sign reads as good/bad; ratios stay neutral.
        const tone =
          key === "annualized_return" ? ytdTone(value) : key === "max_drawdown" ? "neg" : "none";
        return (
          <KpiCard
            key={key}
            label={label}
            value={fmtMetric(key, value)}
            tone={value === null ? "none" : tone}
            sub={cell?.note ? <span className="text-[11px] text-grey/55">{cell.note}</span> : undefined}
          />
        );
      })}
    </div>
  );
}
