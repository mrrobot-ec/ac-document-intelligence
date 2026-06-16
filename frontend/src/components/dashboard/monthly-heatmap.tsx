"use client";
import { buildHeatmap, heatColor, maxAbs, MONTH_LABELS } from "@/lib/dashboard-format";
import { fmtMonth, fmtSignedPct } from "@/lib/format";

/**
 * Monthly-returns heatmap: year rows × Jan-Dec columns on a diverging
 * clay(−)→paper(0)→aston(+) scale, normalised against the largest absolute
 * return on the grid. Each cell carries a `title` tooltip with the exact month
 * and signed return; empty months render as a hairline-bordered blank.
 */
export function MonthlyHeatmap({ months, returns }: { months: string[]; returns: number[] }) {
  const grid = buildHeatmap(months, returns);
  const scale = maxAbs(returns);

  if (grid.length === 0) {
    return <p className="text-[12px] text-grey/45">No monthly returns.</p>;
  }

  return (
    <div className="overflow-x-auto">
      <div className="inline-grid gap-1" style={{ gridTemplateColumns: "auto repeat(12, minmax(26px, 1fr))" }}>
        {/* Header row: blank corner + month labels. */}
        <div />
        {MONTH_LABELS.map((m) => (
          <div key={m} className="eyebrow text-center text-[9px]">
            {m}
          </div>
        ))}

        {grid.map((row) => (
          <Row key={row.year} year={row.year} cells={row.cells} scale={scale} />
        ))}
      </div>
    </div>
  );
}

function Row({
  year,
  cells,
  scale,
}: {
  year: number;
  cells: { month: number; value: number | null }[];
  scale: number;
}) {
  return (
    <>
      <div className="flex items-center pr-1 font-mono text-[10px] tnum text-grey/55">{year}</div>
      {cells.map((cell) => {
        const c = heatColor(cell.value, scale);
        const ym = `${year}-${String(cell.month).padStart(2, "0")}`;
        const title =
          cell.value === null ? `${fmtMonth(ym)} · no data` : `${fmtMonth(ym)} · ${fmtSignedPct(cell.value, 2)}`;
        return (
          <div
            key={cell.month}
            title={title}
            className="grid h-[26px] place-items-center rounded-[4px] border border-linen/60 font-mono text-[8.5px] tnum"
            style={{ background: c.background, color: c.color }}
          >
            {cell.value === null ? "" : (cell.value * 100).toFixed(0)}
          </div>
        );
      })}
    </>
  );
}
