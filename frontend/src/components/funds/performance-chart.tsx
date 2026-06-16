"use client";
import {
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
import { fmtMonth } from "@/lib/format";
import type { ReturnPoint } from "@/lib/api/hooks";
import { sp500Tr } from "@/data/sp500-tr";

function pad(m: number): string {
  return String(m).padStart(2, "0");
}

export interface GrowthRow {
  ym: string;
  label: string;
  fund: number;
  benchmark: number | null;
}

const START = 1000;

/**
 * Rebase to a growth-of-$1000 curve. Both series start at $1000 on a synthetic
 * baseline point (the month before the first return), then compound by (1 + r)
 * across the fund's month range in chronological order. The benchmark uses the
 * committed S&P 500 TR snapshot over the same months.
 */
export function buildGrowthSeries(points: ReturnPoint[]): GrowthRow[] {
  const ordered = [...points].sort((a, b) => a.year - b.year || a.month - b.month);
  if (ordered.length === 0) return [];

  const rows: GrowthRow[] = [{ ym: "start", label: "Start", fund: START, benchmark: START }];

  let fund = START;
  let bench = START;
  for (const p of ordered) {
    const ym = `${p.year}-${pad(p.month)}`;
    fund = fund * (1 + p.value);
    const benchRet = sp500Tr[ym];
    if (benchRet !== undefined) bench = bench * (1 + benchRet);
    rows.push({
      ym,
      label: fmtMonth(ym),
      fund: Math.round(fund * 100) / 100,
      benchmark: benchRet !== undefined ? Math.round(bench * 100) / 100 : null,
    });
  }
  return rows;
}

function ChartTooltip({ active, payload, label }: TooltipProps<number, string>) {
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

export function PerformanceChart({ data }: { data: GrowthRow[] }) {
  return (
    <div className="h-[200px] w-full">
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
          <Tooltip content={<ChartTooltip />} />
          <Legend
            verticalAlign="bottom"
            height={24}
            iconType="plainline"
            wrapperStyle={{ fontSize: 10.5, color: "var(--grey)" }}
          />
          <Line
            type="monotone"
            dataKey="benchmark"
            name="S&P 500 TR"
            stroke="var(--beige)"
            strokeWidth={2}
            strokeDasharray="4 3"
            dot={false}
            connectNulls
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
