"use client";
import { Fragment, type ReactNode } from "react";
import { RightDrawer } from "@/components/patterns/right-drawer";
import { cn } from "@/lib/cn";
import { fmtMonth, fmtPct, fmtSignedPct } from "@/lib/format";
import type { ReturnCell } from "@/lib/api/hooks";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

export interface ProvenanceTarget {
  fundName: string;
  shareClass: string;
  ym: string;
  cell: ReturnCell;
}

/** Candidate percent strings to highlight inside the source quote, most specific first. */
function highlightCandidates(value: number): string[] {
  const abs = Math.abs(value * 100).toFixed(2);
  const signed = `${value >= 0 ? "+" : "-"}${abs}`;
  return [
    `${signed}%`, // +1.83%
    `(${abs}%)`, // (1.83%)
    `${abs}%`, // 1.83%
    signed, // +1.83 / -1.83
    `(${abs})`, // (1.83)
    abs, // 1.83  (last resort, bare number)
  ];
}

/** Render the quote, wrapping the first occurrence of the figure in a <mark>. */
function HighlightedQuote({ quote, value }: { quote: string; value: number }) {
  for (const needle of highlightCandidates(value)) {
    const idx = quote.indexOf(needle);
    if (idx !== -1) {
      return (
        <>
          {quote.slice(0, idx)}
          <mark className="rounded bg-gold/30 px-0.5 font-semibold text-forest">{needle}</mark>
          {quote.slice(idx + needle.length)}
        </>
      );
    }
  }
  return <>{quote}</>;
}

function CheckRow({ ok, children }: { ok: boolean; children: ReactNode }) {
  return (
    <div className="flex items-start gap-2 border-t border-linen/70 px-3.5 py-2 text-[11.5px] first:border-t-0">
      <span className={cn("mt-px font-bold", ok ? "text-aston" : "text-clay")}>{ok ? "✓" : "✕"}</span>
      <div className={cn("leading-snug", ok ? "text-grey/85" : "text-clay")}>{children}</div>
    </div>
  );
}

export function ProvenanceDrawer({
  target,
  open,
  onOpenChange,
}: {
  target: ProvenanceTarget | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <RightDrawer open={open} onOpenChange={onOpenChange} title="Provenance" tone="light">
      {target ? <DrawerBody target={target} /> : null}
    </RightDrawer>
  );
}

function DrawerBody({ target }: { target: ProvenanceTarget }) {
  const { fundName, shareClass, ym, cell } = target;
  const { provenance: p } = cell;
  const verified = cell.status === "verified";
  const ytdString = fmtSignedPct(cell.value);
  const blobHref = `${API_BASE}/api/documents/${p.source_document_id}/blob`;

  return (
    <div className="text-grey">
      {/* Heading */}
      <div className="font-serif text-[16px] font-medium leading-tight text-forest">{fundName}</div>
      <div className="eyebrow mt-1">
        {shareClass} · {fmtMonth(ym)}
      </div>

      <div className="mt-4 flex items-baseline gap-2.5">
        <span className="font-mono text-[34px] font-bold leading-none tracking-tight text-golddk tnum">
          {ytdString}
        </span>
        {cell.is_estimate && (
          <span className="rounded-md bg-beige/40 px-2 py-1 text-[9.5px] font-bold uppercase tracking-[0.08em] text-golddk">
            Estimate
          </span>
        )}
      </div>
      <div className="mt-1.5 text-[11px] text-grey/55">{fmtMonth(ym)} · monthly net return</div>

      {/* Verified / Needs-review card */}
      <div className="mt-5 overflow-hidden rounded-[11px] border border-linen bg-canvas">
        {verified ? (
          <>
            <div className="flex items-center gap-2 border-b border-linen bg-lime/25 px-3.5 py-2.5">
              <span className="grid h-[18px] w-[18px] place-items-center rounded-full bg-aston text-[11px] text-canvas">
                ✓
              </span>
              <b className="text-[12px] tracking-[0.02em] text-aston">Verified</b>
              {p.confidence && (
                <span className="ml-auto text-[10.5px] font-semibold text-aston/80">
                  Confidence: {p.confidence}
                </span>
              )}
            </div>
            <CheckRow ok>
              Quote found{p.source_page != null ? <> on <b>page {p.source_page}</b></> : null} ✓
            </CheckRow>
            <CheckRow ok>
              Value matches quote{" "}
              <code className="rounded bg-linen/70 px-1 font-mono text-[10.5px] text-grey">
                {fmtPct(cell.value)} → {cell.value.toFixed(4)}
              </code>
            </CheckRow>
            <CheckRow ok>YTD reconciles ✓</CheckRow>
            {(cell.vote_agreement != null || p.logprob_confidence != null) && (
              <CheckRow ok>
                Self-consistency:{" "}
                {cell.vote_agreement != null ? <>{cell.vote_agreement}/3 votes agree</> : "—"}
                {p.logprob_confidence != null ? (
                  <> · model confidence {fmtPct(p.logprob_confidence)}</>
                ) : null}
              </CheckRow>
            )}
          </>
        ) : (
          <>
            <div className="flex items-center gap-2 border-b border-linen bg-clay/10 px-3.5 py-2.5">
              <span className="grid h-[18px] w-[18px] place-items-center rounded-full bg-clay text-[11px] text-canvas">
                !
              </span>
              <b className="text-[12px] tracking-[0.02em] text-clay">Needs review</b>
              {p.confidence && (
                <span className="ml-auto text-[10.5px] font-semibold text-clay/80">
                  Confidence: {p.confidence}
                </span>
              )}
            </div>
            {p.flag_reason && (
              <div className="border-b border-linen bg-clay/[0.04] px-3.5 py-2.5 text-[11.5px] font-medium leading-snug text-clay">
                {p.flag_reason}
              </div>
            )}
            <CheckRow ok={false}>
              {cell.status === "mismatch" ? "Value does not match the quoted figure" : "Check did not pass — review required"}
            </CheckRow>
            {p.source_page != null ? (
              <CheckRow ok>Quote located on page {p.source_page}</CheckRow>
            ) : (
              <CheckRow ok={false}>No source quote located</CheckRow>
            )}
            {cell.vote_agreement != null && (
              <CheckRow ok={cell.vote_agreement >= 2}>
                Self-consistency: {cell.vote_agreement}/3 extractions agree
                {p.logprob_confidence != null ? <> · logprob {p.logprob_confidence.toFixed(2)}</> : null}
              </CheckRow>
            )}
          </>
        )}
      </div>

      {/* Source quote */}
      <div className="mt-5">
        <div className="eyebrow mb-1.5">Source quote</div>
        {p.source_quote ? (
          <blockquote className="rounded-lg border border-linen border-l-[3px] border-l-gold bg-canvas px-3.5 py-3 font-mono text-[11.5px] leading-[1.7] text-grey/90">
            {p.source_quote.split("\n").map((line, i) => (
              <Fragment key={i}>
                {i > 0 && <br />}
                <HighlightedQuote quote={line} value={cell.value} />
              </Fragment>
            ))}
          </blockquote>
        ) : (
          <p className="rounded-lg border border-dashed border-linen bg-canvas px-3.5 py-3 text-[11.5px] text-grey/50">
            No quote captured.
          </p>
        )}
      </div>

      {/* Source document chip */}
      <div className="mt-4 flex items-center gap-2 text-[11.5px] text-grey/70">
        <span className="inline-flex items-center gap-1.5 rounded-md bg-linen/60 px-2.5 py-1.5">
          <span aria-hidden>📄</span>
          <span className="font-mono text-[10.5px]">{p.source_document_id.slice(0, 8)}</span>
          {p.source_page != null && <span className="text-grey/50">· p. {p.source_page}</span>}
        </span>
      </div>

      {/* View source link */}
      <a
        href={blobHref}
        target="_blank"
        rel="noreferrer"
        className="mt-4 block rounded-[10px] bg-aston px-3 py-2.5 text-center text-[13px] font-semibold text-canvas outline-none hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold"
      >
        View source document →
      </a>
    </div>
  );
}
