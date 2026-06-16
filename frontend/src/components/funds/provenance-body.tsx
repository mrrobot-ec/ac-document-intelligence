"use client";
import { Fragment, type ReactNode } from "react";
import { cn } from "@/lib/cn";
import { fmtPct } from "@/lib/format";
import type { Provenance } from "@/lib/api/hooks";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

/** What the drawer should display: any extracted figure or term, plus its provenance. */
export interface ProvenanceContext {
  /** Headline title (fund name, or the term label). */
  title: string;
  /** Sub-eyebrow under the title (e.g. "Class A · Mar 2025" or "Key term"). */
  eyebrow?: string;
  /** The big value rendered prominently (already-formatted string). */
  value: string;
  /** Tone of the big value. */
  valueTone?: "pos" | "neg" | "gold";
  /** Marks an estimate pill. */
  isEstimate?: boolean;
  /** Numeric value, used to highlight the figure inside the source quote. */
  numericValue?: number | null;
  /** Plain-text needle (for non-numeric terms) to highlight inside the quote. */
  highlightText?: string | null;
  /** Self-consistency votes, when present. */
  voteAgreement?: number | null;
  /**
   * Status that drives the Verified / Needs-review header. For a heat-grid cell
   * this is the CELL's own status (`cell.status`) — the same field the grid flags
   * on — so the drawer header can't diverge from the cell tint (e.g. a cell
   * flagged for a cross-field reason while its row-level `provenance.status` still
   * reads "verified"). Falls back to `provenance.status` when omitted (R7-F4).
   */
  statusOverride?: string;
  /** The provenance trail itself. */
  provenance: Provenance;
}

/**
 * Candidate strings to highlight a numeric figure inside a source quote, most
 * specific first. The stored value is a FRACTION (e.g. 0.0211); the prose renders
 * it as a percent ("+2.11%", "(2.11%)", "2.11%"), so we generate those variants
 * and let the caller match the first that occurs. Shared with the Review screen so
 * its evidence highlight matches the same way the provenance drawers do (R7-F2).
 */
export function numericCandidates(value: number): string[] {
  const abs = Math.abs(value * 100).toFixed(2);
  const signed = `${value >= 0 ? "+" : "-"}${abs}`;
  return [`${signed}%`, `(${abs}%)`, `${abs}%`, signed, `(${abs})`, abs];
}

/** Render the quote, wrapping the first matching needle in a <mark>. */
function HighlightedQuote({
  quote,
  numericValue,
  highlightText,
}: {
  quote: string;
  numericValue?: number | null;
  highlightText?: string | null;
}) {
  const needles: string[] = [];
  if (highlightText && highlightText.trim()) needles.push(highlightText.trim());
  if (numericValue != null && !Number.isNaN(numericValue)) needles.push(...numericCandidates(numericValue));

  for (const needle of needles) {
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

const VALUE_TONE: Record<NonNullable<ProvenanceContext["valueTone"]>, string> = {
  pos: "text-aston",
  neg: "text-clay",
  gold: "text-golddk",
};

/** The provenance panel body — reused by both heat-grid cells and term chips. */
export function ProvenanceBody({ ctx }: { ctx: ProvenanceContext }) {
  const { provenance: p } = ctx;
  // Key the header on the cell's status when supplied (matches the heat grid and
  // the Returns drawer); fall back to the row-level provenance status otherwise.
  const verified = (ctx.statusOverride ?? p.status) === "verified";
  const blobHref = `${API_BASE}/api/documents/${p.source_document_id}/blob`;

  return (
    <div className="text-grey">
      {/* Heading */}
      <div className="font-serif text-[16px] font-medium leading-tight text-forest">{ctx.title}</div>
      {ctx.eyebrow && <div className="eyebrow mt-1">{ctx.eyebrow}</div>}

      <div className="mt-4 flex items-baseline gap-2.5">
        <span
          className={cn(
            "font-mono text-[30px] font-bold leading-none tracking-tight tnum",
            ctx.valueTone ? VALUE_TONE[ctx.valueTone] : "text-forest",
          )}
        >
          {ctx.value}
        </span>
        {ctx.isEstimate && (
          <span className="rounded-md bg-beige/40 px-2 py-1 text-[9.5px] font-bold uppercase tracking-[0.08em] text-golddk">
            Estimate
          </span>
        )}
      </div>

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
                <span className="ml-auto text-[10.5px] font-semibold text-aston/80">Confidence: {p.confidence}</span>
              )}
            </div>
            <CheckRow ok>
              Quote found{p.source_page != null ? <> on <b>page {p.source_page}</b></> : null} ✓
            </CheckRow>
            {(ctx.voteAgreement != null || p.logprob_confidence != null) && (
              <CheckRow ok>
                Self-consistency:{" "}
                {ctx.voteAgreement != null ? <>{ctx.voteAgreement}/3 votes agree</> : "—"}
                {p.logprob_confidence != null ? <> · model confidence {fmtPct(p.logprob_confidence)}</> : null}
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
                <span className="ml-auto text-[10.5px] font-semibold text-clay/80">Confidence: {p.confidence}</span>
              )}
            </div>
            {p.flag_reason && (
              <div className="border-b border-linen bg-clay/[0.04] px-3.5 py-2.5 text-[11.5px] font-medium leading-snug text-clay">
                {p.flag_reason}
              </div>
            )}
            {p.source_page != null ? (
              <CheckRow ok>Quote located on page {p.source_page}</CheckRow>
            ) : (
              <CheckRow ok={false}>No source quote located</CheckRow>
            )}
            {ctx.voteAgreement != null && (
              <CheckRow ok={ctx.voteAgreement >= 2}>
                Self-consistency: {ctx.voteAgreement}/3 extractions agree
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
                <HighlightedQuote quote={line} numericValue={ctx.numericValue} highlightText={ctx.highlightText} />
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
