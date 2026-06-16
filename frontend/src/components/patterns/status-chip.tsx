import { cn } from "@/lib/cn";

const TONE: Record<string, { dot: string; label: string; pulse?: boolean }> = {
  ready: { dot: "bg-aston", label: "Ready" },
  verified: { dot: "bg-aston", label: "Verified" },
  processing: { dot: "bg-gold", label: "Processing", pulse: true },
  extracting: { dot: "bg-gold", label: "Extracting", pulse: true },
  verifying: { dot: "bg-gold", label: "Verifying", pulse: true },
  needs_review: { dot: "bg-clay", label: "Needs review" },
  flagged: { dot: "bg-clay", label: "Flagged" },
  mismatch: { dot: "bg-clay", label: "Mismatch" },
  removed: { dot: "bg-grey", label: "Removed" },
  superseded: { dot: "bg-grey", label: "Superseded" },
  received: { dot: "bg-grey", label: "Received" },
  validated: { dot: "bg-aston", label: "Validated" },
  blocked: { dot: "bg-clay", label: "Blocked" },
  archived: { dot: "bg-grey", label: "Archived" },
};

export function StatusChip({ status }: { status: string }) {
  const t = TONE[status] ?? { dot: "bg-grey", label: status };
  return (
    <span className="inline-flex items-center gap-1.5 text-[12px] text-grey/80">
      <span className={cn("h-1.5 w-1.5 rounded-full", t.dot, t.pulse && "motion-safe:animate-pulse")} />
      {t.label}
    </span>
  );
}

export function SeverityDot({ kind }: { kind: "mismatch" | "miss" | "vote" | "low_confidence" | "merge" }) {
  const c = kind === "merge" ? "bg-beige" : kind === "vote" || kind === "low_confidence" ? "bg-gold" : "bg-clay";
  return <span className={cn("inline-block h-2 w-2 rounded-full", c)} />;
}
