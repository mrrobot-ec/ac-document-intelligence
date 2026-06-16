/**
 * Pure presentation helpers for the Memo Builder dashboard screens. Kept
 * dependency-free so the branching bits (sort comparator, heatmap colour scale,
 * benchmark-badge string, per-metric formatting) are unit-testable in isolation.
 */

const DASH = "—";

/* ── Metric formatting ─────────────────────────────────────────────
 * The API's `columns` are the backend's RAW metric keys (snake_case, e.g.
 * "annualized_return", "annualized_vol", "sharpe" — see the COLUMNS list in
 * `app/features/metrics/service.py`). Those keys also key each row's `values`
 * map. The table mixes percent-shaped metrics (fractions where 0.1234 → "12.3%")
 * with ratio-shaped metrics (printed to 2dp). The two maps below say how to
 * label and how to print each raw key — both keyed on the RAW key so the table
 * never leaks a snake_case column into the UI nor mis-formats a percent as a
 * ratio.
 */

/** Raw backend metric key → short display label shown in the column header. */
const METRIC_LABELS: Record<string, string> = {
  cumulative_return: "Cum",
  annualized_return: "CAGR",
  annualized_vol: "Vol",
  sharpe: "Sharpe",
  sortino: "Sortino",
  max_drawdown: "MaxDD",
  calmar: "Calmar",
  pct_positive_months: "%Pos",
  lag1_autocorr: "ρ₁",
  smoothing_adj_sharpe: "Sm.Sharpe",
  correlation: "Corr",
  beta: "Beta",
  alpha_ann: "Alpha",
  tracking_error: "TE",
  information_ratio: "IR",
};

/** Short display label for a raw metric key (falls back to the key itself). */
export function metricLabel(metric: string): string {
  return METRIC_LABELS[metric] ?? metric;
}

/**
 * Raw metric keys whose value is a fraction and prints as a signed 2dp percent.
 * Everything else (sharpe, sortino, calmar, lag1_autocorr, smoothing_adj_sharpe,
 * correlation, beta, information_ratio) is a bare ratio printed to 2dp.
 */
const PCT_METRICS = new Set([
  "cumulative_return",
  "annualized_return",
  "annualized_vol",
  "max_drawdown",
  "pct_positive_months",
  "alpha_ann",
  "tracking_error",
]);

/** True when a metric column is percent-shaped (vs. a bare ratio). */
export function isPercentMetric(metric: string): boolean {
  return PCT_METRICS.has(metric);
}

/**
 * Directional percent metrics — the ones where the sign carries meaning, so they
 * print with an explicit leading "+"/"−" by allocator convention (a return can be
 * positive or negative; you want to see which). Everything else percent-shaped is
 * a non-negative *magnitude* (annualized_vol, pct_positive_months, tracking_error)
 * where a leading "+" is noise, or max_drawdown, which is already ≤ 0 and prints
 * its own "−" — so those render unsigned.
 */
const SIGNED_METRICS = new Set([
  "cumulative_return",
  "annualized_return",
  "alpha_ann",
]);

/** True when a metric's sign is meaningful and should be shown explicitly. */
export function isSignedMetric(metric: string): boolean {
  return SIGNED_METRICS.has(metric);
}

/**
 * The single Option-B metric formatter — used by BOTH the universe dashboard
 * metrics table and the mandate shortlist so the same metric never shows a
 * different precision across the two screens. `null` (suppressed/missing)
 * renders as an em dash. Percent metrics print to 2dp (the allocator standard);
 * *directional* ones (returns/CAGR/alpha — see SIGNED_METRICS) carry an explicit
 * "+"/"−", while magnitude ones (vol, %positive, tracking error) print unsigned
 * and drawdown shows only its own intrinsic "−". Ratios print to 2dp (e.g.
 * "1.42", "-0.30"). `metric` is the RAW backend key (e.g. "annualized_return").
 */
export function fmtMetric(metric: string, value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return DASH;
  if (isPercentMetric(metric)) {
    const s = (value * 100).toFixed(2);
    return isSignedMetric(metric) && value >= 0 ? `+${s}%` : `${s}%`;
  }
  return value.toFixed(2);
}

/* ── Memo Data Appendix parsing ────────────────────────────────────
 * Each appendix block is one fund, emitted by the backend as newline-formatted
 * plain text:
 *
 *   Halcyon Global Fund (Global Macro)
 *     annualized_return: 0.0994187 [119m] — CAGR: (∏(1+r))^(12/n)−1
 *     sharpe: 1.39943 [119m] — monthly excess over 3M T-bill, ×√12, ddof=1
 *     n_months: 119 [119m] — months of return history
 *     ...
 *
 * Without `whitespace-pre-line` those newlines collapse into one paragraph and
 * the raw snake_case keys leak (`alpha_ann`, `lag1_autocorr`). We parse the
 * block into a structured per-fund record so the UI can render a real metric
 * table with humanised labels (metricLabel) and properly-formatted values
 * (fmtMetric), instead of a run-on wall of text.
 */

export interface AppendixMetric {
  /** Raw backend metric key, e.g. "annualized_return". */
  key: string;
  /** Parsed numeric value (NaN if unparseable — rendered as a dash). */
  value: number;
  /** Months of history for this metric (from the `[Nm]` token), null if absent. */
  months: number | null;
  /** The formula/explanation note after the em dash, if present. */
  note: string | null;
}

export interface AppendixFund {
  name: string;
  /** Strategy from the "Name (Strategy)" header, null when absent. */
  strategy: string | null;
  metrics: AppendixMetric[];
}

// "  annualized_return: 0.0994187 [119m] — CAGR: ..." — the note (after — / -) is optional.
const APPENDIX_METRIC_RE =
  /^\s+([a-z0-9_]+):\s*(\S+)(?:\s*\[(\d+)m\])?\s*(?:[—-]\s*(.*))?$/;
// "Halcyon Global Fund (Global Macro)" — strategy in trailing parens is optional.
const APPENDIX_HEADER_RE = /^(.*?)(?:\s*\(([^)]*)\))?\s*$/;

/**
 * Parse one appendix block (a fund's newline-formatted metric dump) into a
 * structured record. Returns null when the block has no recognisable header
 * (so the caller can fall back to plain text). `n_months` is dropped from the
 * metric list — it's surfaced via each metric's window instead.
 */
export function parseAppendixFund(text: string): AppendixFund | null {
  const lines = text.split("\n");
  let headerLine = "";
  let headerIdx = -1;
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim() !== "") {
      headerLine = lines[i];
      headerIdx = i;
      break;
    }
  }
  // A header is the first non-empty, non-indented line (metric lines are indented).
  if (headerIdx === -1 || /^\s/.test(headerLine)) return null;
  const hm = APPENDIX_HEADER_RE.exec(headerLine.trim());
  const name = (hm?.[1] ?? headerLine).trim();
  if (name === "") return null;
  const strategy = hm?.[2]?.trim() || null;

  const metrics: AppendixMetric[] = [];
  for (let i = headerIdx + 1; i < lines.length; i += 1) {
    const m = APPENDIX_METRIC_RE.exec(lines[i]);
    if (!m) continue;
    const key = m[1];
    if (key === "n_months") continue; // shown via the per-metric window instead
    metrics.push({
      key,
      value: Number(m[2]),
      months: m[3] != null ? Number(m[3]) : null,
      note: m[4]?.trim() || null,
    });
  }
  return { name, strategy, metrics };
}

/**
 * Parse a whole appendix (one block of text per fund) into structured funds.
 * Returns null if ANY block fails to parse, so the caller can fall back to a
 * safe plain-text render rather than dropping data.
 */
export function parseAppendix(blockTexts: readonly string[]): AppendixFund[] | null {
  const funds: AppendixFund[] = [];
  for (const text of blockTexts) {
    const fund = parseAppendixFund(text);
    if (!fund || fund.metrics.length === 0) return null;
    funds.push(fund);
  }
  return funds.length > 0 ? funds : null;
}

/* ── Sort comparator ───────────────────────────────────────────────
 * The table sorts client-side on any metric column or the name column. Nulls
 * always sink to the bottom regardless of direction so a column of mostly-real
 * values isn't dominated by suppressed cells.
 */

export type SortDir = "asc" | "desc";

/** A minimal row shape for the comparator — just what sorting needs. */
export interface SortableRow {
  name: string;
  values: { [metric: string]: { value: number } | null };
}

/**
 * Comparator factory for one (column, direction) pair. `column === "name"`
 * sorts alphabetically (locale-aware, case-insensitive); any other column reads
 * `values[column]?.value`. Missing/null numeric cells always sort last.
 */
export function compareRows(
  column: string,
  dir: SortDir,
): (a: SortableRow, b: SortableRow) => number {
  const sign = dir === "asc" ? 1 : -1;
  return (a, b) => {
    if (column === "name") {
      return sign * a.name.localeCompare(b.name, "en", { sensitivity: "base" });
    }
    const av = a.values[column]?.value ?? null;
    const bv = b.values[column]?.value ?? null;
    // Nulls sink regardless of direction.
    if (av === null && bv === null) return 0;
    if (av === null) return 1;
    if (bv === null) return -1;
    return sign * (av - bv);
  };
}

/** Sort a copy of `rows` by `(column, dir)` — never mutates the input. */
export function sortRows<T extends SortableRow>(rows: readonly T[], column: string, dir: SortDir): T[] {
  return [...rows].sort(compareRows(column, dir));
}

/* ── Benchmark badge ───────────────────────────────────────────────
 * "S&P 500 TR · yahoo · 2016-08→2026-06" style. The window is a 2-tuple of
 * YYYY-MM strings (either side may be null when the series is empty).
 */

/**
 * One-line benchmark descriptor: "<series> · <source> · <from>→<to>". Window
 * ends that are missing render as a dash; a fully-empty window drops the range
 * clause entirely.
 */
export function benchmarkBadge(b: {
  series: string;
  source: string;
  window: (string | null)[];
}): string {
  const from = b.window?.[0] ?? null;
  const to = b.window?.[1] ?? null;
  const range = from || to ? `${from ?? DASH}→${to ?? DASH}` : null;
  return [b.series, b.source, range].filter(Boolean).join(" · ");
}

/**
 * Risk-free note for the header. The API hands back a free-form `rf_source`
 * string; when it signals a missing rate (zeroed / no FRED key) we surface the
 * "add a key" nudge, otherwise we echo the source.
 */
export function rfNote(rfSource: string): string {
  const s = (rfSource ?? "").trim();
  if (s === "" || /^rf=?0$|zero|none|missing/i.test(s)) {
    return "rf=0 — add FRED key";
  }
  return `rf: ${s}`;
}

/* ── Heatmap colour scale ──────────────────────────────────────────
 * Monthly returns map onto a clay(−) → paper(0) → aston(+) diverging scale.
 * Intensity is scaled against the largest absolute return on the grid so a
 * quiet book still shows contrast; a flat/zero return is paper.
 */

export interface HeatColor {
  /** CSS background colour (a color-mix expression against the brand tokens). */
  background: string;
  /** Readable foreground for the cell text given the background intensity. */
  color: string;
}

const PAPER: HeatColor = { background: "var(--paper)", color: "var(--grey)" };

/**
 * Colour one heatmap cell. `value` is a monthly return fraction; `scale` is the
 * max absolute return across the grid (the normaliser). Positive returns tint
 * toward aston, negative toward clay, with opacity ~ |value| / scale. A null
 * value (no data that month) or a non-positive scale falls back to paper.
 */
export function heatColor(value: number | null | undefined, scale: number): HeatColor {
  if (value === null || value === undefined || Number.isNaN(value) || scale <= 0) {
    return PAPER;
  }
  const intensity = Math.min(1, Math.abs(value) / scale);
  if (intensity < 0.02) return PAPER;
  // Map [0.02, 1] intensity to a [12%, 88%] mix so even small months read.
  const pct = Math.round((0.12 + intensity * 0.76) * 100);
  const token = value >= 0 ? "var(--aston)" : "var(--clay)";
  return {
    background: `color-mix(in srgb, ${token} ${pct}%, var(--paper))`,
    // Flip to canvas text once the tint is dark enough to need it.
    color: pct >= 55 ? "var(--canvas)" : "var(--grey)",
  };
}

/** Largest absolute return across a list (the heatmap normaliser). 0 when empty. */
export function maxAbs(values: readonly (number | null | undefined)[]): number {
  let m = 0;
  for (const v of values) {
    if (v !== null && v !== undefined && Number.isFinite(v)) {
      const a = Math.abs(v);
      if (a > m) m = a;
    }
  }
  return m;
}

/* ── Monthly heatmap grid ──────────────────────────────────────────
 * Pivot a flat (months[], returns[]) pair into year-rows × Jan-Dec columns.
 */

export interface HeatCell {
  month: number; // 1..12
  value: number | null;
}
export interface HeatRow {
  year: number;
  cells: HeatCell[]; // always 12, Jan..Dec; value null where no data
}

/**
 * Pivot parallel `months` ("YYYY-MM") and `returns` arrays into a dense grid of
 * year rows, each with 12 month cells (null where a month has no return).
 * Years are ascending; malformed month keys are skipped.
 */
export function buildHeatmap(months: readonly string[], returns: readonly number[]): HeatRow[] {
  const byYear = new Map<number, (number | null)[]>();
  for (let i = 0; i < months.length; i += 1) {
    const m = /^(\d{4})-(\d{2})$/.exec(months[i]);
    if (!m) continue;
    const year = Number(m[1]);
    const mon = Number(m[2]);
    if (mon < 1 || mon > 12) continue;
    if (!byYear.has(year)) byYear.set(year, Array(12).fill(null));
    const row = byYear.get(year)!;
    const r = returns[i];
    row[mon - 1] = typeof r === "number" && Number.isFinite(r) ? r : null;
  }
  return [...byYear.keys()]
    .sort((a, b) => a - b)
    .map((year) => ({
      year,
      cells: byYear.get(year)!.map((value, idx) => ({ month: idx + 1, value })),
    }));
}

export const MONTH_LABELS = [
  "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
] as const;
