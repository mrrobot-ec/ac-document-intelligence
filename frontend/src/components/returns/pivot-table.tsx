"use client";
import { cn } from "@/lib/cn";
import { fmtAccounting, fmtMonth, fmtSignedPct, toneClass, ytdTone } from "@/lib/format";
import type { ReturnCell, ReturnsRow } from "@/lib/api/hooks";

const MONTHS = Array.from({ length: 12 }, (_, i) => i + 1);

function pad(m: number): string {
  return String(m).padStart(2, "0");
}

export interface SelectedCell {
  row: ReturnsRow;
  ym: string;
  cell: ReturnCell;
}

export function PivotTable({
  rows,
  year,
  selected,
  onSelect,
}: {
  rows: ReturnsRow[];
  year: number;
  selected: SelectedCell | null;
  onSelect: (sel: SelectedCell) => void;
}) {
  return (
    <div className="overflow-auto rounded-[12px] border border-linen bg-canvas">
      <table className="w-full border-collapse tnum text-[11.5px]">
        <thead>
          <tr>
            <th className="sticky left-0 top-0 z-20 whitespace-nowrap border-b-2 border-aston bg-canvas px-3 py-2 text-left text-[9px] font-bold uppercase tracking-[0.1em] text-grey/60">
              Fund
            </th>
            {MONTHS.map((m) => (
              <th
                key={m}
                className="sticky top-0 z-10 whitespace-nowrap border-b-2 border-aston bg-canvas px-2.5 py-2 text-right text-[9px] font-bold uppercase tracking-[0.1em] text-grey/60"
              >
                {fmtMonth(`${year}-${pad(m)}`).split(" ")[0]}
              </th>
            ))}
            <th className="sticky top-0 z-10 whitespace-nowrap border-b-2 border-aston bg-canvas px-2.5 py-2 text-right text-[9px] font-bold uppercase tracking-[0.1em] text-golddk">
              YTD
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.share_class_id} className="group">
              <th
                scope="row"
                className="sticky left-0 z-10 whitespace-nowrap border-b border-linen bg-canvas px-3 py-1.5 text-left align-top font-normal group-hover:bg-linen/40"
              >
                <div className="font-serif text-[12.5px] font-medium leading-tight text-forest">
                  {row.name}
                </div>
                <div className="mt-0.5 text-[10px] text-grey/55">
                  {row.share_class} · {row.currency}
                </div>
              </th>
              {MONTHS.map((m) => {
                const ym = `${year}-${pad(m)}`;
                const cell = row.cells[ym];
                if (!cell) {
                  return (
                    <td
                      key={m}
                      className="whitespace-nowrap border-b border-linen px-2.5 py-1.5 text-right font-mono text-grey/30"
                    >
                      ·
                    </td>
                  );
                }
                const flagged = cell.status !== "verified";
                const isSel = selected?.row.share_class_id === row.share_class_id && selected?.ym === ym;
                return (
                  <td key={m} className="border-b border-linen p-0 text-right">
                    <button
                      type="button"
                      onClick={() => onSelect({ row, ym, cell })}
                      aria-label={`${row.name} ${fmtMonth(ym)} ${fmtAccounting(cell.value)}${cell.is_estimate ? " estimate" : ""}${flagged ? " flagged" : ""}`}
                      className={cn(
                        "relative w-full cursor-pointer px-2.5 py-1.5 text-right font-mono outline-none",
                        "hover:bg-linen/60 focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-gold",
                        toneClass(ytdTone(cell.value)),
                        flagged && !isSel && "bg-clay/[0.08] shadow-[inset_0_-2px_0_color-mix(in_srgb,var(--clay)_55%,transparent)]",
                        isSel && "bg-forest text-canvas shadow-[0_0_0_2px_var(--gold)]",
                      )}
                    >
                      {fmtAccounting(cell.value)}
                      {cell.is_estimate && <sup className="ml-0.5 text-[8px] text-gold">*</sup>}
                    </button>
                  </td>
                );
              })}
              <td className="whitespace-nowrap border-b border-linen px-2.5 py-1.5 text-right font-mono font-bold text-golddk">
                {fmtSignedPct(row.ytd)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
