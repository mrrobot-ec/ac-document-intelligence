"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { cn } from "@/lib/cn";
import { fmtSignedPct, toneClass, ytdTone } from "@/lib/format";
import { useFunds, type FundsFilters } from "@/lib/api/hooks";
import { Pagination } from "@/components/patterns/pagination";
import { StatusChip } from "@/components/patterns/status-chip";

export function FundsList() {
  const [filters, setFilters] = useState<FundsFilters>({ limit: 25, offset: 0 });
  const [search, setSearch] = useState("");

  const { data, isLoading, error } = useFunds(filters);

  // Debounce the search box into the funds filter.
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

  const items = data?.items ?? [];
  const strategies = data?.strategies ?? [];
  const isEmpty = !isLoading && !error && items.length === 0;

  return (
    <div className="flex-1 overflow-auto px-7 py-5">
      {/* Search + strategy filter */}
      <div className="flex flex-wrap items-center gap-2.5">
        <input
          type="search"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Search funds or managers…"
          aria-label="Search funds"
          className="w-64 rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] text-grey/80 outline-none placeholder:text-grey/40 focus-visible:ring-2 focus-visible:ring-gold"
        />
        <select
          value={filters.strategy ?? ""}
          onChange={(e) => setFilters((f) => ({ ...f, strategy: e.target.value || undefined, offset: 0 }))}
          className="rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12px] text-grey/80 outline-none focus-visible:ring-2 focus-visible:ring-gold"
          aria-label="Strategy"
        >
          <option value="">All strategies</option>
          {strategies.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>
        {data && (
          <span className="ml-auto text-[12px] text-grey/55">
            {data.total} {data.total === 1 ? "fund" : "funds"}
          </span>
        )}
      </div>

      {/* Body */}
      <div className="mt-4">
        {isLoading && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading…</div>
        )}

        {error && !isLoading && (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load funds. {error instanceof Error ? error.message : "Please try again."}
          </div>
        )}

        {isEmpty && (
          <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
            <div className="font-serif text-[15px] text-forest">No funds found</div>
            <p className="mt-1 max-w-sm text-[12.5px] text-grey/55">
              Try a different search, or clear the strategy filter.
            </p>
          </div>
        )}

        {!isLoading && !error && items.length > 0 && (
          <div className="overflow-hidden rounded-[12px] border border-linen bg-canvas">
            <table className="w-full border-collapse">
              <thead>
                <tr>
                  <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Fund</th>
                  <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Strategy</th>
                  <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-right font-semibold">AUM</th>
                  <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-right font-semibold">Latest YTD</th>
                  <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-right font-semibold">Classes</th>
                  <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Status</th>
                </tr>
              </thead>
              <tbody>
                {items.map((fund) => (
                  <tr key={fund.id} className="lift group cursor-pointer transition-colors hover:bg-paper/60">
                    <td className="border-b border-linen px-4 py-2.5">
                      <Link
                        href={`/funds/${fund.id}`}
                        className="block outline-none focus-visible:underline"
                      >
                        <span className="block font-serif text-[13.5px] font-medium text-forest group-hover:text-aston">
                          {fund.name}
                        </span>
                        <span className="mt-0.5 block text-[10.5px] text-grey/55">{fund.manager ?? "—"}</span>
                      </Link>
                    </td>
                    <td className="border-b border-linen px-4 py-2.5">
                      {fund.strategy ? (
                        <span className="inline-block rounded-md bg-lime/40 px-2 py-1 text-[10px] font-semibold text-aston">
                          {fund.strategy}
                        </span>
                      ) : (
                        <span className="text-[11px] text-grey/40">—</span>
                      )}
                    </td>
                    <td className="border-b border-linen px-4 py-2.5 text-right font-mono text-[11.5px] tnum text-grey/80">
                      {fund.aum ?? "—"}
                    </td>
                    <td
                      className={cn(
                        "border-b border-linen px-4 py-2.5 text-right font-mono text-[11.5px] font-semibold tnum",
                        toneClass(ytdTone(fund.latest_ytd)),
                      )}
                    >
                      {fmtSignedPct(fund.latest_ytd)}
                    </td>
                    <td className="border-b border-linen px-4 py-2.5 text-right font-mono text-[11.5px] tnum text-grey/70">
                      {fund.share_class_count}
                    </td>
                    <td className="border-b border-linen px-4 py-2.5">
                      <StatusChip status={fund.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <Pagination
              total={data?.total ?? 0}
              limit={filters.limit}
              offset={filters.offset}
              onChange={({ limit, offset }) => setFilters((f) => ({ ...f, limit, offset }))}
            />
          </div>
        )}
      </div>
    </div>
  );
}
