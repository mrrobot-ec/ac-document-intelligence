/**
 * Presentation helpers for universe fund rows. `fee_terms` and `liquidity_terms`
 * arrive as loose `Record<string, unknown>` jsonb, so every field is read
 * defensively (typeof guards) before formatting.
 */

const DASH = "—";

/** Read a finite number from a loose jsonb bag, else null. */
function num(bag: Record<string, unknown>, key: string): number | null {
  const v = bag[key];
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/** Read a non-empty string from a loose jsonb bag, else null. */
function str(bag: Record<string, unknown>, key: string): string | null {
  const v = bag[key];
  return typeof v === "string" && v.trim() !== "" ? v.trim() : null;
}

/**
 * Compact fee string from `fee_terms`: "1.5 / 20" (mgmt / perf), each side a
 * "—" when missing. Returns "—" when neither side is present.
 */
export function fmtFees(feeTerms: Record<string, unknown>): string {
  const mgmt = num(feeTerms, "management_fee_pct");
  const perf = num(feeTerms, "incentive_fee_pct");
  if (mgmt === null && perf === null) return DASH;
  // `String(20.0)` is already "20" and `String(1.5)` is "1.5", so no trailing
  // ".0" cleanup is needed.
  const left = mgmt === null ? DASH : String(mgmt);
  const right = perf === null ? DASH : String(perf);
  return `${left} / ${right}`;
}

/** Title-case a redemption frequency token (e.g. "quarterly" → "Quarterly"). */
function freqLabel(raw: string): string {
  const t = raw.trim();
  return t ? t.charAt(0).toUpperCase() + t.slice(1) : t;
}

/**
 * Compact liquidity string from `liquidity_terms`:
 *   "Quarterly +90d · 25% gate · 12m lock"
 * Each clause is included only when its source field is present (and >0 for
 * gate / lockup). Returns "—" when nothing is known.
 */
export function fmtLiquidity(liquidityTerms: Record<string, unknown>): string {
  const freq = str(liquidityTerms, "redemption_frequency");
  const notice = num(liquidityTerms, "notice_days");
  const gate = num(liquidityTerms, "gate_pct");
  const lockup = num(liquidityTerms, "lockup_months");

  const parts: string[] = [];

  // Lead clause: frequency, with notice appended inline ("Quarterly +90d").
  if (freq !== null) {
    parts.push(notice !== null ? `${freqLabel(freq)} +${notice}d` : freqLabel(freq));
  } else if (notice !== null) {
    parts.push(`+${notice}d notice`);
  }

  if (gate !== null && gate > 0) parts.push(`${gate}% gate`);
  if (lockup !== null && lockup > 0) parts.push(`${lockup}m lock`);

  return parts.length > 0 ? parts.join(" · ") : DASH;
}

/**
 * Display name for a dataset: strip a single trailing file extension
 * ("design-audit-universe.csv" → "design-audit-universe"). Only a short,
 * known-ish data-file extension is stripped so dotted display names
 * ("Demo universe v1.2") are left intact. Empty input falls back to a dash.
 */
export function datasetDisplayName(name: string): string {
  const trimmed = (name ?? "").trim();
  if (trimmed === "") return DASH;
  return trimmed.replace(/\.(csv|tsv|xlsx?|txt|json)$/i, "");
}

/** Short date for the universe surfaces (e.g. "Jun 11, 2026"). "—" on a bad date. */
export function fmtCreated(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return DASH;
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

/* ── Mapping ↔ validation cross-reference (F3) ─────────────────── */

/** Minimal shapes — kept local so this stays a pure, dependency-free helper. */
type IssueLike = { rule: string; severity: string; detail: string };
type MappingRowLike = { canonical: string; month?: string | null };

const YM = /\b(\d{4}-\d{2})\b/;

/**
 * Months called out by `duplicate_month` blockers, parsed from the issue detail
 * (e.g. "Pinnacle CTA Fund: duplicated month 2024-06" → "2024-06"). The backend
 * leaves `column` null on these, so the YYYY-MM in the text is the only link back
 * to the offending mapping rows. Returns a Set for O(1) row lookup.
 */
export function collidingMonths(issues: readonly IssueLike[]): Set<string> {
  const out = new Set<string>();
  for (const i of issues) {
    if (i.severity !== "blocker" || i.rule !== "duplicate_month") continue;
    const m = YM.exec(i.detail);
    if (m) out.add(m[1]);
  }
  return out;
}

/** True when a mapping row is a return-month column whose month is a colliding one. */
export function rowCollides(row: MappingRowLike, colliding: Set<string>): boolean {
  return row.canonical === "return_month" && row.month != null && colliding.has(row.month);
}

/* ── Read-only month-run grouping (F4a) ────────────────────────── */

/**
 * One row in the grouped read-only view: either a single non-month mapping, or a
 * collapsed run of ≥2 contiguous return-month columns rendered as one summary row.
 */
export type GroupedRow<T extends MappingRowLike> =
  | { kind: "single"; row: T; index: number }
  | { kind: "month-run"; rows: T[]; firstIndex: number; from: string; to: string; count: number };

/**
 * Collapse maximal runs of ≥2 contiguous `return_month` rows into one summary
 * row; everything else (including a lone month column) passes through as a single.
 * Order is preserved and `index`/`firstIndex` are positions in the original list
 * so callers can still address the underlying rows. A run's `from`/`to` are the
 * min/max of its rows' months (the source order is already chronological, but we
 * don't rely on it).
 */
export function groupMappingRows<T extends MappingRowLike>(rows: readonly T[]): GroupedRow<T>[] {
  const out: GroupedRow<T>[] = [];
  let i = 0;
  while (i < rows.length) {
    if (rows[i].canonical === "return_month") {
      let j = i;
      while (j < rows.length && rows[j].canonical === "return_month") j += 1;
      const run = rows.slice(i, j);
      if (run.length >= 2) {
        const months = run.map((r) => r.month).filter((m): m is string => m != null).sort();
        out.push({
          kind: "month-run",
          rows: run,
          firstIndex: i,
          from: months[0] ?? DASH,
          to: months[months.length - 1] ?? DASH,
          count: run.length,
        });
        i = j;
        continue;
      }
    }
    out.push({ kind: "single", row: rows[i], index: i });
    i += 1;
  }
  return out;
}
