"use client";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipProps,
} from "recharts";

/* ── shared bits ─────────────────────────────────────────────────── */

// Per-model series colours: gpt-5.4 = aston, -mini = gold, -nano = beige,
// anything else cycles through the palette.
const MODEL_PALETTE = ["var(--aston)", "var(--gold)", "var(--beige)", "var(--golddk)", "var(--lime)"] as const;

export function modelColor(model: string, allModels: string[]): string {
  const i = allModels.indexOf(model);
  return MODEL_PALETTE[(i < 0 ? 0 : i) % MODEL_PALETTE.length];
}

function usd(x: number, dp = 2): string {
  return `$${x.toFixed(dp)}`;
}

function ChartShell({ children }: { children: React.ReactElement }) {
  return (
    <div className="h-[150px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        {children}
      </ResponsiveContainer>
    </div>
  );
}

function MoneyTooltip({ active, payload, label }: TooltipProps<number, string>) {
  if (!active || !payload || payload.length === 0) return null;
  const rows = payload.filter((p) => p.value != null && p.value !== 0);
  return (
    <div className="rounded-lg border border-linen bg-canvas px-3 py-2 text-[11px] shadow-lg">
      <div className="mb-1 font-semibold text-forest">{label}</div>
      {rows.map((entry) => (
        <div key={entry.name} className="flex items-center gap-2 font-mono tnum text-grey/80">
          <span className="inline-block h-1.5 w-3 rounded-sm" style={{ background: entry.color }} />
          <span className="text-grey/60">{entry.name}</span>
          <span className="ml-auto font-semibold">{entry.value != null ? usd(entry.value, 3) : "—"}</span>
        </div>
      ))}
    </div>
  );
}

/* ── 1. cost per day, stacked by model ───────────────────────────── */

export interface DayRow {
  day: string;
  label: string;
  [model: string]: number | string;
}

export function CostPerDayChart({ data, models }: { data: DayRow[]; models: string[] }) {
  return (
    <ChartShell>
      <BarChart data={data} margin={{ top: 6, right: 8, bottom: 2, left: -12 }}>
        <CartesianGrid stroke="var(--linen)" strokeOpacity={0.7} vertical={false} />
        <XAxis
          dataKey="label"
          tick={{ fontSize: 9, fill: "var(--grey)", fontFamily: "var(--font-mono)" }}
          tickLine={false}
          axisLine={{ stroke: "var(--linen)" }}
          interval="preserveStartEnd"
          minTickGap={24}
        />
        <YAxis
          tick={{ fontSize: 9, fill: "var(--grey)", fontFamily: "var(--font-mono)" }}
          tickLine={false}
          axisLine={{ stroke: "var(--linen)" }}
          width={46}
          tickFormatter={(v: number) => usd(v, 2)}
        />
        <Tooltip content={<MoneyTooltip />} cursor={{ fill: "var(--linen)", fillOpacity: 0.4 }} />
        {models.length > 1 && (
          <Legend verticalAlign="bottom" height={20} iconType="square" wrapperStyle={{ fontSize: 10, color: "var(--grey)" }} />
        )}
        {models.map((m) => (
          <Bar key={m} dataKey={m} name={m} stackId="cost" fill={modelColor(m, models)} radius={[2, 2, 0, 0]} isAnimationActive={false} maxBarSize={26} />
        ))}
      </BarChart>
    </ChartShell>
  );
}

/* ── 2. cost per document (top N) ────────────────────────────────── */

export interface DocRow {
  name: string;
  short: string;
  cost: number;
}

function DocTooltip({ active, payload }: TooltipProps<number, string>) {
  if (!active || !payload || payload.length === 0) return null;
  const p = payload[0];
  const row = p.payload as DocRow;
  return (
    <div className="max-w-[220px] rounded-lg border border-linen bg-canvas px-3 py-2 text-[11px] shadow-lg">
      <div className="mb-1 truncate font-semibold text-forest">{row.name}</div>
      <div className="font-mono tnum text-golddk">{p.value != null ? usd(p.value, 4) : "—"}</div>
    </div>
  );
}

export function CostPerDocChart({ data }: { data: DocRow[] }) {
  return (
    <ChartShell>
      <BarChart data={data} margin={{ top: 6, right: 8, bottom: 2, left: -12 }}>
        <CartesianGrid stroke="var(--linen)" strokeOpacity={0.7} vertical={false} />
        <XAxis
          dataKey="short"
          tick={{ fontSize: 9, fill: "var(--grey)", fontFamily: "var(--font-mono)" }}
          tickLine={false}
          axisLine={{ stroke: "var(--linen)" }}
          interval={0}
          angle={0}
        />
        <YAxis
          tick={{ fontSize: 9, fill: "var(--grey)", fontFamily: "var(--font-mono)" }}
          tickLine={false}
          axisLine={{ stroke: "var(--linen)" }}
          width={46}
          tickFormatter={(v: number) => usd(v, 2)}
        />
        <Tooltip content={<DocTooltip />} cursor={{ fill: "var(--linen)", fillOpacity: 0.4 }} />
        <Bar dataKey="cost" name="Cost / doc" fill="var(--gold)" radius={[2, 2, 0, 0]} isAnimationActive={false} maxBarSize={32} />
      </BarChart>
    </ChartShell>
  );
}

/* ── 3. p95 latency by stage (horizontal) ────────────────────────── */

export interface StageRow {
  stage: string;
  label: string;
  ms: number;
  hot: boolean;
}

function fmtMsTick(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)}ms` : `${(ms / 1000).toFixed(1)}s`;
}

function StageTooltip({ active, payload }: TooltipProps<number, string>) {
  if (!active || !payload || payload.length === 0) return null;
  const p = payload[0];
  const row = p.payload as StageRow;
  return (
    <div className="rounded-lg border border-linen bg-canvas px-3 py-2 text-[11px] shadow-lg">
      <div className="mb-0.5 font-semibold text-forest">{row.label}</div>
      <div className="font-mono tnum text-grey/80">p95 {fmtMsTick(row.ms)}</div>
    </div>
  );
}

export function StageLatencyChart({ data }: { data: StageRow[] }) {
  return (
    <div className="h-[150px] w-full">
      <ResponsiveContainer width="100%" height="100%">
        <BarChart layout="vertical" data={data} margin={{ top: 4, right: 16, bottom: 2, left: 8 }}>
          <CartesianGrid stroke="var(--linen)" strokeOpacity={0.7} horizontal={false} />
          <XAxis
            type="number"
            tick={{ fontSize: 9, fill: "var(--grey)", fontFamily: "var(--font-mono)" }}
            tickLine={false}
            axisLine={{ stroke: "var(--linen)" }}
            tickFormatter={fmtMsTick}
          />
          <YAxis
            type="category"
            dataKey="label"
            tick={{ fontSize: 10, fill: "var(--forest)" }}
            tickLine={false}
            axisLine={{ stroke: "var(--linen)" }}
            width={62}
          />
          <Tooltip content={<StageTooltip />} cursor={{ fill: "var(--linen)", fillOpacity: 0.4 }} />
          <Bar dataKey="ms" radius={[0, 4, 4, 0]} isAnimationActive={false} maxBarSize={18}>
            {data.map((row) => (
              <Cell key={row.stage} fill={row.hot ? "var(--gold)" : "var(--aston)"} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
