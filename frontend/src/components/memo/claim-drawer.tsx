"use client";
import { RightDrawer } from "@/components/patterns/right-drawer";
import { cn } from "@/lib/cn";
import { fmtMonth } from "@/lib/format";
import { statusLabel } from "@/lib/memo-format";
import { ClaimStatusPill } from "@/components/memo/claim-chip";
import type {
  BenchmarkEvidence,
  ClaimDetail,
  ClaimRefOut,
  FactEvidence,
  FieldEvidence,
} from "@/lib/api/hooks";

/* The audit drawer: a claim's text + status, then every resolved reference rendered as
 * an evidence card (fact / field / benchmark), then the verifier detail rendered
 * honestly (whatever tokens/tolerances the verifier recorded). The whole point is that
 * the number in the memo is traceable to the underlying fact, on screen, in one click. */

function Window({ window }: { window: (string | null)[] }) {
  const [start, end] = window;
  if (!start && !end) return <span className="text-grey/40">—</span>;
  const fmt = (d: string | null) => (d ? fmtMonth(d.slice(0, 7)) : "?");
  return (
    <span className="font-mono text-[11.5px] text-grey/70">
      {fmt(start)} → {fmt(end)}
    </span>
  );
}

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-1">
      <span className="eyebrow shrink-0">{label}</span>
      <span className="text-right text-[12px] text-grey/85">{children}</span>
    </div>
  );
}

function EvidenceCard({ kind, children }: { kind: string; children: React.ReactNode }) {
  return (
    <div className="rounded-[11px] border border-linen bg-canvas px-3.5 py-3">
      <div className="eyebrow mb-1.5 text-aston">{kind}</div>
      {children}
    </div>
  );
}

function FactCard({ fact }: { fact: FactEvidence }) {
  return (
    <EvidenceCard kind="Computed fact">
      <Field label="Metric">
        <span className="font-mono text-[11.5px] uppercase">{fact.metric}</span>
      </Field>
      <Field label="Value">
        <span className="font-mono tnum text-[13px] font-semibold text-forest">
          {fact.value.toFixed(4)}
        </span>
      </Field>
      <Field label="Window">
        <Window window={fact.window} />
      </Field>
      <Field label="Months">
        <span className="tnum">{fact.n_months}</span>
      </Field>
      {fact.fund_name && <Field label="Fund">{fact.fund_name}</Field>}
      {fact.note && (
        <p className="mt-2 border-t border-linen pt-2 text-[11px] leading-snug text-grey/55">
          {fact.note}
        </p>
      )}
    </EvidenceCard>
  );
}

function FieldCard({ field }: { field: FieldEvidence }) {
  return (
    <EvidenceCard kind="Source field">
      {field.fund_name && <Field label="Fund">{field.fund_name}</Field>}
      {field.field_key && (
        <Field label="Key">
          <span className="font-mono text-[11.5px]">{field.field_key}</span>
        </Field>
      )}
      <Field label="Value">
        <span className="font-semibold text-forest">{field.value ?? "—"}</span>
      </Field>
      {field.source_row != null && (
        <Field label="Source row">
          <span className="tnum">#{field.source_row}</span>
        </Field>
      )}
    </EvidenceCard>
  );
}

function BenchmarkCard({ bench }: { bench: BenchmarkEvidence }) {
  return (
    <EvidenceCard kind="Benchmark">
      <Field label="Series">{bench.series ?? "—"}</Field>
      {bench.source && (
        <Field label="Source">
          <span className="rounded bg-paper px-1.5 py-0.5 font-mono text-[10.5px] uppercase text-grey/70">
            {bench.source}
          </span>
        </Field>
      )}
      {bench.fetched_at && (
        <Field label="Fetched">
          <span className="font-mono text-[11px] text-grey/60">{bench.fetched_at.slice(0, 10)}</span>
        </Field>
      )}
    </EvidenceCard>
  );
}

function RefCard({ claimRef: r }: { claimRef: ClaimRefOut }) {
  if (r.ref_type === "fact" && r.fact) return <FactCard fact={r.fact} />;
  if (r.ref_type === "field" && r.field) return <FieldCard field={r.field} />;
  if (r.ref_type === "benchmark" && r.benchmark) return <BenchmarkCard bench={r.benchmark} />;
  // A reference that didn't resolve to evidence — show it honestly rather than hiding it.
  return (
    <EvidenceCard kind={r.ref_type}>
      <p className="text-[12px] text-grey/50">No evidence resolved for this reference.</p>
    </EvidenceCard>
  );
}

/* One bound numeric token from the verifier (`numbers[]`): the literal token as it
 * appears in the prose, whether it landed within stated-precision tolerance, and which
 * resolved reference (if any) it matched. Rendered as a tinted chip + a tolerance line
 * so the "traceable to the fact" comparison is legible, not a raw JSON blob (R6-F4). */
interface VerifierNumber {
  token: string;
  within_tol: boolean;
  matched_ref_idx: number | null;
}

function isVerifierNumber(v: unknown): v is VerifierNumber {
  return (
    typeof v === "object" &&
    v !== null &&
    typeof (v as { token?: unknown }).token === "string" &&
    typeof (v as { within_tol?: unknown }).within_tol === "boolean"
  );
}

function NumberRow({ num }: { num: VerifierNumber }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 rounded-[9px] border border-linen bg-paper/40 px-2.5 py-2">
      <span
        className={cn(
          "rounded-md px-1.5 py-0.5 font-mono tnum text-[11.5px] font-semibold",
          num.within_tol ? "bg-aston/10 text-aston" : "bg-clay/12 text-clay",
        )}
      >
        {num.token}
      </span>
      <span className="flex items-center gap-2 text-[11px]">
        <span className={cn("font-medium", num.within_tol ? "text-aston" : "text-clay")}>
          {num.within_tol ? "within tolerance" : "outside tolerance"}
        </span>
        <span className="text-grey/45">
          {num.matched_ref_idx != null ? `matched evidence #${num.matched_ref_idx + 1}` : "no match"}
        </span>
      </span>
    </div>
  );
}

/**
 * Render the verifier_detail human-readably: the verifier's `reason`, then each bound
 * numeric token (`numbers[]`) as a tinted chip with its tolerance/match outcome. Unknown
 * keys degrade to clean labeled rows (pretty-printing arrays/objects rather than dumping a
 * raw JSON string), so a future verifier shape still reads cleanly. (R6-F4)
 */
function VerifierDetail({ detail }: { detail: Record<string, unknown> | null }) {
  if (!detail || Object.keys(detail).length === 0) {
    return <p className="text-[12px] text-grey/45">No verifier detail recorded for this claim.</p>;
  }
  const { reason, numbers, ...rest } = detail as {
    reason?: unknown;
    numbers?: unknown;
    [key: string]: unknown;
  };
  const nums = Array.isArray(numbers) ? numbers.filter(isVerifierNumber) : [];
  const restEntries = Object.entries(rest);

  return (
    <div className="space-y-2.5">
      {typeof reason === "string" && reason !== "" && (
        <p className="text-[12px] leading-snug text-grey/75">{reason}</p>
      )}

      {nums.length > 0 && (
        <div>
          <div className="eyebrow mb-1.5 text-grey/50">
            Bound number{nums.length > 1 ? "s" : ""}
          </div>
          <div className="space-y-1.5">
            {nums.map((num, i) => (
              <NumberRow key={i} num={num} />
            ))}
          </div>
        </div>
      )}

      {/* `numbers: []` on a non-numeric claim — say so instead of showing nothing. */}
      {Array.isArray(numbers) && nums.length === 0 && (
        <p className="text-[11.5px] text-grey/45">No numeric tokens to verify.</p>
      )}

      {/* Any other recorded keys — render cleanly rather than as a raw JSON blob. */}
      {restEntries.length > 0 && (
        <dl className="space-y-1 border-t border-linen pt-2">
          {restEntries.map(([k, v]) => (
            <div key={k} className="flex items-baseline justify-between gap-3">
              <dt className="eyebrow shrink-0">{k.replace(/_/g, " ")}</dt>
              <dd className="text-right font-mono text-[11.5px] text-grey/80">
                {typeof v === "object" && v !== null ? JSON.stringify(v) : String(v)}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

export function ClaimDrawer({
  claim,
  marker,
  open,
  onOpenChange,
}: {
  claim: ClaimDetail | null;
  marker: number | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const refs = claim?.refs ?? [];
  return (
    <RightDrawer
      open={open}
      onOpenChange={onOpenChange}
      title={marker != null ? `Claim ${marker}` : "Claim"}
      description="Resolved evidence for the selected memo claim."
    >
      {claim ? (
        <div className="space-y-4">
          <div>
            <div className="mb-2">
              <ClaimStatusPill status={claim.status} />
            </div>
            <p className="text-[13px] leading-relaxed text-forest">“{claim.claim_text}”</p>
            {(claim.status === "mismatch" || claim.status === "unverified") && (
              <p className="mt-2 rounded-[8px] border border-clay/30 bg-clay/[0.06] px-2.5 py-1.5 text-[11.5px] text-clay">
                {claim.status === "mismatch"
                  ? "The stated number does not match the computed fact within tolerance — left visible by design."
                  : "No fact could be bound to verify this number — flagged rather than silently accepted."}
              </p>
            )}
          </div>

          <div>
            <div className="eyebrow mb-2">
              Evidence{refs.length > 0 ? ` · ${refs.length}` : ""}
            </div>
            {refs.length > 0 ? (
              <div className="space-y-2.5">
                {refs.map((r, i) => (
                  <RefCard key={i} claimRef={r} />
                ))}
              </div>
            ) : (
              <p className="text-[12px] text-grey/45">
                No references — this claim isn’t bound to underlying data ({statusLabel(claim.status)}).
              </p>
            )}
          </div>

          <div className="border-t border-linen pt-3">
            <div className="eyebrow mb-2">Verifier detail</div>
            <VerifierDetail detail={claim.verifier_detail} />
          </div>
        </div>
      ) : (
        <p className="text-[12px] text-grey/45">Select a claim to see its evidence.</p>
      )}
    </RightDrawer>
  );
}
