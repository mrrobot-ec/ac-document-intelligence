"use client";
import { useMemo } from "react";
import { cn } from "@/lib/cn";
import { useEvalsOverview, type EvalRunSummary } from "@/lib/api/hooks";

/* ── score reading (scores is `object | null` — narrow, no `any`) ── */

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** Read a numeric score key from a loosely-typed scores bag. */
function score(scores: EvalRunSummary["scores"], key: string): number | null {
  if (!isRecord(scores)) return null;
  const v = scores[key];
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function pct(x: number | null, dp = 1): string {
  return x == null ? "—" : `${(x * 100).toFixed(dp)}%`;
}

/* ── derived per-run view model ──────────────────────────────────── */

interface RunVM {
  id: string;
  model: string;
  fieldAccuracy: number | null;
  quoteVerified: number | null;
  hallucinationRate: number | null;
  ytdChecks: number | null;
  passed: number;
  failed: number;
  total: number;
}

function toVM(run: EvalRunSummary): RunVM {
  return {
    id: run.id,
    model: run.model,
    fieldAccuracy: score(run.scores, "field_accuracy"),
    quoteVerified: score(run.scores, "quote_verified"),
    hallucinationRate: score(run.scores, "hallucination_rate"),
    ytdChecks: score(run.scores, "ytd_checks_passed"),
    passed: run.results.passed,
    failed: run.results.failed,
    total: run.results.total,
  };
}

/* ── accuracy colour bands ───────────────────────────────────────── */

function accClass(x: number | null): string {
  if (x == null) return "text-grey/50";
  if (x >= 0.95) return "text-aston";
  if (x >= 0.9) return "text-golddk";
  return "text-clay";
}

function hallClass(x: number | null): string {
  if (x == null) return "text-grey/50";
  if (x <= 0.01) return "text-aston";
  if (x <= 0.03) return "text-golddk";
  return "text-clay";
}

/* ── tab ─────────────────────────────────────────────────────────── */

export function EvalsTab() {
  const { data, isLoading, error } = useEvalsOverview();

  const runs: RunVM[] = useMemo(() => (data?.eval_runs ?? []).map(toVM), [data]);

  // Selected model = highest field accuracy (fall back to most passes).
  const selectedId = useMemo(() => {
    if (runs.length === 0) return null;
    const ranked = [...runs].sort((a, b) => {
      const fa = a.fieldAccuracy ?? -1;
      const fb = b.fieldAccuracy ?? -1;
      if (fb !== fa) return fb - fa;
      return b.passed - a.passed;
    });
    return ranked[0].id;
  }, [runs]);

  const selected = runs.find((r) => r.id === selectedId) ?? null;
  const suite = data?.eval_runs[0]?.suite ?? "golden";

  if (error) {
    return (
      <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
        Couldn’t load evals. {error instanceof Error ? error.message : "Please try again."}
      </div>
    );
  }
  if (isLoading) {
    return <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading evals…</div>;
  }
  if (runs.length === 0) {
    return (
      <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
        <div className="font-serif text-[18px] text-forest">No eval runs yet</div>
        <p className="mt-1.5 max-w-sm text-[13px] text-grey/55">
          Run the extraction suite against the golden set to compare models and gate prompt changes.
        </p>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3.5">
      {/* golden-set summary (selected run) */}
      <div className="rounded-[13px] border border-linen bg-canvas px-4 py-3.5">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
          <h3 className="text-[14px] font-bold text-forest">Model comparison — extraction on the {suite} set</h3>
          <span className="text-[11px] text-grey/55">scored against hand-labeled truth · field-level pass rate</span>
        </div>

        {selected && (
          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <GoldenStat label="Field accuracy" value={pct(selected.fieldAccuracy)} tone="pos" />
            <GoldenStat label="Quote-verified" value={pct(selected.quoteVerified)} />
            <GoldenStat label="Hallucination rate" value={pct(selected.hallucinationRate, 1)} tone={selected.hallucinationRate != null && selected.hallucinationRate <= 0.01 ? "pos" : "none"} />
            <GoldenStat label="YTD checks" value={pct(selected.ytdChecks)} />
          </div>
        )}
      </div>

      {/* model-comparison table */}
      <div className="overflow-hidden rounded-[13px] border border-linen bg-canvas">
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b border-linen">
              <Th className="text-left">Model</Th>
              <Th>Field accuracy</Th>
              <Th>Quote-verified</Th>
              <Th>Hallucinations</Th>
              <Th>YTD checks</Th>
              <Th>Pass / fail</Th>
              <Th className="text-left" />
            </tr>
          </thead>
          <tbody>
            {runs.map((r) => {
              const isSel = r.id === selectedId;
              return (
                <tr key={r.id} className={cn("border-b border-[#f4f2ea] last:border-b-0", isSel && "bg-[#fbf7ec]")}>
                  <td
                    className={cn(
                      "px-3.5 py-3 text-left text-[13px] font-bold text-forest",
                      isSel && "shadow-[inset_3px_0_0_var(--color-gold)]",
                    )}
                  >
                    {r.model}
                  </td>
                  <Td className={cn("font-bold", accClass(r.fieldAccuracy))}>{pct(r.fieldAccuracy)}</Td>
                  <Td>{pct(r.quoteVerified)}</Td>
                  <Td className={hallClass(r.hallucinationRate)}>{pct(r.hallucinationRate, 1)}</Td>
                  <Td>{pct(r.ytdChecks)}</Td>
                  <Td>
                    <span className="text-aston">{r.passed}</span>
                    <span className="text-grey/40"> / </span>
                    <span className={r.failed > 0 ? "text-clay" : "text-grey/40"}>{r.failed}</span>
                  </Td>
                  <td className="px-3.5 py-3 text-left">
                    {isSel ? (
                      <span className="rounded-[7px] bg-gold px-2.5 py-1 text-[9.5px] font-bold uppercase tracking-wide text-forest">
                        ✓ Selected
                      </span>
                    ) : (
                      <span className="text-[11px] text-grey/45">{rationale(r, selected)}</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {/* decision note */}
      {selected && (
        <div className="rounded-[10px] border border-[#dcebdd] border-l-[3px] border-l-aston bg-[#f6faf6] px-4 py-3 text-[12.5px] leading-relaxed text-[#5d6b5f]">
          <b className="text-aston">Decision:</b> {selected.model} selected for extraction — highest field accuracy
          {selected.fieldAccuracy != null ? ` (${pct(selected.fieldAccuracy)})` : ""} at acceptable cost. The returns grid
          (borderless tables, parenthetical negatives) is where the smaller models slip; the cheaper variants stay as
          classifiers. The suite re-runs on every prompt change to gate regressions.
        </div>
      )}
    </div>
  );
}

/* ── rationale for non-selected rows (cost/accuracy trade-off) ───── */

function rationale(r: RunVM, selected: RunVM | null): string {
  if (!selected || selected.fieldAccuracy == null || r.fieldAccuracy == null) return "alternate";
  const gap = (selected.fieldAccuracy - r.fieldAccuracy) * 100;
  if (gap <= 0) return "alternate";
  return `−${gap.toFixed(1)} pts accuracy`;
}

/* ── small presentational bits ───────────────────────────────────── */

function GoldenStat({ label, value, tone = "none" }: { label: string; value: string; tone?: "pos" | "none" }) {
  return (
    <div className="rounded-[10px] border border-linen bg-paper/50 px-3 py-2.5">
      <div className="eyebrow mb-1 text-grey/45">{label}</div>
      <div className={cn("font-mono text-[20px] font-semibold tnum", tone === "pos" ? "text-aston" : "text-forest")}>{value}</div>
    </div>
  );
}

function Th({ children, className }: { children?: React.ReactNode; className?: string }) {
  return (
    <th
      className={cn(
        "px-3.5 py-2.5 text-right text-[9px] font-bold uppercase tracking-wide text-grey/55",
        className,
      )}
    >
      {children}
    </th>
  );
}

function Td({ children, className }: { children: React.ReactNode; className?: string }) {
  return <td className={cn("px-3.5 py-3 text-right font-mono text-[13px] tnum text-grey/85", className)}>{children}</td>;
}
