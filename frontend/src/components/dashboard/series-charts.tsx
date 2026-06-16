"use client";
import {
  Area,
  AreaChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipProps,
} from "recharts";
import { fmtMonth, fmtPct } from "@/lib/format";
import type { FundSeries } from "@/lib/api/hooks";

/**
 * Drill-in charts for one fund's series, built on recharts to mirror the house
 * pattern in `components/funds/performance-chart.tsx` (same tokens, tooltip
 * card, no animation). The API hands back already-computed wealth/drawdown
 * indices, so we just rebase the wealth pair to a growth-of-$1000 curve and plot
 * the drawdown fraction as a negative area.
 */

interface GrowthRow {
  label: string;
  fund: number;
  benchmark: number | null;
}
interface DrawdownRow {
  label: string;
  drawdown: number;
}

const START = 1000;

/** Rebase the fund + benchmark wealth indices to a shared $1000 start.
 *  `benchmark_wealth` is aligned to `months` but holds `null` where the benchmark
 *  lacks that month; those become `null` rows so recharts renders gaps (line
 *  breaks), never a 0/NaN dip. The base is the first NON-null benchmark value so
 *  a leading gap doesn't poison the rebase. */
function growthRows(series: FundSeries): GrowthRow[] {
  const { months, wealth, benchmark_wealth } = series;
  const fundBase = wealth[0] || 1;
  const benchBase = benchmark_wealth.find((b): b is number => b != null) ?? 1;
  const rows: GrowthRow[] = [{ label: "Start", fund: START, benchmark: START }];
  for (let i = 0; i < months.length; i += 1) {
    const b = benchmark_wealth[i];
    rows.push({
      label: fmtMonth(months[i]),
      fund: Math.round((wealth[i] / fundBase) * START * 100) / 100,
      benchmark: b != null ? Math.round((b / benchBase) * START * 100) / 100 : null,
    });
  }
  return rows;
}

function drawdownRows(series: FundSeries): DrawdownRow[] {
  return series.months.map((m, i) => ({ label: fmtMonth(m), drawdown: series.drawdown[i] ?? 0 }));
}

function GrowthTooltip({ active, payload, label }: TooltipProps<number, string>) {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div className="rounded-lg border border-linen bg-canvas px-3 py-2 text-[11px] shadow-lg">
      <div className="mb-1 font-semibold text-forest">{label}</div>
      {payload.map((entry) => (
        <div key={entry.name} className="flex items-center gap-2 font-mono tnum text-grey/80">
          <span className="inline-block h-1.5 w-3 rounded-sm" style={{ background: entry.color }} />
          <span className="text-grey/60">{entry.name}</span>
          <span className="ml-auto font-semibold">
            {entry.value != null ? `$${Math.round(entry.value).toLocaleString("en-US")}` : "—"}
          </span>
        </div>
      ))}
    </div>
  );
}

function DrawdownTooltip({ active, payload, label }: TooltipProps<number, string>) {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div className="rounded-lg border border-linen bg-canvas px-3 py-2 text-[11px] shadow-lg">
      <div className="mb-1 font-semibold text-forest">{label}</div>
      <div className="font-mono tnum text-clay">{fmtPct(payload[0].value ?? 0, 1)}</div>
    </div>
  );
}

export function GrowthChart({ series }: { series: FundSeries }) {
  const data = growthRows(series);
  return (
    <div className="h-[220px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: -8 }}>
          <CartesianGrid stroke="var(--gold)" strokeOpacity={0.12} vertical={false} />
          <XAxis
            dataKey="label"
            tick={{ fontSize: 9, fill: "var(--grey)" }}
            tickLine={false}
            axisLine={{ stroke: "var(--linen)" }}
            interval="preserveStartEnd"
            minTickGap={28}
          />
          <YAxis
            tick={{ fontSize: 9, fill: "var(--grey)" }}
            tickLine={false}
            axisLine={{ stroke: "var(--linen)" }}
            width={48}
            domain={["dataMin - 20", "dataMax + 20"]}
            tickFormatter={(v: number) => `$${Math.round(v).toLocaleString("en-US")}`}
          />
          <Tooltip content={<GrowthTooltip />} />
          <Legend
            verticalAlign="bottom"
            height={24}
            iconType="plainline"
            wrapperStyle={{ fontSize: 10.5, color: "var(--grey)" }}
          />
          <Line
            type="monotone"
            dataKey="benchmark"
            name="Benchmark"
            stroke="var(--beige)"
            strokeWidth={2}
            strokeDasharray="4 3"
            dot={false}
            isAnimationActive={false}
          />
          <Line
            type="monotone"
            dataKey="fund"
            name="Fund (net)"
            stroke="var(--aston)"
            strokeWidth={2.5}
            dot={false}
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function DrawdownChart({ series }: { series: FundSeries }) {
  const data = drawdownRows(series);
  return (
    <div className="h-[160px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        <AreaChart data={data} margin={{ top: 8, right: 12, bottom: 4, left: -8 }}>
          <defs>
            <linearGradient id="dd-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--clay)" stopOpacity={0.05} />
              <stop offset="100%" stopColor="var(--clay)" stopOpacity={0.35} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke="var(--gold)" strokeOpacity={0.12} vertical={false} />
          <XAxis
            dataKey="label"
            tick={{ fontSize: 9, fill: "var(--grey)" }}
            tickLine={false}
            axisLine={{ stroke: "var(--linen)" }}
            interval="preserveStartEnd"
            minTickGap={28}
          />
          <YAxis
            tick={{ fontSize: 9, fill: "var(--grey)" }}
            tickLine={false}
            axisLine={{ stroke: "var(--linen)" }}
            width={48}
            domain={["dataMin", 0]}
            tickFormatter={(v: number) => `${(v * 100).toFixed(0)}%`}
          />
          <Tooltip content={<DrawdownTooltip />} />
          <Area
            type="monotone"
            dataKey="drawdown"
            name="Drawdown"
            stroke="var(--clay)"
            strokeWidth={1.5}
            fill="url(#dd-fill)"
            isAnimationActive={false}
          />
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}
