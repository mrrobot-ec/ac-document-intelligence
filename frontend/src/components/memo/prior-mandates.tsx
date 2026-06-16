"use client";
import { useState } from "react";
import Link from "next/link";
import { fmtCreated } from "@/lib/universe-format";
import type { MandateListItem } from "@/lib/api/hooks";

/* Prior mandates for the dataset, collapsed by default. Each links back into its own
 * results (which loads via ?mandate=…) so a reviewer can re-open an earlier screening. */

export function PriorMandates({
  datasetId,
  items,
  activeMandateId,
}: {
  datasetId: string;
  items: MandateListItem[];
  activeMandateId?: string | null;
}) {
  const [open, setOpen] = useState(false);
  if (items.length === 0) return null;

  return (
    <section className="rounded-[13px] border border-linen bg-canvas px-4 py-3">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center justify-between text-[13px] font-bold text-forest outline-none focus-visible:ring-2 focus-visible:ring-gold"
      >
        <span>
          Prior mandates
          <span className="ml-2 font-medium text-grey/45">{items.length}</span>
        </span>
        <span aria-hidden className="text-[11px] font-semibold text-aston">
          {open ? "Hide ▴" : "Show ▾"}
        </span>
      </button>
      {open && (
        <ul className="mt-3 divide-y divide-linen">
          {items.map((m) => {
            const isActive = m.mandate_id === activeMandateId;
            return (
              <li key={m.mandate_id} className="flex items-center justify-between gap-3 py-2">
                <div className="min-w-0">
                  <Link
                    href={`/universe/${datasetId}/mandate?mandate=${m.mandate_id}`}
                    className="font-mono text-[11.5px] text-aston outline-none hover:underline focus-visible:ring-2 focus-visible:ring-gold"
                  >
                    {m.mandate_id.slice(0, 8)}
                  </Link>
                  {isActive && (
                    <span className="ml-2 rounded bg-aston/10 px-1.5 py-0.5 text-[10px] font-semibold text-aston">
                      current
                    </span>
                  )}
                  <span className="ml-2 text-[11px] text-grey/50">{fmtCreated(m.created_at)}</span>
                </div>
                <span className="shrink-0 text-[11.5px] text-grey/60">
                  <span className="font-semibold text-aston">{m.n_passed}</span> passed
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
