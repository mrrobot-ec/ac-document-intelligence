import type { ReturnsRow } from "@/lib/api/hooks";
import { fmtMonth } from "@/lib/format";

const MONTHS = Array.from({ length: 12 }, (_, i) => i + 1);

function pad(m: number): string {
  return String(m).padStart(2, "0");
}

/** Format a decimal fraction as a percent string for CSV (e.g. 0.0183 -> "1.83"). */
function pct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "";
  return (value * 100).toFixed(2);
}

/** Escape a CSV field — quote when it contains a comma, quote, or newline. */
function esc(field: string): string {
  if (/[",\n]/.test(field)) return `"${field.replace(/"/g, '""')}"`;
  return field;
}

/** Build a CSV string for the current pivot. Values are percent figures (e.g. 1.83 = +1.83%). */
export function buildReturnsCsv(rows: ReturnsRow[], year: number): string {
  const monthLabels = MONTHS.map((m) => fmtMonth(`${year}-${pad(m)}`));
  const header = ["Fund", "Share class", "Currency", ...monthLabels, "YTD (%)"];

  const lines = [header.map(esc).join(",")];
  for (const row of rows) {
    const cols: string[] = [row.name, row.share_class, row.currency];
    for (const m of MONTHS) {
      const cell = row.cells[`${year}-${pad(m)}`];
      cols.push(pct(cell?.value));
    }
    cols.push(pct(row.ytd));
    lines.push(cols.map(esc).join(","));
  }
  return lines.join("\n");
}

/** Trigger a browser download of the pivot as `ac-returns-{year}.csv`. */
export function downloadReturnsCsv(rows: ReturnsRow[], year: number): void {
  const csv = buildReturnsCsv(rows, year);
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `ac-returns-${year}.csv`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}
