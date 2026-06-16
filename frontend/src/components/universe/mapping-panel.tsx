"use client";
import { Fragment, useState } from "react";
import { cn } from "@/lib/cn";
import { fmtMonth } from "@/lib/format";
import {
  collidingMonths,
  groupMappingRows,
  rowCollides,
} from "@/lib/universe-format";
import {
  CANONICAL_FIELDS,
  fieldLabel,
  useConfirmMapping,
  type ColumnMapping,
  type DatasetDetail,
  type HeaderMapping,
  type ValidationIssue,
} from "@/lib/api/hooks";

/* ── Shared bits ───────────────────────────────────────────────── */

/* groupMappingRows sets a month-run's from/to to the em-dash sentinel when every
 * row in the run has a null month; passing that (or any non-"YYYY-MM" string)
 * through fmtMonth yields "Invalid Date NaN". Guard so unparseable bounds render
 * as-is instead of garbage (R6-F5). */
function fmtMonthSafe(ym: string): string {
  return /^\d{4}-\d{2}$/.test(ym) ? fmtMonth(ym) : ym;
}

function Card({ children }: { children: React.ReactNode }) {
  return <div className="rounded-[13px] border border-linen bg-canvas px-4 py-3.5">{children}</div>;
}

function CardTitle({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <h3 className="mb-3 flex items-center text-[13px] font-bold text-forest">
      {children}
      {right && <span className="ml-auto text-[10.5px] font-medium text-grey/55">{right}</span>}
    </h3>
  );
}

/* House table style (matches dataset-table / funds-table): hairline aston rule,
 * no header fill. Shared by both the read-only and editable mapping tables. */
const TH = "eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold";

const CONFIDENCE_CLS: Record<ColumnMapping["confidence"], string> = {
  high: "bg-aston/10 text-aston",
  medium: "bg-gold/20 text-golddk",
  low: "bg-clay/10 text-clay",
};

function ConfidenceChip({ confidence }: { confidence: ColumnMapping["confidence"] }) {
  return (
    <span className={cn("inline-block rounded-md px-2 py-0.5 text-[10px] font-semibold capitalize", CONFIDENCE_CLS[confidence])}>
      {confidence}
    </span>
  );
}

/** Count of distinct return-month columns in a mapping (for the summary line). */
function monthCount(m: HeaderMapping): number {
  return m.mappings.filter((c) => c.canonical === "return_month").length;
}

const UNIT_OPTIONS = [
  { value: "auto", label: "Auto-detect" },
  { value: "decimal", label: "Decimal (0.012)" },
  { value: "percent", label: "Percent (1.2)" },
  { value: "bps", label: "Basis points (120)" },
] as const;
type UnitChoice = (typeof UNIT_OPTIONS)[number]["value"];

/* ── Read-only table (auto-applied) ────────────────────────────── */
/* Contiguous return-month runs collapse into one summary row so the table isn't
 * a wall of identical "Return month / High" rows (F4a). Sample values aren't in
 * the dataset payload, so there's no samples column here — see the note in
 * MappingPanel. */

function ReadOnlyRows({ mapping }: { mapping: HeaderMapping }) {
  const grouped = groupMappingRows(mapping.mappings);
  return (
    <div className="overflow-hidden rounded-[10px] border border-linen">
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th className={TH}>Source header</th>
            <th className={TH}>Canonical</th>
            <th className={TH}>Month</th>
            <th className={TH}>Confidence</th>
          </tr>
        </thead>
        <tbody>
          {grouped.map((g) =>
            g.kind === "month-run" ? (
              <tr key={`run-${g.firstIndex}`} className="bg-paper/40">
                <td className="border-b border-linen px-3 py-1.5 text-[12px] font-medium text-forest">
                  {g.count} month columns
                </td>
                <td className="border-b border-linen px-3 py-1.5 text-[12px] text-grey/65">{fieldLabel("return_month")}</td>
                <td className="border-b border-linen px-3 py-1.5 font-mono text-[11.5px] text-grey/65">
                  {fmtMonthSafe(g.from)} → {fmtMonthSafe(g.to)}
                </td>
                <td className="border-b border-linen px-3 py-1.5">
                  <ConfidenceChip confidence="high" />
                </td>
              </tr>
            ) : (
              <tr key={`${g.row.source_header}-${g.index}`}>
                <td className="border-b border-linen px-3 py-1.5 font-mono text-[11.5px] text-grey/80">{g.row.source_header}</td>
                <td className="border-b border-linen px-3 py-1.5 text-[12px] text-forest">{fieldLabel(g.row.canonical)}</td>
                <td className="border-b border-linen px-3 py-1.5 font-mono text-[11.5px] text-grey/65">
                  {g.row.canonical === "return_month" ? g.row.month ?? "—" : "—"}
                </td>
                <td className="border-b border-linen px-3 py-1.5">
                  <ConfidenceChip confidence={g.row.confidence} />
                </td>
              </tr>
            ),
          )}
        </tbody>
      </table>
    </div>
  );
}

/* ── Editable form (needs_review | blocked) ────────────────────── */
/* Keyed by the fetched mapping identity so local edits reset cleanly when a
 * fresh detail arrives from refetch. Rows whose mapped month is flagged by a
 * duplicate-month blocker are clay-tinted with an inline note so the user can
 * see *which* column to remap (F3). Individual month rows stay editable (a single
 * month must be remappable), but sit under a subtle group header (F4a). */

function EditableMapping({
  datasetId,
  mapping,
  colliding,
}: {
  datasetId: string;
  mapping: HeaderMapping;
  colliding: Set<string>;
}) {
  const [rows, setRows] = useState<ColumnMapping[]>(() => mapping.mappings.map((c) => ({ ...c })));
  const [unit, setUnit] = useState<UnitChoice>("auto");
  const confirm = useConfirmMapping(datasetId);

  function updateRow(i: number, patch: Partial<ColumnMapping>) {
    setRows((prev) => prev.map((r, idx) => (idx === i ? { ...r, ...patch } : r)));
  }

  function submit() {
    const unit_overrides: Record<string, string> = unit === "auto" ? {} : { __returns__: unit };
    confirm.mutate({ mapping: { mappings: rows }, unit_overrides });
  }

  // The index where the contiguous return-month block starts, for the group header.
  const firstMonthIdx = rows.findIndex((r) => r.canonical === "return_month");

  return (
    <div>
      {/* Unit override */}
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <label htmlFor="unit-override" className="text-[12px] font-medium text-grey/70">
          Returns unit
        </label>
        <select
          id="unit-override"
          value={unit}
          onChange={(e) => setUnit(e.target.value as UnitChoice)}
          className="rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] text-grey/80 outline-none focus-visible:ring-2 focus-visible:ring-gold"
        >
          {UNIT_OPTIONS.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <span className="text-[11px] text-grey/45">How raw return values should be interpreted.</span>
      </div>

      {/* Editable rows */}
      <div className="overflow-hidden rounded-[10px] border border-linen">
        <table className="w-full border-collapse">
          <thead>
            <tr>
              <th className={TH}>Source header</th>
              <th className={TH}>Canonical</th>
              <th className={TH}>Month</th>
              <th className={TH}>Confidence</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c, i) => {
              const collides = rowCollides(c, colliding);
              return (
                <Fragment key={`${c.source_header}-${i}`}>
                  {i === firstMonthIdx && firstMonthIdx >= 0 && (
                    <tr aria-hidden>
                      <td colSpan={4} className="border-b border-linen bg-paper/50 px-3 py-1 text-[10.5px] font-semibold uppercase tracking-[0.12em] text-grey/50">
                        Return months
                      </td>
                    </tr>
                  )}
                  <tr className={cn(collides && "bg-clay/[0.07]")}>
                    <td className="border-b border-linen px-3 py-1.5 font-mono text-[11.5px] text-grey/80">
                      {c.source_header}
                      {collides && (
                        <span className="ml-1.5 font-sans text-[10.5px] font-medium text-clay">
                          collides with {c.month}
                        </span>
                      )}
                    </td>
                    <td className="border-b border-linen px-3 py-1.5">
                      <select
                        value={c.canonical}
                        onChange={(e) => {
                          const canonical = e.target.value as ColumnMapping["canonical"];
                          // Clear the month when the column is no longer a return month.
                          updateRow(i, canonical === "return_month" ? { canonical } : { canonical, month: null });
                        }}
                        aria-label={`Canonical field for ${c.source_header}`}
                        className={cn(
                          "w-full rounded-[8px] border bg-canvas px-2 py-1 text-[12px] text-forest outline-none focus-visible:ring-2 focus-visible:ring-gold",
                          collides ? "border-clay/50" : "border-linen",
                        )}
                      >
                        {CANONICAL_FIELDS.map((f) => (
                          <option key={f} value={f}>
                            {fieldLabel(f)}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className="border-b border-linen px-3 py-1.5">
                      {c.canonical === "return_month" ? (
                        <input
                          type="text"
                          value={c.month ?? ""}
                          onChange={(e) => updateRow(i, { month: e.target.value || null })}
                          placeholder="YYYY-MM"
                          aria-label={`Month for ${c.source_header}`}
                          className={cn(
                            "w-24 rounded-[8px] border bg-canvas px-2 py-1 font-mono text-[11.5px] text-grey/80 outline-none placeholder:text-grey/35 focus-visible:ring-2 focus-visible:ring-gold",
                            collides ? "border-clay/50" : "border-linen",
                          )}
                        />
                      ) : (
                        <span className="font-mono text-[11.5px] text-grey/35">—</span>
                      )}
                    </td>
                    <td className="border-b border-linen px-3 py-1.5">
                      <ConfidenceChip confidence={c.confidence} />
                    </td>
                  </tr>
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* Footer: confirm */}
      <div className="mt-3 flex items-center gap-3">
        <button
          type="button"
          onClick={submit}
          disabled={confirm.isPending}
          className="inline-flex items-center gap-1.5 rounded-[10px] bg-aston px-3.5 py-2 text-[12px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
        >
          {confirm.isPending ? "Confirming…" : "Confirm mapping"}
        </button>
        {confirm.isError && (
          <span className="text-[11.5px] text-clay">
            {confirm.error instanceof Error ? confirm.error.message : "Couldn’t confirm mapping."}
          </span>
        )}
      </div>
    </div>
  );
}

/* ── Collision banner (F3) ─────────────────────────────────────── */
/* Compact, pinned above the editable table so the blocker is visible without
 * scrolling past 30+ rows to find it in the validation report. */

function CollisionBanner({ months }: { months: string[] }) {
  const list = months.map((m) => fmtMonth(m)).join(", ");
  return (
    <div className="mb-3 flex items-start gap-2 rounded-[9px] border border-clay/30 bg-clay/[0.06] px-3 py-2 text-[12px] text-clay">
      <span aria-hidden className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-clay" />
      <span>
        <span className="font-semibold">Duplicate month{months.length > 1 ? "s" : ""}: {list}.</span>{" "}
        Two columns map to the same month — remap one of the highlighted rows (or set it to “Ignore column”) and confirm to re-validate.
      </span>
    </div>
  );
}

/* ── Panel ─────────────────────────────────────────────────────── */

export function MappingPanel({ detail }: { detail: DatasetDetail }) {
  const [showAuto, setShowAuto] = useState(false);
  const { mapping, mapping_auto_applied, status } = detail;

  // Still mid-pipeline: no mapping inferred yet.
  if (!mapping) {
    return (
      <Card>
        <CardTitle>Column mapping</CardTitle>
        <p className="text-[12px] text-grey/50">
          Mapping is being inferred from the CSV headers. This panel will populate once processing completes.
        </p>
      </Card>
    );
  }

  // Needs review or blocked: editable — this wins over the auto-applied summary so a
  // blocked dataset always has an in-UI remediation path (e.g. set a colliding month
  // column to "ignore" and re-validate). Remount on a fresh mapping identity so local
  // edits reset cleanly after a confirm-driven refetch.
  if (status === "needs_review" || status === "blocked") {
    const issues: ValidationIssue[] = detail.validation?.issues ?? [];
    const colliding = collidingMonths(issues);
    const formKey = `${detail.id}:${mapping.mappings.map((c) => `${c.source_header}>${c.canonical}@${c.month ?? ""}`).join("|")}`;
    return (
      <Card>
        <CardTitle right="Review &amp; confirm">Column mapping</CardTitle>
        <p className="mb-3 text-[12px] text-grey/55">
          {mapping_auto_applied === true && status === "blocked"
            ? "Mapping was auto-applied, but validation found blockers — adjust the offending column (e.g. map a colliding month to “ignore”) and confirm to re-run."
            : "Adjust any column whose target or confidence looks off, then confirm to (re)run validation."}
        </p>
        {colliding.size > 0 && <CollisionBanner months={[...colliding].sort()} />}
        <EditableMapping key={formKey} datasetId={detail.id} mapping={mapping} colliding={colliding} />
      </Card>
    );
  }

  // Auto-applied (and not blocked): confident enough to skip review — summary + read-only detail.
  if (mapping_auto_applied === true) {
    const n = mapping.mappings.length;
    const m = monthCount(mapping);
    return (
      <Card>
        <CardTitle right={<span className="text-aston">Auto-applied</span>}>Column mapping</CardTitle>
        <p className="text-[12.5px] text-grey/75">
          Mapping auto-applied · {n} {n === 1 ? "column" : "columns"} ({m} {m === 1 ? "month" : "months"})
        </p>
        <button
          type="button"
          onClick={() => setShowAuto((s) => !s)}
          aria-expanded={showAuto}
          className="mt-2 text-[11.5px] font-medium text-aston outline-none hover:underline focus-visible:ring-2 focus-visible:ring-gold"
        >
          {showAuto ? "Hide mapping ▴" : "Show mapping ▾"}
        </button>
        {showAuto && (
          <div className="mt-3">
            <ReadOnlyRows mapping={mapping} />
          </div>
        )}
      </Card>
    );
  }

  // Any other status with a present mapping (e.g. validated): show it read-only.
  return (
    <Card>
      <CardTitle>Column mapping</CardTitle>
      <ReadOnlyRows mapping={mapping} />
    </Card>
  );
}
