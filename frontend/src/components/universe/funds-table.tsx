"use client";
import { cn } from "@/lib/cn";
import { fmtUsdCompact } from "@/lib/format";
import { fmtFees, fmtLiquidity } from "@/lib/universe-format";
import { useDatasetFunds } from "@/lib/api/hooks";

function Card({ children }: { children: React.ReactNode }) {
  return <div className="rounded-[13px] border border-linen bg-canvas px-4 py-3.5">{children}</div>;
}

function CardTitle({ children, right }: { children: React.ReactNode; right?: React.ReactNode }) {
  return (
    <h3 className="mb-3 flex items-center text-[13px] font-bold text-forest">
      {children}
      {right && <span className="ml-auto text-[10.5px] font-medium text-grey/55">{right}</span>}
    </h3>
  );
}

/**
 * Persisted funds for a validated/blocked dataset. `enabled` gates the fetch so
 * the query stays idle while the dataset is still mid-pipeline.
 */
export function FundsTable({ datasetId, enabled }: { datasetId: string; enabled: boolean }) {
  const { data, isLoading, error } = useDatasetFunds(datasetId, enabled);

  // Don't render the section at all until it's relevant.
  if (!enabled) return null;

  const funds = data?.items ?? [];

  return (
    <Card>
      <CardTitle right={funds.length > 0 ? `${funds.length} ${funds.length === 1 ? "fund" : "funds"}` : undefined}>
        Funds
      </CardTitle>

      {isLoading && <p className="text-[12px] text-grey/50">Loading funds…</p>}

      {error && !isLoading && (
        <p className="text-[12px] text-clay">
          Couldn’t load funds. {error instanceof Error ? error.message : "Please try again."}
        </p>
      )}

      {!isLoading && !error && funds.length === 0 && (
        <p className="text-[12px] text-grey/45">No funds persisted.</p>
      )}

      {!isLoading && !error && funds.length > 0 && (
        <div className="overflow-hidden rounded-[10px] border border-linen">
          <table className="w-full border-collapse">
            <thead>
              <tr>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Name</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Strategy</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-right font-semibold">Months</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-right font-semibold">AUM</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-right font-semibold">Fees</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Liquidity</th>
              </tr>
            </thead>
            <tbody>
              {funds.map((f) => (
                <tr key={f.id} className="transition-colors hover:bg-paper/60">
                  <td className="border-b border-linen px-3 py-2 font-serif text-[12.5px] font-medium text-forest">
                    {f.name}
                  </td>
                  <td className="border-b border-linen px-3 py-2 text-[12px] text-grey/70">{f.strategy ?? "—"}</td>
                  <td
                    className={cn(
                      "border-b border-linen px-3 py-2 text-right font-mono text-[11.5px] tnum",
                      f.n_months < 12 ? "text-clay" : "text-grey/70",
                    )}
                    title={f.n_months < 12 ? "short track record" : undefined}
                  >
                    {f.n_months}
                    {f.n_months < 12 && <span aria-hidden>*</span>}
                  </td>
                  <td className="border-b border-linen px-3 py-2 text-right font-mono text-[11.5px] tnum text-grey/70">
                    {fmtUsdCompact(f.aum_musd === null ? null : f.aum_musd * 1e6)}
                  </td>
                  <td className="border-b border-linen px-3 py-2 text-right font-mono text-[11.5px] tnum text-grey/70">
                    {fmtFees(f.fee_terms)}
                  </td>
                  <td className="border-b border-linen px-3 py-2 text-[11.5px] text-grey/65">
                    {fmtLiquidity(f.liquidity_terms)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
