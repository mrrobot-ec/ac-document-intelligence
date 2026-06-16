"use client";
import { cn } from "@/lib/cn";
import { fmtBytes } from "@/lib/format";
import { StatusChip } from "@/components/patterns/status-chip";
import type { DocumentOut } from "@/lib/api/hooks";

/** Map a raw doc_type to a label + brand-tinted badge classes (per the mockup). */
function typeBadge(docType: string | null): { label: string; cls: string } {
  const key = (docType ?? "").toLowerCase();
  if (key.includes("factsheet")) return { label: "Factsheet", cls: "bg-lime/40 text-aston" };
  if (key.includes("statement")) return { label: "Statement", cls: "bg-beige/30 text-golddk" };
  if (key.includes("estimate") || key.includes("email") || key.includes("eml"))
    return { label: "Estimate email", cls: "bg-gold/20 text-golddk" };
  if (key.includes("csv")) return { label: "CSV", cls: "bg-linen text-grey/70" };
  if (!docType) return { label: "—", cls: "bg-linen/60 text-grey/50" };
  return { label: docType, cls: "bg-linen text-grey/70" };
}

/** Short relative-ish date for the name subline. */
function fmtDate(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

const FILE_GLYPH: Record<string, string> = {
  csv: "📊",
  eml: "✉️",
};

function glyphFor(doc: DocumentOut): string {
  const ext = doc.name.split(".").pop()?.toLowerCase() ?? "";
  return FILE_GLYPH[ext] ?? "📄";
}

export function DocumentList({
  documents,
  selectedId,
  onSelect,
}: {
  documents: DocumentOut[];
  selectedId: string | null;
  onSelect: (doc: DocumentOut) => void;
}) {
  return (
    <div className="overflow-hidden rounded-[12px] border border-linen bg-canvas">
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Document</th>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Type</th>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Status</th>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-right font-semibold">Size</th>
          </tr>
        </thead>
        <tbody>
          {documents.map((doc) => {
            const badge = typeBadge(doc.doc_type);
            const selected = doc.id === selectedId;
            return (
              <tr
                key={doc.id}
                onClick={() => onSelect(doc)}
                aria-selected={selected}
                className={cn(
                  "cursor-pointer outline-none transition-colors",
                  selected ? "bg-paper" : "hover:bg-paper/60",
                )}
              >
                <td
                  className={cn(
                    "border-b border-linen px-4 py-2.5",
                    selected && "shadow-[inset_3px_0_0_var(--gold)]",
                  )}
                >
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelect(doc);
                    }}
                    className="flex items-start gap-2.5 text-left outline-none focus-visible:underline"
                  >
                    <span aria-hidden className="mt-px text-beige">
                      {glyphFor(doc)}
                    </span>
                    <span>
                      <span className="block font-serif text-[12.5px] font-medium text-forest">{doc.name}</span>
                      <span className="mt-0.5 block text-[10.5px] text-grey/55">
                        {doc.source} · {fmtDate(doc.created_at)}
                      </span>
                    </span>
                  </button>
                </td>
                <td className="border-b border-linen px-4 py-2.5">
                  <span
                    className={cn(
                      "inline-block rounded-md px-2 py-1 text-[10px] font-semibold",
                      badge.cls,
                    )}
                  >
                    {badge.label}
                  </span>
                </td>
                <td className="border-b border-linen px-4 py-2.5">
                  <StatusChip status={doc.status} />
                </td>
                <td className="border-b border-linen px-4 py-2.5 text-right font-mono text-[11.5px] tnum text-grey/70">
                  {fmtBytes(doc.size_bytes)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
