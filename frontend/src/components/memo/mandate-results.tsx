"use client";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { fmtMetric } from "@/lib/dashboard-format";
import type {
  KeyMetrics,
  RedFlagOut,
  ScreeningResult,
} from "@/lib/api/hooks";

/* Mandate results: the pass/fail matrix (each fund row expandable to its failed-filter
 * reasons + the effective-liquidity explanation VERBATIM) and the shortlist (rank, name,
 * 0–100 gold score bar, score contributions, red-flag chips, key metrics). */

const BUCKET_LABEL: Record<string, string> = {
  liquid_week: "Liquid · week",
  liquid_quarter: "Liquid · quarter",
  semi_liquid: "Semi-liquid",
  illiquid: "Illiquid",
};

function bucketLabel(b: string): string {
  return BUCKET_LABEL[b] ?? b;
}

/* ── Pass/fail matrix ──────────────────────────────────────────── */

function PassChip({ passed }: { passed: boolean }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-[11px] font-semibold",
        passed ? "bg-aston/10 text-aston" : "bg-clay/12 text-clay",
      )}
    >
      <span className={cn("h-1.5 w-1.5 rounded-full", passed ? "bg-aston" : "bg-clay")} />
      {passed ? "Pass" : "Fail"}
    </span>
  );
}

function ResultRow({ r }: { r: ScreeningResult }) {
  const [open, setOpen] = useState(false);
  const hasDetail = r.failed_filters.length > 0 || !!r.effective_liquidity.explanation;
  return (
    <>
      <tr
        className={cn(hasDetail && "cursor-pointer", !r.passed && "bg-clay/[0.04]")}
        onClick={hasDetail ? () => setOpen((o) => !o) : undefined}
      >
        <td className="border-b border-linen px-3 py-2 align-top">
          <PassChip passed={r.passed} />
        </td>
        <td className="border-b border-linen px-3 py-2 align-top text-[12.5px] font-medium text-forest">
          {r.name}
          {r.strategy && <span className="ml-2 text-[11px] font-normal text-grey/50">{r.strategy}</span>}
        </td>
        <td className="border-b border-linen px-3 py-2 align-top text-[11.5px] text-grey/65">
          {bucketLabel(r.effective_liquidity.bucket)}
          <span className="ml-1.5 font-mono text-[11px] text-grey/45">{r.effective_liquidity.days}d</span>
        </td>
        <td className="border-b border-linen px-3 py-2 align-top text-right">
          {hasDetail ? (
            <span
              aria-hidden
              className="text-[11px] font-semibold text-aston"
            >
              {open ? "Hide ▴" : "Why ▾"}
            </span>
          ) : (
            <span className="text-[11px] text-grey/35">—</span>
          )}
        </td>
      </tr>
      {open && hasDetail && (
        <tr>
          <td colSpan={4} className="border-b border-linen bg-paper/40 px-3 py-3">
            {r.failed_filters.length > 0 && (
              <div className="mb-2.5">
                <div className="eyebrow mb-1.5 text-clay">Failed filters</div>
                <ul className="space-y-1.5">
                  {r.failed_filters.map((f, i) => (
                    <li key={i} className="flex gap-2 text-[12px]">
                      <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-clay" aria-hidden />
                      <span>
                        <span className="font-semibold text-clay">{f.rule}</span>
                        <span className="text-grey/75"> — {f.detail}</span>
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div>
              <div className="eyebrow mb-1">Effective liquidity</div>
              {/* Explanation rendered VERBATIM — the gate-fund story must read clearly. */}
              <p className="text-[12px] leading-relaxed text-grey/80">
                {r.effective_liquidity.explanation}
              </p>
            </div>
          </td>
        </tr>
      )}
    </>
  );
}

export function PassFailMatrix({ results }: { results: ScreeningResult[] }) {
  const nPass = results.filter((r) => r.passed).length;
  return (
    <section className="rounded-[13px] border border-linen bg-canvas">
      <div className="flex items-center justify-between border-b border-linen px-4 py-3">
        <h3 className="text-[13px] font-bold text-forest">Pass / fail matrix</h3>
        <span className="text-[11.5px] text-grey/55">
          <span className="font-semibold text-aston">{nPass}</span> of {results.length} pass
        </span>
      </div>
      {results.length === 0 ? (
        <p className="px-4 py-6 text-center text-[12.5px] text-grey/50">No funds in this dataset.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full border-collapse">
            <thead>
              <tr>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Result</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Fund</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-left font-semibold">Liquidity</th>
                <th className="eyebrow border-b border-aston/70 px-3 py-2 text-right font-semibold">Reasons</th>
              </tr>
            </thead>
            <tbody>
              {results.map((r) => (
                <ResultRow key={r.fund_id} r={r} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

/* ── Shortlist ─────────────────────────────────────────────────── */

function ScoreBar({ score }: { score: number }) {
  const pct = Math.max(0, Math.min(100, score));
  return (
    <div className="flex items-center gap-2">
      <div className="h-2 w-28 overflow-hidden rounded-full bg-linen">
        <div className="h-full rounded-full bg-gold" style={{ width: `${pct}%` }} />
      </div>
      <span className="font-mono tnum text-[12px] font-semibold text-golddk">{score.toFixed(1)}</span>
    </div>
  );
}

function Contributions({ contributions }: { contributions: Record<string, number> }) {
  const entries = Object.entries(contributions).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
  if (entries.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1">
      {entries.map(([metric, v]) => (
        <span
          key={metric}
          title={`${metric}: ${v >= 0 ? "+" : ""}${v.toFixed(3)}`}
          className={cn(
            "rounded px-1.5 py-0.5 font-mono text-[10px]",
            v >= 0 ? "bg-aston/10 text-aston" : "bg-clay/10 text-clay",
          )}
        >
          {metric} {v >= 0 ? "+" : ""}
          {v.toFixed(2)}
        </span>
      ))}
    </div>
  );
}

function RedFlags({ flags }: { flags: RedFlagOut[] }) {
  if (flags.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1">
      {flags.map((f, i) => (
        <span
          key={i}
          title={`${f.detail} (−${f.deduction})`}
          className="rounded-md bg-clay/10 px-1.5 py-0.5 text-[10.5px] font-semibold text-clay"
        >
          {f.kind.replace(/_/g, " ")} −{f.deduction}
        </span>
      ))}
    </div>
  );
}

function MetricCell({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="eyebrow">{label}</div>
      <div className="font-mono tnum text-[12.5px] text-forest">{value}</div>
    </div>
  );
}

function KeyMetricsRow({ m }: { m: KeyMetrics }) {
  // Route through the shared Option-B formatter (keyed on the raw backend metric
  // keys) so the shortlist and the dashboard print these at the same precision.
  return (
    <div className="mt-2.5 grid grid-cols-4 gap-3">
      <MetricCell label="CAGR" value={fmtMetric("annualized_return", m.cagr)} />
      <MetricCell label="Vol" value={fmtMetric("annualized_vol", m.vol)} />
      <MetricCell label="Sharpe" value={fmtMetric("sharpe", m.sharpe)} />
      <MetricCell label="MaxDD" value={fmtMetric("max_drawdown", m.maxdd)} />
    </div>
  );
}

export function Shortlist({ results }: { results: ScreeningResult[] }) {
  const shortlisted = results
    .filter((r) => r.passed && r.rank != null)
    .sort((a, b) => (a.rank ?? 0) - (b.rank ?? 0));

  return (
    <section className="rounded-[13px] border border-linen bg-canvas">
      <div className="flex items-center justify-between border-b border-linen px-4 py-3">
        <h3 className="text-[13px] font-bold text-forest">Shortlist</h3>
        <span className="text-[11.5px] text-grey/55">{shortlisted.length} ranked</span>
      </div>
      {shortlisted.length === 0 ? (
        <p className="px-4 py-6 text-center text-[12.5px] text-grey/50">
          No funds passed the mandate constraints.
        </p>
      ) : (
        <ul className="divide-y divide-linen">
          {shortlisted.map((r) => (
            <li key={r.fund_id} className="px-4 py-3">
              <div className="flex items-start gap-3">
                <span className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-forest font-mono text-[12px] font-bold text-canvas">
                  {r.rank}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[13.5px] font-semibold text-forest">
                      {r.name}
                      {r.strategy && (
                        <span className="ml-2 text-[11px] font-normal text-grey/50">{r.strategy}</span>
                      )}
                    </span>
                    <ScoreBar score={r.score} />
                  </div>
                  <Contributions contributions={r.score_contributions} />
                  <RedFlags flags={r.red_flags} />
                  <KeyMetricsRow m={r.key_metrics} />
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
