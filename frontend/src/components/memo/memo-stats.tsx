"use client";
import { cn } from "@/lib/cn";
import type { MemoStats } from "@/lib/api/hooks";

/* The "audit the memo in 60 seconds" headline: one small chip per claim status with
 * its count. Loud statuses (mismatch/unverified) get clay so a non-zero count reads as
 * a flag, not a footnote. Zero-count statuses are dimmed but kept so the row is stable. */

type Row = { key: keyof MemoStats; label: string; cls: (n: number) => string };

const dim = (base: string) => (n: number) =>
  n > 0 ? base : "bg-grey/[0.04] text-grey/35";

const ROWS: Row[] = [
  { key: "verified", label: "Verified", cls: dim("bg-aston/10 text-aston") },
  { key: "sourced", label: "Sourced", cls: dim("bg-gold/20 text-golddk") },
  { key: "opinion", label: "Opinion", cls: dim("bg-grey/10 text-grey/70") },
  // Loud — a non-zero count must look like a flag.
  { key: "mismatch", label: "Mismatch", cls: (n) => (n > 0 ? "bg-clay text-canvas" : "bg-grey/[0.04] text-grey/35") },
  { key: "unverified", label: "Unverified", cls: (n) => (n > 0 ? "bg-clay/15 text-clay" : "bg-grey/[0.04] text-grey/35") },
];

export function MemoStatsChips({
  stats,
  size = "md",
}: {
  stats: MemoStats;
  size?: "sm" | "md";
}) {
  const pad = size === "sm" ? "px-1.5 py-0.5 text-[10px]" : "px-2 py-0.5 text-[11px]";
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {ROWS.map((r) => {
        const n = (stats[r.key] as number) ?? 0;
        return (
          <span
            key={r.key}
            className={cn("inline-flex items-center gap-1 rounded-md font-semibold", pad, r.cls(n))}
          >
            <span className="tnum">{n}</span>
            <span className="font-medium opacity-80">{r.label}</span>
          </span>
        );
      })}
    </div>
  );
}
