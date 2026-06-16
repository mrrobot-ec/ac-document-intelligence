"use client";
import { useMemo, useState } from "react";
import { cn } from "@/lib/cn";
import {
  claimKey,
  markerIndex,
  numberClaims,
  sortByStatusWorstFirst,
  statusRank,
  type NumberedClaim,
} from "@/lib/memo-format";
import { ClaimMarker, ClaimStatusPill } from "@/components/memo/claim-chip";
import { ClaimDrawer } from "@/components/memo/claim-drawer";
import {
  fmtMetric,
  metricLabel,
  parseAppendix,
  type AppendixFund,
} from "@/lib/dashboard-format";
import type { ClaimDetail, SectionDetail } from "@/lib/api/hooks";

/* The audit view body: memo sections with inline claim markers (left/top) + the
 * all-claims table (below). One shared drawer is driven by whichever marker/row the
 * reviewer clicks — the marker number is the join key between the prose and the table. */

interface NumberedClaimRow extends NumberedClaim<ClaimDetail> {
  sectionTitle: string;
}

function refSummary(claim: ClaimDetail): string {
  const refs = claim.refs ?? [];
  if (refs.length === 0) return "—";
  const counts = new Map<string, number>();
  for (const r of refs) counts.set(r.ref_type, (counts.get(r.ref_type) ?? 0) + 1);
  return [...counts.entries()].map(([t, n]) => (n > 1 ? `${n}× ${t}` : t)).join(", ");
}

/** Render one block's text with its claim markers appended (claims attach at block end). */
function Block({
  text,
  claims,
  sectionIndex,
  blockIndex,
  markers,
  activeMarker,
  onOpen,
}: {
  text: string;
  claims: ClaimDetail[];
  sectionIndex: number;
  blockIndex: number;
  markers: Map<string, number>;
  activeMarker: number | null;
  onOpen: (claim: ClaimDetail, marker: number) => void;
}) {
  return (
    <p className="text-[13.5px] leading-relaxed text-grey/90">
      {text}
      {claims.map((claim, claimIndex) => {
        const marker = markers.get(claimKey(sectionIndex, blockIndex, claimIndex));
        if (marker == null) return null;
        return (
          <ClaimMarker
            key={claimIndex}
            marker={marker}
            status={claim.status}
            active={activeMarker === marker}
            onClick={() => onOpen(claim, marker)}
          />
        );
      })}
    </p>
  );
}

/* The Data Appendix is structurally different from the prose sections: it's one
 * newline-formatted metric dump per fund and carries no claims. We parse it into
 * per-fund records and render a real metric table (humanised labels + formatted
 * values) so it reads on-brand next to the dashboard — not a run-on snake_case
 * wall. If the backend text ever stops parsing we fall back to a faithful
 * whitespace-preserving render so no data is lost. */

function AppendixFundCard({ fund }: { fund: AppendixFund }) {
  const months = fund.metrics.find((m) => m.months != null)?.months ?? null;
  return (
    <div className="overflow-hidden rounded-[12px] border border-linen bg-canvas">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 border-b border-linen bg-paper/40 px-4 py-2.5">
        <span className="font-serif text-[14px] font-medium text-forest">{fund.name}</span>
        <span className="text-[11px] text-grey/55">
          {fund.strategy && <span>{fund.strategy}</span>}
          {fund.strategy && months != null && <span className="text-grey/35"> · </span>}
          {months != null && <span className="font-mono">{months}m</span>}
        </span>
      </div>
      <dl className="grid grid-cols-2 gap-x-6 gap-y-1.5 px-4 py-3 sm:grid-cols-3">
        {fund.metrics.map((m) => (
          <div key={m.key} className="flex items-baseline justify-between gap-2" title={m.note ?? undefined}>
            <dt className="eyebrow truncate">{metricLabel(m.key)}</dt>
            <dd className="shrink-0 font-mono tnum text-[12px] text-forest">{fmtMetric(m.key, m.value)}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

function AppendixSection({ section }: { section: SectionDetail }) {
  const blockTexts = (section.blocks ?? []).map((b) => b.text);
  const funds = parseAppendix(blockTexts);
  return (
    <section aria-labelledby={`sec-${section.name}`}>
      <h2
        id={`sec-${section.name}`}
        className="mb-2.5 font-serif text-[19px] font-medium text-forest"
      >
        {section.title}
      </h2>
      {funds ? (
        <div className="space-y-2.5">
          {funds.map((fund, i) => (
            <AppendixFundCard key={`${i}-${fund.name}`} fund={fund} />
          ))}
        </div>
      ) : (
        // Fallback: keep the backend's line breaks (and humanise the visible keys)
        // so a format we can't fully parse still reads as a list, not a wall.
        <div className="space-y-2.5">
          {blockTexts.map((text, i) => (
            <p
              key={i}
              className="whitespace-pre-line rounded-[12px] border border-linen bg-canvas px-4 py-3 font-mono text-[12px] leading-relaxed text-grey/90"
            >
              {text}
            </p>
          ))}
        </div>
      )}
    </section>
  );
}

type SortMode = "status" | "section";

export function MemoBody({ sections }: { sections: SectionDetail[] }) {
  const [active, setActive] = useState<{ claim: ClaimDetail; marker: number } | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [sortMode, setSortMode] = useState<SortMode>("status");

  const numbered = useMemo(() => numberClaims<ClaimDetail>(sections), [sections]);
  const markers = useMemo(() => markerIndex(numbered), [numbered]);

  const rows: NumberedClaimRow[] = useMemo(
    () =>
      numbered.map((n) => ({
        ...n,
        sectionTitle: sections[n.sectionIndex]?.title ?? "—",
      })),
    [numbered, sections],
  );

  const sortedRows = useMemo(() => {
    if (sortMode === "section") {
      return [...rows].sort((a, b) => a.marker - b.marker);
    }
    return sortByStatusWorstFirst(rows, (r) => r.claim.status);
  }, [rows, sortMode]);

  function open(claim: ClaimDetail, marker: number) {
    setActive({ claim, marker });
    setDrawerOpen(true);
  }

  return (
    <div className="space-y-6">
      {/* Sections */}
      <article className="space-y-6">
        {sections.map((section, sectionIndex) =>
          section.name === "data_appendix" ? (
            <AppendixSection key={section.name} section={section} />
          ) : (
            <section key={section.name} aria-labelledby={`sec-${section.name}`}>
              <h2
                id={`sec-${section.name}`}
                className="mb-2.5 font-serif text-[19px] font-medium text-forest"
              >
                {section.title}
              </h2>
              <div className="space-y-2.5">
                {(section.blocks ?? []).map((block, blockIndex) => (
                  <Block
                    key={blockIndex}
                    text={block.text}
                    claims={block.claims ?? []}
                    sectionIndex={sectionIndex}
                    blockIndex={blockIndex}
                    markers={markers}
                    activeMarker={drawerOpen ? active?.marker ?? null : null}
                    onOpen={open}
                  />
                ))}
              </div>
            </section>
          ),
        )}
      </article>

      {/* All-claims audit table */}
      <section aria-labelledby="all-claims" className="rounded-[13px] border border-linen bg-canvas">
        <div className="flex items-center justify-between gap-3 border-b border-linen px-4 py-3">
          <h3 id="all-claims" className="text-[13px] font-bold text-forest">
            All claims
            <span className="ml-2 font-medium text-grey/45">{rows.length}</span>
          </h3>
          <div className="flex items-center gap-1.5 text-[11px]">
            <span className="text-grey/45">Sort</span>
            <button
              type="button"
              onClick={() => setSortMode("status")}
              aria-pressed={sortMode === "status"}
              className={cn(
                "rounded-[7px] px-2 py-1 font-medium outline-none focus-visible:ring-2 focus-visible:ring-gold",
                sortMode === "status" ? "bg-aston/10 text-aston" : "text-grey/55 hover:bg-linen/60",
              )}
            >
              Worst first
            </button>
            <button
              type="button"
              onClick={() => setSortMode("section")}
              aria-pressed={sortMode === "section"}
              className={cn(
                "rounded-[7px] px-2 py-1 font-medium outline-none focus-visible:ring-2 focus-visible:ring-gold",
                sortMode === "section" ? "bg-aston/10 text-aston" : "text-grey/55 hover:bg-linen/60",
              )}
            >
              Reading order
            </button>
          </div>
        </div>
        {rows.length === 0 ? (
          <p className="px-4 py-6 text-center text-[12.5px] text-grey/50">
            This memo has no grounded claims.
          </p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse">
              <thead>
                <tr>
                  <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">#</th>
                  <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Claim</th>
                  <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Section</th>
                  <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Status</th>
                  <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Refs</th>
                </tr>
              </thead>
              <tbody>
                {sortedRows.map((row) => {
                  const loud = statusRank(row.claim.status) <= 1;
                  return (
                    <tr
                      key={row.marker}
                      onClick={() => open(row.claim, row.marker)}
                      className={cn(
                        "cursor-pointer outline-none transition-colors hover:bg-paper/60",
                        loud && "bg-clay/[0.05]",
                      )}
                    >
                      <td className="border-b border-linen px-3 py-2 align-top">
                        <ClaimMarker
                          marker={row.marker}
                          status={row.claim.status}
                          onClick={() => open(row.claim, row.marker)}
                        />
                      </td>
                      <td className="border-b border-linen px-3 py-2 text-[12px] text-forest">
                        {row.claim.claim_text}
                      </td>
                      <td className="border-b border-linen px-3 py-2 text-[11.5px] text-grey/60">
                        {row.sectionTitle}
                      </td>
                      <td className="border-b border-linen px-3 py-2">
                        <ClaimStatusPill status={row.claim.status} />
                      </td>
                      <td className="border-b border-linen px-3 py-2 font-mono text-[11px] text-grey/55">
                        {refSummary(row.claim)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ClaimDrawer
        claim={active?.claim ?? null}
        marker={active?.marker ?? null}
        open={drawerOpen}
        onOpenChange={setDrawerOpen}
      />
    </div>
  );
}
