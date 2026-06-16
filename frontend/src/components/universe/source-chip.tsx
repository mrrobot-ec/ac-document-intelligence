import { cn } from "@/lib/cn";

/** Brand-tinted badge for the dataset source (drive | upload). */
export function SourceChip({ source }: { source: string }) {
  const key = source.toLowerCase();
  const cls =
    key === "drive"
      ? "bg-gold/20 text-golddk"
      : key === "upload"
        ? "bg-beige/30 text-grey/70"
        : "bg-linen text-grey/60";
  return (
    <span className={cn("inline-block rounded-md px-2 py-1 text-[10px] font-semibold capitalize", cls)}>
      {source || "—"}
    </span>
  );
}
