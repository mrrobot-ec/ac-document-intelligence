"use client";
import { cn } from "@/lib/cn";
import { statusLabel, statusTone, type ClaimTone } from "@/lib/memo-format";

/* Memo-claim tones live HERE (not in the shared status-chip) per the file contract:
 * verified=aston, sourced=gold, opinion=grey, mismatch/unverified=clay-and-LOUD. */

const MARKER_TONE: Record<ClaimTone, string> = {
  good: "bg-aston/12 text-aston ring-aston/30 hover:bg-aston/20",
  sourced: "bg-gold/20 text-golddk ring-gold/40 hover:bg-gold/30",
  neutral: "bg-grey/10 text-grey/70 ring-grey/25 hover:bg-grey/20",
  // Loud: filled clay so an unverified/mismatch claim cannot be skimmed past.
  loud: "bg-clay text-canvas ring-clay/60 hover:bg-clay/90",
};

const PILL_TONE: Record<ClaimTone, string> = {
  good: "bg-aston/10 text-aston",
  sourced: "bg-gold/20 text-golddk",
  neutral: "bg-grey/10 text-grey/70",
  loud: "bg-clay/12 text-clay",
};

/**
 * The inline superscript marker rendered next to a claim's text. Clicking it opens the
 * audit drawer for that claim. Coloured by status so a reviewer sees, at a glance,
 * which numbers in the prose are unverified.
 */
export function ClaimMarker({
  marker,
  status,
  onClick,
  active = false,
}: {
  marker: number;
  status: string;
  onClick?: () => void;
  active?: boolean;
}) {
  const tone = statusTone(status);
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={`Claim ${marker} — ${statusLabel(status)}. Open evidence.`}
      className={cn(
        "ml-0.5 inline-flex h-[15px] min-w-[15px] -translate-y-[5px] items-center justify-center rounded-[5px] px-1 align-baseline text-[9.5px] font-bold leading-none ring-1 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
        MARKER_TONE[tone],
        active && "ring-2 ring-gold",
      )}
    >
      {marker}
    </button>
  );
}

/** A status pill for the all-claims table and drawer header. */
export function ClaimStatusPill({ status }: { status: string }) {
  const tone = statusTone(status);
  const loud = tone === "loud";
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10.5px] font-semibold",
        PILL_TONE[tone],
      )}
    >
      {loud && <span aria-hidden className="h-1.5 w-1.5 rounded-full bg-clay" />}
      {statusLabel(status)}
    </span>
  );
}
