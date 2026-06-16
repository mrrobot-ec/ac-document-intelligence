"use client";
import Link from "next/link";
import { StatusChip } from "@/components/patterns/status-chip";
import { SourceChip } from "@/components/universe/source-chip";
import { datasetDisplayName, fmtCreated } from "@/lib/universe-format";
import type { DatasetSummary } from "@/lib/api/hooks";

export function DatasetTable({ datasets }: { datasets: DatasetSummary[] }) {
  return (
    <div className="overflow-hidden rounded-[12px] border border-linen bg-canvas">
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Name</th>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Source</th>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-left font-semibold">Status</th>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-right font-semibold">Funds</th>
            <th className="eyebrow border-b border-aston/70 px-4 py-2.5 text-right font-semibold">Created</th>
          </tr>
        </thead>
        <tbody>
          {datasets.map((d) => (
            <tr key={d.id} className="group transition-colors hover:bg-paper/60">
              <td className="border-b border-linen px-4 py-2.5">
                <Link
                  href={`/universe/${d.id}`}
                  className="block font-serif text-[12.5px] font-medium text-forest outline-none focus-visible:underline"
                >
                  {datasetDisplayName(d.name)}
                </Link>
              </td>
              <td className="border-b border-linen px-4 py-2.5">
                <SourceChip source={d.source} />
              </td>
              <td className="border-b border-linen px-4 py-2.5">
                <StatusChip status={d.status} />
              </td>
              <td className="border-b border-linen px-4 py-2.5 text-right font-mono text-[11.5px] tnum text-grey/70">
                {d.n_funds}
              </td>
              <td className="border-b border-linen px-4 py-2.5 text-right text-[11.5px] tnum text-grey/55">
                {fmtCreated(d.created_at)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
