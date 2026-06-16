const DASH = "—";

export function fmtPct(x: number | null | undefined, dp = 2): string {
  if (x === null || x === undefined || Number.isNaN(x)) return DASH;
  return `${(x * 100).toFixed(dp)}%`;
}

export function fmtAccounting(x: number | null | undefined, dp = 2): string {
  if (x === null || x === undefined || Number.isNaN(x)) return DASH;
  const pct = Math.abs(x * 100).toFixed(dp);
  return x < 0 ? `(${pct}%)` : `${pct}%`;
}

export function fmtSignedPct(x: number | null | undefined, dp = 2): string {
  if (x === null || x === undefined || Number.isNaN(x)) return DASH;
  const s = (x * 100).toFixed(dp);
  return x >= 0 ? `+${s}%` : `${s}%`;
}

export function fmtUsdCompact(x: number | null | undefined): string {
  if (x === null || x === undefined || Number.isNaN(x)) return DASH;
  return `$${new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 })
    .format(x)
    .replace(/\.0/, "")}`;
}

export function fmtBytes(x: number | null | undefined): string {
  if (x === null || x === undefined || Number.isNaN(x)) return DASH;
  if (x < 1024) return `${x} B`;
  const kb = x / 1024;
  if (kb < 1024) return `${Math.round(kb)} KB`;
  const mb = kb / 1024;
  return `${Math.round(mb)} MB`;
}

export function fmtMonth(ym: string): string {
  const [y, m] = ym.split("-").map(Number);
  const month = new Date(Date.UTC(y, (m ?? 1) - 1, 1)).toLocaleString("en-US", {
    month: "short",
    timeZone: "UTC",
  });
  return `${month} ${y}`;
}

export type Tone = "pos" | "neg" | "none";

export function ytdTone(x: number | null | undefined): Tone {
  if (x === null || x === undefined || Number.isNaN(x)) return "none";
  return x < 0 ? "neg" : "pos";
}

export function toneClass(t: Tone): string {
  return t === "neg" ? "text-clay" : t === "pos" ? "text-aston" : "text-grey";
}
