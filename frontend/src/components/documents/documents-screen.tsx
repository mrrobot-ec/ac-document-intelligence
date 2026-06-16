"use client";
import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { cn } from "@/lib/cn";
import { subscribeLive } from "@/lib/live";
import { useConnections, useDocuments, type DocumentFilters, type DocumentOut } from "@/lib/api/hooks";
import { Pagination } from "@/components/patterns/pagination";
import { ConnectionBar } from "@/components/documents/connection-bar";
import { SummaryCards } from "@/components/documents/summary-cards";
import { DocumentList } from "@/components/documents/document-list";
import { DocumentPreview } from "@/components/documents/document-preview";

/** Status filter chips — the values the list endpoint accepts. */
const STATUS_FILTERS: { value: string | undefined; label: string }[] = [
  { value: undefined, label: "All" },
  { value: "ready", label: "Ready" },
  { value: "needs_review", label: "Needs review" },
  { value: "processing", label: "Processing" },
];

export function DocumentsScreen() {
  const queryClient = useQueryClient();

  const [filters, setFilters] = useState<DocumentFilters>({ limit: 50, offset: 0 });
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<DocumentOut | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [live, setLive] = useState(false);
  const [lastSync, setLastSync] = useState<number | null>(null);

  const docs = useDocuments(filters);
  const conn = useConnections();

  // Live pipeline: invalidate the documents list whenever an event arrives.
  useEffect(() => {
    const unsubscribe = subscribeLive({
      onEvent: () => {
        setLastSync(Date.now());
        void queryClient.invalidateQueries({ queryKey: ["documents"] });
      },
      onStatus: (connected) => {
        setLive(connected);
        if (connected) setLastSync((prev) => prev ?? Date.now());
      },
    });
    return unsubscribe;
  }, [queryClient]);

  // Debounce the search box into the documents filter.
  const searchTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => {
    if (searchTimer.current) clearTimeout(searchTimer.current);
    searchTimer.current = setTimeout(() => {
      setFilters((f) => ({ ...f, q: search.trim() || undefined, offset: 0 }));
    }, 250);
    return () => {
      if (searchTimer.current) clearTimeout(searchTimer.current);
    };
  }, [search]);

  function openDoc(doc: DocumentOut) {
    setSelected(doc);
    setDrawerOpen(true);
  }

  const documents = docs.data?.documents ?? [];
  // `total` is the exact count of documents matching the active status/q filter
  // (the endpoint computes it server-side, like Returns/Funds). The pager uses it
  // directly — correct page counts under any filter, with no phantom empty pages.
  // (`counts` stays the UNfiltered per-status breakdown that drives the chips.)
  const total = docs.data?.total ?? 0;
  const isEmpty = !docs.isLoading && !docs.error && documents.length === 0;

  return (
    <div className="flex-1 overflow-auto px-7 py-5">
      {/* Connection bar */}
      <ConnectionBar connection={conn.data} live={live} lastSync={lastSync} />

      {/* Summary cards */}
      <div className="mt-4">
        <SummaryCards counts={docs.data?.counts} />
      </div>

      {/* Search + filter */}
      <div className="mt-5 flex flex-wrap items-center gap-2.5">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search documents…"
          aria-label="Search documents"
          className="w-64 rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] text-grey/80 outline-none placeholder:text-grey/40 focus-visible:ring-2 focus-visible:ring-gold"
        />
        <div className="inline-flex overflow-hidden rounded-[9px] border border-linen bg-canvas">
          {STATUS_FILTERS.map((s) => {
            const active = filters.status === s.value;
            return (
              <button
                key={s.label}
                type="button"
                onClick={() => setFilters((f) => ({ ...f, status: s.value, offset: 0 }))}
                className={cn(
                  "px-3 py-1.5 text-[12px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-gold",
                  active ? "bg-aston text-canvas" : "text-grey/70 hover:bg-linen/50",
                )}
              >
                {s.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* Body */}
      <div className="mt-4">
        {docs.isLoading && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading…</div>
        )}

        {docs.error && !docs.isLoading && (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load documents. {docs.error instanceof Error ? docs.error.message : "Please try again."}
          </div>
        )}

        {isEmpty && (
          <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
            <div className="font-serif text-[15px] text-forest">No documents yet</div>
            <p className="mt-1 max-w-sm text-[12.5px] text-grey/55">
              Connect Drive and sync, or upload a file to start the pipeline.
            </p>
          </div>
        )}

        {!docs.isLoading && !docs.error && documents.length > 0 && (
          <>
            <DocumentList documents={documents} selectedId={selected?.id ?? null} onSelect={openDoc} />
            <div className="mt-3 rounded-[12px] border border-linen bg-canvas">
              <Pagination
                total={total}
                limit={filters.limit}
                offset={filters.offset}
                onChange={({ limit, offset }) => setFilters((f) => ({ ...f, limit, offset }))}
              />
            </div>
          </>
        )}
      </div>

      {/* Preview drawer */}
      <DocumentPreview doc={selected} open={drawerOpen} onOpenChange={setDrawerOpen} />
    </div>
  );
}
