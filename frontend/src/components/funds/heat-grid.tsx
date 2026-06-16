"use client";
import { cn } from "@/lib/cn";
import { fmtMonth, fmtSignedPct } from "@/lib/format";
import type { MonthCell } from "@/lib/api/hooks";

const MONTHS = Array.from({ length: 12 }, (_, i) => i + 1);

function pad(m: number): string {
  return String(m).padStart(2, "0");
}

/**
 * Background tint for a monthly return cell: green (aston) for gains, clay for
 * losses, intensity scaled by magnitude. Flagged cells are handled separately.
 */
function cellBg(value: number): string {
  const mag = Math.min(Math.abs(value) / 0.06, 1); // saturate ~±6%
  const alpha = (0.06 + mag * 0.26).toFixed(3);
  const color = value >= 0 ? "var(--aston)" : "var(--clay)";
  return `color-mix(in srgb, ${color} calc(${alpha} * 100%), transparent)`;
}

interface YearRow {
  year: number;
  byMonth: Map<number, MonthCell>;
  ytd: number | null;
}

/** YTD for a year = compounded product of that year's monthly returns. */
function ytdFor(cells: MonthCell[]): number | null {
  if (cells.length === 0) return null;
  let g = 1;
  for (const c of cells) g *= 1 + c.value;
  return g - 1;
}

export function HeatGrid({
  cells,
  onSelect,
}: {
  cells: MonthCell[];
  onSelect: (cell: MonthCell) => void;
}) {
  const byYear = new Map<number, MonthCell[]>();
  for (const c of cells) {
    const arr = byYear.get(c.year) ?? [];
    arr.push(c);
    byYear.set(c.year, arr);
  }
  const rows: YearRow[] = [...byYear.entries()]
    .sort((a, b) => b[0] - a[0]) // newest year first
    .map(([year, yc]) => ({
      year,
      byMonth: new Map(yc.map((c) => [c.month, c])),
      ytd: ytdFor(yc),
    }));

  return (
    <div className="overflow-auto">
      <table className="w-full border-collapse text-[9px]">
        <thead>
          <tr>
            <th className="px-1.5 py-1 text-left" />
            {MONTHS.map((m) => (
              <th key={m} className="px-1 py-1 text-center font-mono font-semibold text-grey/45">
                {fmtMonth(`2024-${pad(m)}`).split(" ")[0]}
              </th>
            ))}
            <th className="px-1 py-1 text-center font-mono font-semibold text-golddk">YTD</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.year}>
              <td className="px-1.5 py-1 text-left font-sans text-[11px] font-semibold text-forest">{row.year}</td>
              {MONTHS.map((m) => {
                const cell = row.byMonth.get(m);
                if (!cell) {
                  return <td key={m} className="px-1 py-1 text-center font-mono text-grey/20">·</td>;
                }
                const flagged = cell.status !== "verified";
                const ym = `${cell.year}-${pad(cell.month)}`;
                return (
                  <td key={m} className="p-[1px]">
                    <button
                      type="button"
                      onClick={() => onSelect(cell)}
                      aria-label={`${fmtMonth(ym)} ${fmtSignedPct(cell.value)}${cell.is_estimate ? " estimate" : ""}${flagged ? " flagged" : ""}`}
                      style={flagged ? undefined : { background: cellBg(cell.value) }}
                      className={cn(
                        "block w-full rounded-[3px] px-1 py-1 text-center font-mono text-[9px] outline-none transition-shadow",
                        "hover:shadow-[0_0_0_1.5px_var(--gold)] focus-visible:shadow-[0_0_0_1.5px_var(--gold)]",
                        flagged
                          ? "bg-clay/15 text-clay shadow-[inset_0_-2px_0_color-mix(in_srgb,var(--clay)_55%,transparent)]"
                          : "text-grey/90",
                      )}
                    >
                      {(cell.value * 100).toFixed(1)}
                      {cell.is_estimate && <sup className="ml-px text-gold">*</sup>}
                    </button>
                  </td>
                );
              })}
              <td className="px-1 py-1 text-center font-mono text-[9px] font-bold text-golddk">
                {row.ytd != null ? (row.ytd * 100).toFixed(1) : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
