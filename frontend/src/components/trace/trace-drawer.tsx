"use client";
import { cn } from "@/lib/cn";
import { useTrace, type LlmCallOut, type SpanNode } from "@/lib/api/hooks";
import { RightDrawer } from "@/components/patterns/right-drawer";

/* ── loose-attr guards (attrs is `object | null` — narrow without `any`) ── */

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

function asString(v: unknown): string | null {
  return typeof v === "string" ? v : null;
}

function asNumber(v: unknown): number | null {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

/** Pull the SQL text out of an attrs bag, if present. */
function attrSql(attrs: SpanNode["attrs"]): string | null {
  if (!isRecord(attrs)) return null;
  return asString(attrs.sql);
}

/** Pull a row count out of an attrs bag (rows / row_count / rowcount). */
function attrRows(attrs: SpanNode["attrs"]): number | null {
  if (!isRecord(attrs)) return null;
  for (const k of ["rows", "row_count", "rowcount", "n_rows"]) {
    const n = asNumber(attrs[k]);
    if (n !== null) return n;
  }
  return null;
}

/**
 * Remaining attrs worth showing as key→value chips — everything except the keys
 * we render specially (sql / rows) and any nested objects.
 */
function attrPairs(attrs: SpanNode["attrs"]): [string, string][] {
  if (!isRecord(attrs)) return [];
  const skip = new Set(["sql", "rows", "row_count", "rowcount", "n_rows"]);
  const out: [string, string][] = [];
  for (const [k, v] of Object.entries(attrs)) {
    if (skip.has(k)) continue;
    if (typeof v === "string") out.push([k, v]);
    else if (typeof v === "number" || typeof v === "boolean") out.push([k, String(v)]);
  }
  return out;
}

/* ── formatting ──────────────────────────────────────────────────── */

function fmtMs(ms: number | null | undefined): string {
  if (ms == null || Number.isNaN(ms)) return "—";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(ms < 10_000 ? 2 : 1)}s`;
}

function fmtUsd4(x: number | null | undefined): string {
  if (x == null || Number.isNaN(x)) return "—";
  return `$${x.toFixed(4)}`;
}

function fmtTokens(n: number | null | undefined): string {
  if (n == null || Number.isNaN(n)) return "0";
  return n.toLocaleString("en-US");
}

/* ── status pill ─────────────────────────────────────────────────── */

function statusTone(status: string): string {
  const s = status.toLowerCase();
  if (s === "ok" || s === "success" || s === "completed" || s === "verified") return "bg-aston/30 text-lime";
  if (s === "error" || s === "failed") return "bg-clay/30 text-[#f0a58e]";
  if (s === "running" || s === "pending") return "bg-gold/20 text-gold";
  return "bg-white/10 text-linen/80";
}

function StatusPill({ status }: { status: string }) {
  return (
    <span className={cn("rounded-[6px] px-2 py-0.5 font-mono text-[10px] font-semibold uppercase tracking-wide", statusTone(status))}>
      {status}
    </span>
  );
}

/* ── guardrail badges (shown on SQL spans) ───────────────────────── */

const GUARDRAILS = ["SELECT-only", "read-only role", "statement_timeout"] as const;

function GuardrailBadges() {
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {GUARDRAILS.map((g) => (
        <span
          key={g}
          className="inline-flex items-center gap-1 rounded-[5px] border border-aston/40 bg-aston/20 px-1.5 py-0.5 font-mono text-[9px] font-semibold text-lime"
        >
          <span aria-hidden>✓</span>
          {g}
        </span>
      ))}
    </div>
  );
}

/* ── one LLM call row ────────────────────────────────────────────── */

function LlmRow({ call }: { call: LlmCallOut }) {
  return (
    <div className="rounded-[8px] border border-white/10 bg-white/[0.03] px-3 py-2">
      <div className="flex items-center gap-2">
        <span className="truncate font-mono text-[11px] font-semibold text-linen">{call.model ?? "model"}</span>
        <span className="truncate text-[10.5px] text-linen/55">{call.purpose}</span>
        {call.status && call.status.toLowerCase() !== "ok" && (
          <span className="shrink-0">
            <StatusPill status={call.status} />
          </span>
        )}
        <span className="ml-auto shrink-0 font-mono text-[11px] font-semibold text-gold tnum">{fmtUsd4(call.cost_usd)}</span>
      </div>
      <div className="mt-1 flex items-center gap-3 font-mono text-[10px] text-linen/50 tnum">
        <span>
          {fmtTokens(call.input_tokens)} in / {fmtTokens(call.output_tokens)} out
          {call.cached_tokens ? ` · ${fmtTokens(call.cached_tokens)} cached` : ""}
        </span>
        <span className="ml-auto">{fmtMs(call.latency_ms)}</span>
      </div>
      {call.error && <div className="mt-1 font-mono text-[10px] text-[#f0a58e]">{call.error}</div>}
    </div>
  );
}

/* ── recursive span row ──────────────────────────────────────────── */

function SpanRow({ span, depth }: { span: SpanNode; depth: number }) {
  const sql = attrSql(span.attrs);
  const rows = attrRows(span.attrs);
  const pairs = attrPairs(span.attrs);

  return (
    <div style={{ marginLeft: depth > 0 ? 12 : 0 }} className={cn(depth > 0 && "border-l border-white/10 pl-3")}>
      <div className="py-1.5">
        <div className="flex items-center gap-2">
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-gold/70" aria-hidden />
          <span className="truncate font-mono text-[11.5px] font-semibold text-linen">{span.name}</span>
          {rows != null && (
            <span className="shrink-0 rounded-[5px] bg-white/10 px-1.5 py-0.5 font-mono text-[9.5px] text-linen/70 tnum">
              {rows.toLocaleString("en-US")} rows
            </span>
          )}
          <span className="ml-auto shrink-0 font-mono text-[10.5px] text-linen/50 tnum">{fmtMs(span.duration_ms)}</span>
        </div>

        {/* SQL block + guardrails */}
        {sql && (
          <div className="mt-1.5">
            <pre className="overflow-x-auto whitespace-pre-wrap break-words rounded-[8px] border border-white/10 bg-black/25 px-3 py-2 font-mono text-[10.5px] leading-relaxed text-lime/90">
              {sql.trim()}
            </pre>
            <GuardrailBadges />
          </div>
        )}

        {/* remaining attrs */}
        {pairs.length > 0 && (
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {pairs.map(([k, v]) => (
              <span key={k} className="rounded-[5px] bg-white/[0.06] px-1.5 py-0.5 font-mono text-[9.5px] text-linen/55">
                <span className="text-linen/40">{k}</span> {v}
              </span>
            ))}
          </div>
        )}

        {/* llm calls attached to this span */}
        {span.llm_calls.length > 0 && (
          <div className="mt-2 flex flex-col gap-1.5">
            {span.llm_calls.map((c) => (
              <LlmRow key={c.id} call={c} />
            ))}
          </div>
        )}
      </div>

      {/* children */}
      {span.children.length > 0 && (
        <div>
          {span.children.map((child) => (
            <SpanRow key={child.id} span={child} depth={depth + 1} />
          ))}
        </div>
      )}
    </div>
  );
}

/* ── section heading ─────────────────────────────────────────────── */

function SectionLabel({ children }: { children: React.ReactNode }) {
  return <div className="eyebrow mb-2 text-linen/45">{children}</div>;
}

/* ── drawer body ─────────────────────────────────────────────────── */

function TraceBody({ traceId }: { traceId: string }) {
  const { data, isLoading, error } = useTrace(traceId);

  if (isLoading) {
    return <div className="text-[12.5px] text-linen/55">Loading trace…</div>;
  }
  if (error || !data) {
    return (
      <div className="rounded-[10px] border border-clay/40 bg-clay/[0.12] px-4 py-3 text-[12.5px] text-[#f0a58e]">
        Couldn’t load this trace. {error instanceof Error ? error.message : "Please try again."}
      </div>
    );
  }

  const { trace, spans, llm_calls } = data;

  // Cost footer: aggregate across every llm call in the trace (flat list is the
  // authoritative roll-up the backend returns alongside the tree).
  const totalCost = llm_calls.reduce((acc, c) => acc + (c.cost_usd ?? 0), 0);
  const totalIn = llm_calls.reduce((acc, c) => acc + (c.input_tokens ?? 0), 0);
  const totalOut = llm_calls.reduce((acc, c) => acc + (c.output_tokens ?? 0), 0);
  const totalLatency = llm_calls.reduce((acc, c) => acc + (c.latency_ms ?? 0), 0);
  const turns = llm_calls.length;

  return (
    <div className="flex flex-col gap-4">
      {/* header: kind + status */}
      <div className="rounded-[11px] border border-white/10 bg-white/[0.04] px-4 py-3">
        <div className="flex items-center gap-2">
          <span className="font-mono text-[11px] font-semibold uppercase tracking-wide text-gold">{trace.kind}</span>
          <span className="ml-auto">
            <StatusPill status={trace.status} />
          </span>
        </div>
        {trace.ref_id && <div className="mt-1 truncate font-mono text-[10px] text-linen/40">ref {trace.ref_id}</div>}
      </div>

      {/* span tree */}
      <div>
        <SectionLabel>Execution</SectionLabel>
        {spans.length > 0 ? (
          <div className="rounded-[11px] border border-white/10 bg-white/[0.02] px-3 py-2">
            {spans.map((s) => (
              <SpanRow key={s.id} span={s} depth={0} />
            ))}
          </div>
        ) : (
          <div className="rounded-[10px] border border-dashed border-white/15 px-4 py-3 text-[12px] text-linen/45">
            No spans recorded for this trace.
          </div>
        )}
      </div>

      {/* flat llm calls — only those not already nested under a span */}
      {(() => {
        const nested = new Set<number>();
        const walk = (nodes: SpanNode[]) => {
          for (const n of nodes) {
            for (const c of n.llm_calls) nested.add(c.id);
            walk(n.children);
          }
        };
        walk(spans);
        const orphans = llm_calls.filter((c) => !nested.has(c.id));
        if (orphans.length === 0) return null;
        return (
          <div>
            <SectionLabel>Model calls</SectionLabel>
            <div className="flex flex-col gap-1.5">
              {orphans.map((c) => (
                <LlmRow key={c.id} call={c} />
              ))}
            </div>
          </div>
        );
      })()}

      {/* cost footer */}
      <div className="rounded-[11px] border border-gold/25 bg-gold/[0.08] px-4 py-3">
        <SectionLabel>Trace cost</SectionLabel>
        <div className="grid grid-cols-2 gap-y-2 gap-x-4">
          <Stat label="Total cost" value={fmtUsd4(totalCost)} gold />
          <Stat label="Turns" value={String(turns)} />
          <Stat label="Tokens" value={`${fmtTokens(totalIn)} / ${fmtTokens(totalOut)}`} />
          <Stat label="Latency" value={fmtMs(totalLatency)} />
        </div>
      </div>
    </div>
  );
}

function Stat({ label, value, gold }: { label: string; value: string; gold?: boolean }) {
  return (
    <div>
      <div className="text-[10px] uppercase tracking-wide text-linen/40">{label}</div>
      <div className={cn("mt-0.5 font-mono text-[14px] font-semibold tnum", gold ? "text-gold" : "text-linen")}>{value}</div>
    </div>
  );
}

/* ── public component ────────────────────────────────────────────── */

export function TraceDrawer({
  traceId,
  open,
  onOpenChange,
}: {
  traceId?: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <RightDrawer open={open} onOpenChange={onOpenChange} title="How I got this" tone="dark">
      {open && traceId ? (
        <TraceBody traceId={traceId} />
      ) : (
        <div className="text-[12.5px] text-linen/50">No trace selected.</div>
      )}
    </RightDrawer>
  );
}
