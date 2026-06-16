"use client";
import { RightDrawer } from "@/components/patterns/right-drawer";
import { StatusChip } from "@/components/patterns/status-chip";
import { cn } from "@/lib/cn";
import { fmtBytes } from "@/lib/format";
import { useReprocess, type DocumentOut } from "@/lib/api/hooks";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

function typeLabel(docType: string | null): string {
  const key = (docType ?? "").toLowerCase();
  if (key.includes("factsheet")) return "Factsheet";
  if (key.includes("statement")) return "Statement";
  if (key.includes("estimate") || key.includes("email") || key.includes("eml")) return "Estimate email";
  if (key.includes("csv")) return "CSV";
  return docType ?? "—";
}

function fmtDateTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

function MetaRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 border-t border-linen/70 py-2 text-[11.5px] first:border-t-0">
      <span className="eyebrow">{label}</span>
      <span className="text-right text-grey/85">{children}</span>
    </div>
  );
}

export function DocumentPreview({
  doc,
  open,
  onOpenChange,
}: {
  doc: DocumentOut | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <RightDrawer open={open} onOpenChange={onOpenChange} title="Document" tone="light">
      {doc ? <PreviewBody doc={doc} /> : null}
    </RightDrawer>
  );
}

function PreviewBody({ doc }: { doc: DocumentOut }) {
  const reprocess = useReprocess();
  const blobHref = `${API_BASE}/api/documents/${doc.id}/blob`;

  return (
    <div className="text-grey">
      {/* Heading */}
      <div className="font-serif text-[16px] font-medium leading-snug text-forest">{doc.name}</div>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <span className="inline-block rounded-md bg-lime/40 px-2 py-1 text-[10px] font-semibold text-aston">
          {typeLabel(doc.doc_type)}
        </span>
        <StatusChip status={doc.status} />
      </div>

      {/* Error box */}
      {doc.error && (
        <div className="mt-4 rounded-[10px] border border-clay/30 bg-clay/[0.06] px-3.5 py-2.5 text-[11.5px] leading-snug text-clay">
          {doc.error}
        </div>
      )}

      {/* Metadata grid */}
      <div className="mt-5 rounded-[11px] border border-linen bg-canvas px-3.5 py-1.5">
        <MetaRow label="Source">{doc.source}</MetaRow>
        <MetaRow label="Type">{typeLabel(doc.doc_type)}</MetaRow>
        <MetaRow label="Size">{fmtBytes(doc.size_bytes)}</MetaRow>
        <MetaRow label="MD5">
          <span className="font-mono text-[10.5px]">{doc.md5 ? doc.md5.slice(0, 10) : "—"}</span>
        </MetaRow>
        <MetaRow label="Ingested">{fmtDateTime(doc.created_at)}</MetaRow>
        <MetaRow label="ID">
          <span className="font-mono text-[10.5px]">{doc.id.slice(0, 8)}</span>
        </MetaRow>
      </div>

      {/* Extracted explainer */}
      <div className="mt-5">
        <div className="eyebrow mb-1.5">Extracted from this document</div>
        <p className="rounded-[10px] border border-linen bg-canvas px-3.5 py-3 text-[11.5px] leading-relaxed text-grey/70">
          {doc.status === "ready"
            ? "Identity, monthly returns, fund terms and risk stats were extracted and verified. The full field-level breakdown lands in a later pass — open the source to inspect."
            : "Extraction results will appear here once the document finishes processing."}
        </p>
      </div>

      {/* Actions */}
      <div className="mt-5 space-y-2">
        <button
          type="button"
          onClick={() => reprocess.mutate(doc.id)}
          disabled={reprocess.isPending}
          className={cn(
            "w-full rounded-[10px] bg-aston px-3 py-2.5 text-center text-[12.5px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50",
          )}
        >
          {reprocess.isPending ? "Reprocessing…" : "Reprocess"}
        </button>
        <a
          href={blobHref}
          target="_blank"
          rel="noreferrer"
          className="block w-full rounded-[10px] border border-linen bg-canvas px-3 py-2.5 text-center text-[12.5px] font-semibold text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
        >
          View source document →
        </a>
      </div>
    </div>
  );
}
