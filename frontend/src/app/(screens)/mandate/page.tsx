"use client";
import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useDatasets } from "@/lib/api/hooks";
import { PageHeader } from "@/components/shell/page-header";

/* Redirector: pick the most recent `ready` dataset and forward to its mandate screen.
 * No ready dataset → empty state pointing at Universe (mirrors the dashboard redirector). */

function mostRecentReady(items: { id: string; status: string; created_at: string }[]) {
  return (
    items
      .filter((d) => d.status === "ready")
      .sort((a, b) => b.created_at.localeCompare(a.created_at))[0] ?? null
  );
}

export default function MandateRedirectPage() {
  const router = useRouter();
  const { data, isLoading, error } = useDatasets();
  const target = data ? mostRecentReady(data.items) : null;

  useEffect(() => {
    if (target) router.replace(`/universe/${target.id}/mandate`);
  }, [target, router]);

  if (isLoading) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="header-wash border-b border-linen px-7 pb-5 pt-6 text-[13px] text-grey/50">
          Loading mandate…
        </div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex-1 overflow-auto px-7 py-6">
        <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
          Couldn’t load datasets. {error instanceof Error ? error.message : "Please try again."}
        </div>
      </div>
    );
  }

  if (target) {
    return (
      <div className="flex-1 overflow-auto">
        <div className="header-wash border-b border-linen px-7 pb-5 pt-6 text-[13px] text-grey/50">
          Opening mandate…
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-auto">
      <PageHeader title="Mandate" subtitle="Screen a fund universe against an IC mandate." />
      <div className="px-7 py-6">
        <div className="rounded-[13px] border border-linen bg-canvas px-6 py-8 text-center">
          <div className="font-serif text-[18px] text-forest">No ready dataset yet</div>
          <p className="mx-auto mt-1 max-w-md text-[13px] text-grey/60">
            A mandate screens a dataset whose metrics have been computed. Upload and process a
            universe first.
          </p>
          <Link
            href="/universe"
            className="mt-4 inline-block rounded-[10px] border border-linen bg-canvas px-3.5 py-2 text-[12px] font-semibold text-aston outline-none hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold"
          >
            Go to Universe →
          </Link>
        </div>
      </div>
    </div>
  );
}
