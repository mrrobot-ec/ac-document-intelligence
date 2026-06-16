"use client";
import { use } from "react";
import Link from "next/link";
import { useDataset } from "@/lib/api/hooks";
import { datasetDisplayName, fmtCreated } from "@/lib/universe-format";
import { StatusChip } from "@/components/patterns/status-chip";
import { SourceChip } from "@/components/universe/source-chip";
import { MappingPanel } from "@/components/universe/mapping-panel";
import { ValidationReport } from "@/components/universe/validation-report";
import { FundsTable } from "@/components/universe/funds-table";

export default function UniverseDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { data: detail, isLoading, error } = useDataset(id);

  if (isLoading) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="header-wash border-b border-linen px-7 pb-5 pt-6 text-[13px] text-grey/50">Loading universe…</div>
      </div>
    );
  }

  const notFound =
    !!error &&
    (((error as { status?: number }).status === 404) ||
      /not found|404/i.test(error instanceof Error ? error.message : ""));

  if (notFound) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="header-wash grid min-h-[180px] place-items-center border-b border-linen px-7 text-center">
          <div>
            <div className="font-serif text-[20px] text-forest">Universe not found</div>
            <p className="mt-1 text-[13px] text-grey/60">This dataset doesn’t exist or was removed.</p>
            <Link
              href="/universe"
              className="mt-3 inline-block rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] font-medium text-aston outline-none hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
            >
              ← Back to Universe
            </Link>
          </div>
        </div>
      </div>
    );
  }

  if (error || !detail) {
    return (
      <div className="flex-1 overflow-auto px-7 py-6">
        <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
          Couldn’t load this universe. {error instanceof Error ? error.message : "Please try again."}
        </div>
      </div>
    );
  }

  // Funds are persisted for every terminal pipeline state (needs_review |
  // validated | blocked | ready); they only don't exist while still
  // received/processing. Gate on "not mid-pipeline" so a *ready* dataset — the
  // happy-path terminal status — still shows its funds (R6-F1).
  const fundsEnabled = !["received", "processing"].includes(detail.status);
  // Once metrics are computed (ready), surface direct paths into THIS dataset's
  // own analytics/memo flow — the global redirectors jump to the most-recent
  // ready dataset, not necessarily the one being viewed (R6-F2).
  const isReady = detail.status === "ready";
  const displayName = datasetDisplayName(detail.name);

  return (
    <div className="flex-1 overflow-auto">
      {/* Header */}
      <header className="header-wash border-b border-linen px-7 pb-5 pt-6">
        <div className="text-[11px] text-grey/55">
          <Link href="/universe" className="text-grey/70 outline-none hover:text-forest focus-visible:underline">
            Universe
          </Link>{" "}
          / {displayName}
        </div>
        <h1 className="mt-1 font-serif text-[26px] font-medium leading-tight text-forest">{displayName}</h1>
        <div className="mt-2 flex flex-wrap items-center gap-3">
          <StatusChip status={detail.status} />
          <SourceChip source={detail.source} />
          <span className="text-[11.5px] text-grey/55">Created {fmtCreated(detail.created_at)}</span>
        </div>
        {isReady && (
          <div className="mt-3.5 flex flex-wrap items-center gap-2">
            <Link
              href={`/universe/${id}/dashboard`}
              className="inline-flex items-center gap-1.5 rounded-[10px] bg-aston px-3.5 py-2 text-[12px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold"
            >
              View dashboard
            </Link>
            <Link
              href={`/universe/${id}/mandate`}
              className="inline-flex items-center gap-1.5 rounded-[10px] border border-linen bg-canvas px-3.5 py-2 text-[12px] font-medium text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
            >
              Run mandate
            </Link>
          </div>
        )}
      </header>

      {/* Sections */}
      <div className="flex flex-col gap-3.5 px-7 py-5">
        <MappingPanel detail={detail} />
        {detail.validation && <ValidationReport report={detail.validation} />}
        <FundsTable datasetId={id} enabled={fundsEnabled} />
      </div>
    </div>
  );
}
