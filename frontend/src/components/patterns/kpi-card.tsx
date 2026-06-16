import { cn } from "@/lib/cn";
import { toneClass, type Tone } from "@/lib/format";

export function KpiCard({
  label, value, tone = "none", sub, provenance,
}: {
  label: string;
  value: React.ReactNode;
  tone?: Tone;
  sub?: React.ReactNode;
  provenance?: React.ReactNode;
}) {
  return (
    <div className="rounded-[12px] border border-linen bg-canvas px-4 py-3">
      <div className="eyebrow mb-1.5 flex items-center justify-between">
        <span>{label}</span>
        {provenance}
      </div>
      <div className={cn("font-mono text-[22px] tnum leading-none", toneClass(tone))}>{value}</div>
      {sub && <div className="mt-1 text-[11.5px] text-grey/60">{sub}</div>}
    </div>
  );
}
