"use client";
import { useMemo, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import { cn } from "@/lib/cn";
import { fmtMonth, fmtPct, fmtSignedPct } from "@/lib/format";
import { useFund, useFundReturns, type FundTerm, type MonthCell, type ShareClassOut } from "@/lib/api/hooks";
import { KpiCard } from "@/components/patterns/kpi-card";
import { RightDrawer } from "@/components/patterns/right-drawer";
import { ProvenanceBody, type ProvenanceContext } from "@/components/funds/provenance-body";
import { HeatGrid } from "@/components/funds/heat-grid";
import { buildGrowthSeries } from "@/components/funds/performance-chart";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

// Recharts is a client-only charting lib; load it without SSR to avoid any
// server-render/import issues under Next 16's React Server Components.
const PerformanceChart = dynamic(
  () => import("@/components/funds/performance-chart").then((m) => m.PerformanceChart),
  {
    ssr: false,
    loading: () => <div className="h-[200px] w-full animate-pulse rounded-lg bg-linen/40" />,
  },
);

/* ── Term presentation ─────────────────────────────────────────── */

const TERM_LABELS: Record<string, string> = {
  fund_aum: "Fund AUM",
  management_fee_pct: "Management fee",
  incentive_fee_pct: "Incentive fee",
  redemption_frequency: "Redemption",
  lockup_months: "Lock-up",
  high_water_mark: "High-water mark",
  hurdle: "Hurdle",
};

function humanize(key: string): string {
  return key
    .replace(/_/g, " ")
    .replace(/\bpct\b/gi, "")
    .replace(/\s+/g, " ")
    .trim()
    .replace(/^\w/, (c) => c.toUpperCase());
}

function termLabel(key: string): string {
  return TERM_LABELS[key] ?? humanize(key);
}

/** Display value for a term (string already formatted). */
function termValue(term: FundTerm): string {
  if (term.value_text != null && term.value_text !== "") return term.value_text;
  if (term.value_numeric != null) {
    if (term.key.endsWith("_pct")) return fmtPct(term.value_numeric);
    if (term.key === "lockup_months") return `${term.value_numeric} mo`;
    return String(term.value_numeric);
  }
  return "—";
}

/* ── Alias decision badge ──────────────────────────────────────── */

function aliasBadge(decidedBy: string): string {
  const k = decidedBy.toLowerCase();
  if (k.startsWith("exact")) return "bg-lime/40 text-aston";
  if (k.startsWith("llm")) return "bg-gold/20 text-golddk";
  if (k.startsWith("fuzzy")) return "bg-beige/30 text-grey/70";
  if (k.startsWith("user")) return "bg-aston/10 text-aston";
  return "bg-linen text-grey/60";
}

function docBadge(docType: string | null): { label: string; cls: string } {
  const key = (docType ?? "").toLowerCase();
  if (key.includes("factsheet")) return { label: "Factsheet", cls: "bg-lime/40 text-aston" };
  if (key.includes("statement")) return { label: "Statement", cls: "bg-beige/30 text-golddk" };
  if (key.includes("estimate") || key.includes("email") || key.includes("eml"))
    return { label: "Estimate", cls: "bg-gold/20 text-golddk" };
  if (key.includes("csv")) return { label: "CSV", cls: "bg-linen text-grey/70" };
  if (!docType) return { label: "Document", cls: "bg-linen/60 text-grey/50" };
  return { label: docType, cls: "bg-linen text-grey/70" };
}

/* ── Section heading + card shells ─────────────────────────────── */

function Card({ children, className }: { children: React.ReactNode; className?: string }) {
  return <div className={cn("rounded-[13px] border border-linen bg-canvas px-4 py-3.5", className)}>{children}</div>;
}

function CardTitle({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <h3 className="mb-3 flex items-center text-[13px] font-bold text-forest">
      {children}
      {right && <span className="ml-auto text-[10.5px] font-medium text-grey/55">{right}</span>}
    </h3>
  );
}

/** Small gold provenance chip (e.g. p.1) that opens the drawer. */
function ProvChip({ page, onClick }: { page: number | null | undefined; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      className="ml-1 rounded-[4px] border border-gold/40 bg-gold/10 px-1 align-super font-mono text-[8.5px] font-semibold leading-none text-golddk outline-none hover:bg-gold/20 focus-visible:ring-2 focus-visible:ring-gold"
    >
      p.{page ?? "?"}
    </button>
  );
}

/* ── Header chip ───────────────────────────────────────────────── */

function HeaderChip({ children, gold }: { children: React.ReactNode; gold?: boolean }) {
  return (
    <span
      className={cn(
        "rounded-[7px] px-2.5 py-1 text-[11px]",
        gold ? "bg-gold/15 text-gold" : "bg-white/[0.08] text-linen/85",
      )}
    >
      {children}
    </span>
  );
}

/* ── Component ─────────────────────────────────────────────────── */

export function FundProfile({ id }: { id: string }) {
  const { data: profile, isLoading, error } = useFund(id);
  const { data: series } = useFundReturns(id);

  const [drawerCtx, setDrawerCtx] = useState<ProvenanceContext | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);

  function openProvenance(ctx: ProvenanceContext) {
    setDrawerCtx(ctx);
    setDrawerOpen(true);
  }

  // Primary share class: prefer the one the returns series resolved to, else the
  // share class with the most months, else the first.
  const primaryShareClassId = useMemo(() => {
    if (series?.share_class_id) return series.share_class_id;
    const classes = profile?.share_classes ?? [];
    if (classes.length === 0) return null;
    return [...classes].sort((a, b) => b.months_count - a.months_count)[0].id;
  }, [series?.share_class_id, profile?.share_classes]);

  // Heat-grid cells: the primary share class's monthly returns.
  const heatCells: MonthCell[] = useMemo(() => {
    const all = profile?.returns_by_month ?? [];
    if (!primaryShareClassId) return all;
    const filtered = all.filter((c) => c.share_class_id === primaryShareClassId);
    return filtered.length > 0 ? filtered : all;
  }, [profile?.returns_by_month, primaryShareClassId]);

  const growth = useMemo(() => (series ? buildGrowthSeries(series.points) : []), [series]);

  // YTD per share class (latest year) for the share-class list.
  const ytdByYear = useMemo(() => series?.ytd_by_year ?? {}, [series?.ytd_by_year]);
  const latestYearKey = useMemo(() => {
    const years = Object.keys(ytdByYear);
    return years.length > 0 ? years.sort().at(-1) ?? null : null;
  }, [ytdByYear]);

  /* ── Loading / error / not-found ───────────────────────────── */

  if (isLoading) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="h-[180px] bg-forest" />
        <div className="px-7 py-6 text-[13px] text-grey/50">Loading fund…</div>
      </div>
    );
  }

  const notFound =
    !!error &&
    (((error as { status?: number }).status === 404) ||
      /not found|404/i.test(error instanceof Error ? error.message : ""));

  if (notFound || (!profile && error)) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="header-wash grid min-h-[180px] place-items-center border-b border-linen px-7 text-center">
          <div>
            <div className="font-serif text-[20px] text-forest">Fund not found</div>
            <p className="mt-1 text-[13px] text-grey/60">
              This fund doesn’t exist or was removed.
            </p>
            <Link
              href="/funds"
              className="mt-3 inline-block rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] font-medium text-aston outline-none hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
            >
              ← Back to Funds
            </Link>
          </div>
        </div>
      </div>
    );
  }

  if (error || !profile) {
    return (
      <div className="flex-1 overflow-auto px-7 py-6">
        <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
          Couldn’t load this fund. {error instanceof Error ? error.message : "Please try again."}
        </div>
      </div>
    );
  }

  const { identity, stats, terms, share_classes, aliases, source_documents } = profile;
  const inception = identity.inception_date ? fmtMonth(identity.inception_date.slice(0, 7)) : null;

  return (
    <div className="flex-1 overflow-auto">
      {/* ── Forest header band ─────────────────────────────────── */}
      <div className="relative overflow-hidden bg-forest px-7 pb-5 pt-5 text-linen">
        <div
          aria-hidden
          className="pointer-events-none absolute inset-0"
          style={{
            background:
              "radial-gradient(110% 200% at 92% -40%, rgba(224,169,32,0.16), transparent 55%)",
          }}
        />
        <div className="relative">
          <div className="text-[11px] text-linen/55">
            <Link href="/funds" className="text-linen/70 outline-none hover:text-linen focus-visible:underline">
              Funds
            </Link>{" "}
            / {identity.name}
          </div>
          <h2 className="mt-1 font-serif text-[24px] font-medium leading-tight text-white">{identity.name}</h2>

          <div className="mt-2 flex flex-wrap items-center gap-2">
            {identity.manager && <HeaderChip>{identity.manager}</HeaderChip>}
            {identity.strategy && <HeaderChip gold>{identity.strategy}</HeaderChip>}
            {inception && <HeaderChip>Inception {inception}</HeaderChip>}
            <HeaderChip>
              {share_classes.length} {share_classes.length === 1 ? "share class" : "share classes"}
            </HeaderChip>
          </div>

          {/* KPI strip */}
          <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <KpiCard label="Latest YTD" tone="none" value={<span className="text-golddk">{fmtSignedPct(stats.ytd)}</span>} />
            <KpiCard label="Cumulative return" value={fmtSignedPct(stats.cumulative_return)} />
            <KpiCard label="Best month" tone="pos" value={fmtSignedPct(stats.best_month)} />
            <KpiCard label="Worst month" tone="neg" value={fmtSignedPct(stats.worst_month)} />
            <KpiCard label="Months tracked" value={stats.months_count} />
          </div>
        </div>
      </div>

      {/* ── Body ───────────────────────────────────────────────── */}
      <div className="grid grid-cols-1 gap-3.5 px-7 py-5 lg:grid-cols-[1.5fr_1fr]">
        {/* Left column */}
        <div className="flex flex-col gap-3.5">
          <Card>
            <CardTitle right="Growth of $1,000 · net">Cumulative performance</CardTitle>
            {growth.length > 0 ? (
              <PerformanceChart data={growth} />
            ) : (
              <div className="grid h-[200px] place-items-center text-[12px] text-grey/45">
                No return history to chart.
              </div>
            )}
          </Card>

          <Card>
            <CardTitle right="net of fees · % · * estimate">Monthly returns</CardTitle>
            {heatCells.length > 0 ? (
              <HeatGrid
                cells={heatCells}
                onSelect={(cell) =>
                  openProvenance({
                    title: identity.name,
                    eyebrow: fmtMonth(`${cell.year}-${String(cell.month).padStart(2, "0")}`),
                    value: fmtSignedPct(cell.value),
                    valueTone: cell.value >= 0 ? "pos" : "neg",
                    isEstimate: cell.is_estimate,
                    numericValue: cell.value,
                    voteAgreement: cell.vote_agreement,
                    statusOverride: cell.status,
                    provenance: cell.provenance,
                  })
                }
              />
            ) : (
              <div className="py-8 text-center text-[12px] text-grey/45">No monthly returns yet.</div>
            )}
          </Card>
        </div>

        {/* Right column */}
        <div className="flex flex-col gap-3.5">
          {/* Key terms */}
          <Card>
            <CardTitle>Key terms</CardTitle>
            {terms.length === 0 ? (
              <p className="text-[12px] text-grey/45">No terms extracted.</p>
            ) : (
              <div>
                {terms.map((term) => (
                  <div
                    key={term.key}
                    className="flex items-center justify-between border-b border-linen/70 py-1.5 text-[12px] last:border-b-0"
                  >
                    <span className="text-grey/65">{termLabel(term.key)}</span>
                    <span className="flex items-center text-right font-semibold text-forest">
                      {termValue(term)}
                      <ProvChip
                        page={term.provenance.source_page}
                        onClick={() =>
                          openProvenance({
                            title: termLabel(term.key),
                            eyebrow: `Key term${term.as_of_date ? ` · as of ${term.as_of_date}` : ""}`,
                            value: termValue(term),
                            valueTone: "gold",
                            numericValue: term.key.endsWith("_pct") ? term.value_numeric : null,
                            highlightText: term.value_text,
                            provenance: term.provenance,
                          })
                        }
                      />
                    </span>
                  </div>
                ))}
              </div>
            )}
          </Card>

          {/* Share classes */}
          <Card>
            <CardTitle>Share classes</CardTitle>
            <div className="flex flex-col gap-2">
              {share_classes.map((sc: ShareClassOut) => {
                const isPrimary = sc.id === primaryShareClassId;
                const ytd = isPrimary && latestYearKey ? ytdByYear[latestYearKey] : undefined;
                const hasData = sc.months_count > 0;
                return (
                  <div
                    key={sc.id}
                    className="flex items-center gap-2.5 rounded-[9px] border border-linen px-3 py-2 text-[12px]"
                  >
                    <span className="font-semibold text-forest">{sc.share_class}</span>
                    <span className="text-grey/60">{sc.currency}</span>
                    {isPrimary && hasData && (
                      <span className="rounded-[5px] bg-lime/40 px-1.5 py-0.5 text-[9px] font-semibold text-aston">
                        primary
                      </span>
                    )}
                    <span className="ml-auto font-mono text-[11.5px] tnum">
                      {ytd !== undefined ? (
                        <span className="font-semibold text-aston">{fmtSignedPct(ytd)} YTD</span>
                      ) : hasData ? (
                        <span className="text-grey/55">{sc.months_count} mo</span>
                      ) : (
                        <span className="text-grey/45">no data</span>
                      )}
                    </span>
                  </div>
                );
              })}
            </div>
          </Card>

          {/* Identity & aliases */}
          <Card>
            <CardTitle right={`${aliases.length} ${aliases.length === 1 ? "variant" : "variants"} merged`}>
              Identity &amp; aliases
            </CardTitle>
            {aliases.length === 0 ? (
              <p className="text-[12px] text-grey/45">No alternate names recorded.</p>
            ) : (
              <div>
                {aliases.map((a, i) => (
                  <div key={`${a.alias}-${i}`} className="flex items-center gap-2 py-1.5 text-[11.5px] text-grey/70">
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-beige" />
                    <span className="min-w-0 truncate">{a.alias}</span>
                    <span
                      className={cn(
                        "ml-auto shrink-0 rounded-[5px] px-1.5 py-0.5 font-mono text-[9px] font-semibold",
                        aliasBadge(a.decided_by),
                      )}
                    >
                      {a.decided_by}
                    </span>
                  </div>
                ))}
              </div>
            )}

            {/* Source documents */}
            {source_documents.length > 0 && (
              <div className="mt-3 border-t border-linen/70 pt-3">
                <div className="eyebrow mb-2">Source documents</div>
                <div className="flex flex-wrap gap-1.5">
                  {source_documents.map((doc) => {
                    const badge = docBadge(doc.doc_type);
                    return (
                      <a
                        key={doc.id}
                        href={`${API_BASE}/api/documents/${doc.id}/blob`}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1.5 rounded-[7px] bg-paper px-2.5 py-1.5 text-[10.5px] text-grey/75 outline-none hover:bg-linen focus-visible:ring-2 focus-visible:ring-gold"
                      >
                        <span aria-hidden className="text-beige">📄</span>
                        <span className="max-w-[140px] truncate">{doc.name}</span>
                        <span className={cn("rounded px-1 py-0.5 text-[9px] font-semibold", badge.cls)}>
                          {badge.label}
                        </span>
                      </a>
                    );
                  })}
                </div>
              </div>
            )}
          </Card>
        </div>
      </div>

      {/* Provenance drawer */}
      <RightDrawer open={drawerOpen} onOpenChange={setDrawerOpen} title="Provenance" tone="light">
        {drawerCtx ? <ProvenanceBody ctx={drawerCtx} /> : null}
      </RightDrawer>
    </div>
  );
}
