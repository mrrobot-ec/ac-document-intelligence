"use client";
import { useEffect } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { useDatasets } from "@/lib/api/hooks";
import { PageHeader } from "@/components/shell/page-header";

/**
 * `/dashboard` is a thin redirector: it picks the most recently-created `ready`
 * dataset and replaces into its dashboard. While the dataset list loads it shows
 * a skeleton; with no ready dataset it shows an empty-state card linking to the
 * Universe importer (the only way to get a ready dataset).
 */
export default function DashboardRedirectPage() {
  const router = useRouter();
  const { data, isLoading, error } = useDatasets();

  const items = data?.items ?? [];
  const target = [...items]
    .filter((d) => d.status === "ready")
    .sort((a, b) => +new Date(b.created_at) - +new Date(a.created_at))[0];

  useEffect(() => {
    if (target) router.replace(`/universe/${target.id}/dashboard`);
  }, [target, router]);

  return (
    <>
      <PageHeader eyebrow="Memo Builder" title="Dashboard" subtitle="Performance & risk metrics for a ready universe." />

      <div className="flex-1 overflow-auto px-7 py-5">
        {isLoading && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading…</div>
        )}

        {error && !isLoading && (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load universes. {error instanceof Error ? error.message : "Please try again."}
          </div>
        )}

        {/* Redirecting — a brief flash while the effect navigates. */}
        {!isLoading && !error && target && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Opening dashboard…</div>
        )}

        {!isLoading && !error && !target && (
          <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
            <div className="font-serif text-[15px] text-forest">No ready universe yet</div>
            <p className="mt-1 mb-4 max-w-sm text-[12.5px] text-grey/55">
              Import and validate a fund-universe CSV, then run the metrics to unlock the dashboard.
            </p>
            <Link
              href="/universe"
              className="inline-flex items-center gap-1.5 rounded-[10px] bg-aston px-4 py-2 text-[12.5px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold"
            >
              Go to Universe
            </Link>
          </div>
        )}
      </div>
    </>
  );
}
