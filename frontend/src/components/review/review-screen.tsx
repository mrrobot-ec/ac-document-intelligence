"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/cn";
import { fmtAccounting, fmtMonth } from "@/lib/format";
import {
  useResolve,
  useReviewQueue,
  useReviewStats,
  type ResolveAction,
  type ReviewContext,
  type ReviewItemOut,
} from "@/lib/api/hooks";
import { Pagination } from "@/components/patterns/pagination";
import { SeverityDot } from "@/components/patterns/status-chip";
import { numericCandidates } from "@/components/funds/provenance-body";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";
const PAGE_SIZE = 25;

type SeverityKind = "mismatch" | "miss" | "vote" | "low_confidence" | "merge";

/* ── failing_check → severity / copy helpers ─────────────────────── */

function severityKind(item: ReviewItemOut): SeverityKind {
  if (item.kind === "merge") return "merge";
  const c = item.failing_check.toLowerCase();
  if (c.includes("mismatch")) return "mismatch";
  if (c.includes("missing") || c.includes("miss")) return "miss";
  if (c.includes("vote") || c.includes("consist")) return "vote";
  if (c.includes("confidence")) return "low_confidence";
  return "mismatch";
}

/** Humanize a snake/kebab failing_check into a Title-ish headline. */
function humanizeCheck(check: string): string {
  const s = check.replace(/[_-]+/g, " ").trim();
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** A short human sentence explaining *why* an item was flagged. */
function whyFlagged(item: ReviewItemOut): string {
  const kind = severityKind(item);
  const field = item.context.key ?? "monthly return";
  switch (kind) {
    case "merge":
      return `An extracted alias couldn't be confidently matched to a known fund. Confirm the merge target below, or reject it to keep the entity separate.`;
    case "mismatch":
      return `The value the pipeline stored for "${field}" doesn't agree with the figure quoted in the source document. Confirm the correct one or enter a fix.`;
    case "miss":
      return `The supporting quote for "${field}" couldn't be located in the document's text layer, so the figure can't be auto-verified against the source.`;
    case "vote":
      return `"${field}" was extracted multiple times for self-consistency and the passes disagreed. The suggested value is shown — confirm it or correct it.`;
    case "low_confidence":
      return `The model's confidence for "${field}" fell below the auto-accept threshold (often a borderless or ambiguous table). Eyeball the evidence and decide.`;
  }
}

/* ── value formatting (suggested_value / context.value are loose) ── */

function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}

/** Best-effort scalar pulled out of a loosely-typed suggested_value object. */
function pickSuggested(suggested: Record<string, unknown> | null | undefined): string | null {
  if (!isRecord(suggested)) return null;
  for (const k of ["value", "corrected_value", "suggested", "majority", "amount"]) {
    const v = suggested[k];
    if (typeof v === "number" || typeof v === "string") return String(v);
  }
  // Fall back to the first primitive value present.
  for (const v of Object.values(suggested)) {
    if (typeof v === "number" || typeof v === "string") return String(v);
  }
  return null;
}

function fmtContextValue(v: ReviewContext["value"]): string | null {
  if (v === null || v === undefined) return null;
  return String(v);
}

/** True when the flagged item is a monthly-return figure (stored as a fraction). */
function isMonthlyReturn(item: ReviewItemOut): boolean {
  return item.ref_table === "monthly_returns";
}

/**
 * Display a suggested/source value. Monthly returns are stored as fractions
 * (e.g. -0.0003) and shown as accounting-style percents (e.g. (0.03%)); all
 * other values (facts, text) render as-is. Returns the raw string when the
 * value can't be parsed as a finite number.
 */
function displayValue(raw: string | null, isReturn: boolean): string | null {
  if (raw === null) return null;
  if (!isReturn) return raw;
  const n = Number(raw);
  return Number.isFinite(n) ? fmtAccounting(n) : raw;
}

/** Label a candidate merge entry (unknown shape) for display. */
function candidateLabel(c: unknown): string {
  if (typeof c === "string") return c;
  if (typeof c === "number") return String(c);
  if (isRecord(c)) {
    for (const k of ["name", "fund_name", "label", "alias", "id"]) {
      const v = c[k];
      if (typeof v === "string" || typeof v === "number") return String(v);
    }
  }
  return JSON.stringify(c);
}

/** Period label for a field item, e.g. "May 2026"; null if no year/month. */
function periodLabel(ctx: ReviewContext): string | null {
  if (ctx.year == null) return null;
  const mm = ctx.month != null ? String(ctx.month).padStart(2, "0") : "01";
  const ym = `${ctx.year}-${mm}`;
  return ctx.month != null ? fmtMonth(ym) : String(ctx.year);
}

/** Row subtitle field portion: "{key ?? monthly return} · {period}". */
function rowField(item: ReviewItemOut): string {
  if (item.kind === "merge") {
    return item.context.alias ? `"${item.context.alias}"` : "Uncertain merge";
  }
  const field = item.context.key ?? "monthly return";
  const period = periodLabel(item.context);
  return period ? `${field} · ${period}` : field;
}

/* ── quote rendering: highlight the figure with <mark> ───────────── */

/**
 * Highlight the flagged figure inside the source quote. `candidates` is an
 * ordered list of needle variants (most specific first) — for a monthly return,
 * the stored value is a fraction (e.g. "0.0211") but the prose shows a percent
 * ("+2.11%"), so the caller passes the percent candidates (same generation the
 * provenance drawers use) ahead of the raw figure. We mark the first that occurs.
 */
function renderQuote(quote: string, candidates: readonly string[]): React.ReactNode {
  for (const needle of candidates) {
    if (!needle) continue;
    const idx = quote.indexOf(needle);
    if (idx < 0) continue;
    return (
      <>
        {quote.slice(0, idx)}
        <mark className="rounded-[3px] bg-gold/30 px-0.5 font-semibold text-forest">{needle}</mark>
        {quote.slice(idx + needle.length)}
      </>
    );
  }
  return quote;
}

/* ── screen ──────────────────────────────────────────────────────── */

export function ReviewScreen() {
  const { data, isLoading, error } = useReviewQueue();
  const { data: stats } = useReviewStats();
  const resolve = useResolve();

  const [filter, setFilter] = useState<string>("__all__");
  // The user's *explicit* selection. The effective selection is derived below,
  // falling back to the first row when this id isn't in the current filter.
  const [pickedId, setPickedId] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);

  const items = useMemo(() => data?.items ?? [], [data]);

  // Distinct failing_check values → filter chips.
  const checks = useMemo(() => {
    const seen = new Map<string, number>();
    for (const it of items) seen.set(it.failing_check, (seen.get(it.failing_check) ?? 0) + 1);
    return [...seen.entries()].map(([check, count]) => ({ check, count }));
  }, [items]);

  const filtered = useMemo(
    () => (filter === "__all__" ? items : items.filter((it) => it.failing_check === filter)),
    [items, filter],
  );

  // Derive the effective selection during render (no setState-in-effect).
  const selectedIdx = (() => {
    const i = filtered.findIndex((it) => it.id === pickedId);
    return i >= 0 ? i : filtered.length > 0 ? 0 : -1;
  })();
  const selected = selectedIdx >= 0 ? filtered[selectedIdx] : null;

  function changeFilter(next: string) {
    setFilter(next);
    setOffset(0);
    setPickedId(null);
  }

  /** Advance to the next unresolved item after a resolution (else previous). */
  function advance(fromIdx: number) {
    const next = filtered[fromIdx + 1] ?? filtered[fromIdx - 1] ?? null;
    setPickedId(next ? next.id : null);
  }

  function doResolve(action: ResolveAction, correctedValue?: Record<string, unknown>) {
    if (!selected || resolve.isPending) return;
    const idx = selectedIdx;
    resolve.mutate(
      { itemId: selected.id, action, correctedValue },
      { onSuccess: () => advance(idx) },
    );
  }

  /* ── states ──────────────────────────────────────────────────── */

  if (isLoading) {
    return (
      <div className="flex-1 px-7 py-5">
        <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading review queue…</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex-1 px-7 py-5">
        <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
          Couldn’t load the review queue. {error instanceof Error ? error.message : "Please try again."}
        </div>
      </div>
    );
  }

  if (items.length === 0) {
    return (
      <div className="flex-1 px-7 py-5">
        <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-20 text-center">
          <div className="font-serif text-[20px] text-forest">Inbox zero — nothing to review 🎉</div>
          <p className="mt-1.5 max-w-sm text-[13px] text-grey/55">
            Every extracted figure passed verification. New flags land here the moment the pipeline can’t fully trust a value.
          </p>
          {stats && <p className="eyebrow mt-4 text-aston">{Math.round(stats.auto_verified_pct)}% auto-verified</p>}
        </div>
      </div>
    );
  }

  const total = filtered.length;
  const pageStart = Math.min(offset, Math.max(0, (Math.ceil(total / PAGE_SIZE) - 1) * PAGE_SIZE));
  const pageItems = filtered.slice(pageStart, pageStart + PAGE_SIZE);

  return (
    <div className="flex min-h-0 flex-1">
      {/* ── Left queue column ─────────────────────────────────── */}
      <aside className="flex w-[340px] shrink-0 flex-col border-r border-linen bg-paper/40">
        {/* Trust meter */}
        <div className="border-b border-linen px-4 pb-3.5 pt-4">
          <TrustMeter autoPct={stats?.auto_verified_pct ?? null} unresolved={stats?.unresolved ?? items.length} />
        </div>

        {/* Filter chips */}
        <div className="flex flex-wrap gap-1.5 border-b border-linen px-4 py-2.5">
          <FilterChip active={filter === "__all__"} onClick={() => changeFilter("__all__")}>
            All {items.length}
          </FilterChip>
          {checks.map(({ check, count }) => (
            <FilterChip key={check} active={filter === check} onClick={() => changeFilter(check)}>
              {humanizeCheck(check)} {count}
            </FilterChip>
          ))}
        </div>

        {/* Item list */}
        <div className="min-h-0 flex-1 overflow-auto px-2 py-2">
          {pageItems.map((it) => {
            const active = it.id === selected?.id;
            return (
              <button
                key={it.id}
                type="button"
                onClick={() => setPickedId(it.id)}
                aria-current={active}
                className={cn(
                  "mb-1 w-full rounded-[10px] border px-2.5 py-2.5 text-left outline-none transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-gold",
                  active
                    ? "border-gold/40 bg-canvas shadow-[inset_2px_0_0_var(--color-gold)]"
                    : "border-transparent hover:bg-linen/50",
                )}
              >
                <div className="flex items-center gap-2">
                  <SeverityDot kind={severityKind(it)} />
                  <span className="truncate text-[12.5px] font-semibold text-forest">
                    {it.context.fund_name ?? "Unknown fund"}
                  </span>
                  <span className="ml-auto shrink-0 truncate pl-2 font-mono text-[10.5px] text-grey/45">
                    {it.kind === "merge" ? "merge" : periodLabel(it.context) ?? it.context.key ?? "return"}
                  </span>
                </div>
                <div className="mt-1 pl-[18px] text-[11px] text-grey/60">
                  <span className="text-grey/75">{humanizeCheck(it.failing_check)}</span>
                  <span className="text-grey/40"> · {rowField(it)}</span>
                </div>
              </button>
            );
          })}
        </div>

        {total > PAGE_SIZE && (
          <Pagination total={total} limit={PAGE_SIZE} offset={pageStart} onChange={({ offset: o }) => setOffset(o)} />
        )}
      </aside>

      {/* ── Right decision panel ──────────────────────────────── */}
      <section className="flex min-h-0 min-w-0 flex-1 flex-col">
        {selected ? (
          <DecisionPanel
            key={selected.id}
            item={selected}
            position={selectedIdx + 1}
            count={total}
            pending={resolve.isPending}
            onResolve={doResolve}
            onSkip={() => advance(selectedIdx)}
          />
        ) : (
          <div className="grid flex-1 place-items-center px-6 text-center">
            <div>
              <div className="font-serif text-[18px] text-forest">All clear in this filter 🎉</div>
              <p className="mt-1 text-[12.5px] text-grey/55">Pick another flag type, or you’re done here.</p>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}

/* ── sub-components ──────────────────────────────────────────────── */

function TrustMeter({ autoPct, unresolved }: { autoPct: number | null; unresolved: number }) {
  const ok = autoPct == null ? 0 : Math.max(0, Math.min(100, autoPct));
  const flagged = 100 - ok;
  return (
    <div>
      <div className="flex h-[7px] overflow-hidden rounded-[4px] bg-beige/25">
        <span className="block h-full bg-aston" style={{ width: `${ok}%` }} />
        <span className="block h-full bg-clay" style={{ width: `${flagged}%` }} />
      </div>
      <div className="mt-1.5 flex items-center justify-between text-[10.5px] text-grey/60">
        <span className="font-semibold text-aston">{autoPct == null ? "—" : Math.round(ok)}% auto-verified</span>
        <span className="text-clay">{unresolved} to review</span>
      </div>
    </div>
  );
}

function FilterChip({
  active,
  onClick,
  children,
}: {
  active: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        "rounded-[7px] px-2.5 py-1 text-[10.5px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
        active ? "bg-aston text-canvas" : "bg-linen/70 text-grey/70 hover:bg-linen",
      )}
    >
      {children}
    </button>
  );
}

function Kbd({ children }: { children: React.ReactNode }) {
  return <span className="rounded-[4px] border border-current px-1 font-mono text-[10px] opacity-70">{children}</span>;
}

function DecisionPanel({
  item,
  position,
  count,
  pending,
  onResolve,
  onSkip,
}: {
  item: ReviewItemOut;
  position: number;
  count: number;
  pending: boolean;
  onResolve: (action: ResolveAction, correctedValue?: Record<string, unknown>) => void;
  onSkip: () => void;
}) {
  // Correction state lives here; the parent remounts this panel per item
  // (key={item.id}), so it resets automatically — no effect needed.
  const [correcting, setCorrecting] = useState(false);
  const [draft, setDraft] = useState("");
  const correctRef = useRef<HTMLInputElement>(null);

  const ctx = item.context;
  const isMerge = item.kind === "merge";
  const headline = humanizeCheck(item.failing_check);
  const field = ctx.key ?? (isMerge ? "entity merge" : "monthly return");

  const suggested = pickSuggested(item.suggested_value);
  const contextVal = fmtContextValue(ctx.value);
  // Raw figure — kept verbatim (used as the correction-input placeholder).
  const figure = suggested ?? contextVal;
  const candidates = Array.isArray(ctx.candidates) ? ctx.candidates : [];

  // Human-facing variants: monthly returns are rendered as accounting percents.
  const isReturn = isMonthlyReturn(item);

  // Needles to highlight inside the evidence quote, most specific first. For a
  // monthly return the stored figure is a fraction ("0.0211") but the quote shows
  // a percent ("+2.11%"), so generate the percent candidates the provenance
  // drawers use; otherwise (text/fact) the raw figure matches the quote directly
  // (R7-F2). The raw figure is always appended as a last-resort fallback.
  const figureNum = figure != null ? Number(figure) : NaN;
  const quoteNeedles =
    isReturn && Number.isFinite(figureNum)
      ? [...numericCandidates(figureNum), ...(figure != null ? [figure] : [])]
      : figure != null
        ? [figure]
        : [];
  const suggestedDisplay = displayValue(suggested, isReturn);
  const contextDisplay = displayValue(contextVal, isReturn);
  const figureDisplay = suggestedDisplay ?? contextDisplay;

  const blobHref = ctx.document_id ? `${API_BASE}/api/documents/${ctx.document_id}/blob` : null;
  const acceptLabel = !isMerge && figureDisplay ? `Accept ${figureDisplay}` : "Accept";

  function openCorrect() {
    setCorrecting(true);
    requestAnimationFrame(() => correctRef.current?.focus());
  }

  function submitCorrect() {
    const v = draft.trim();
    if (!v) {
      correctRef.current?.focus();
      return;
    }
    onResolve("correct", { value: v });
  }

  function handleCorrect() {
    if (!correcting) openCorrect();
    else submitCorrect();
  }

  /* keyboard shortcuts — ignored while typing in a field */
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const el = e.target as HTMLElement | null;
      const typing =
        !!el &&
        (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
      if (typing || pending) return;
      const k = e.key.toLowerCase();
      if (k === "a") {
        e.preventDefault();
        onResolve("accept");
      } else if (k === "c") {
        e.preventDefault();
        handleCorrect();
      } else if (k === "r") {
        e.preventDefault();
        onResolve("reject");
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pending, correcting, draft]);

  return (
    <>
      {/* header */}
      <div className="header-wash relative overflow-hidden border-b border-linen px-7 pb-4 pt-5">
        <div className="text-[11px] text-grey/55">
          <span className="font-medium text-forest">{ctx.fund_name ?? "Unknown fund"}</span>
          <span> / {field}</span>
        </div>
        <div className="mt-2 flex items-center gap-2.5">
          <span className="rounded-[7px] bg-clay/10 px-2.5 py-1 text-[10px] font-bold uppercase tracking-wide text-clay">
            ⚑ {headline}
          </span>
          <h3 className="font-serif text-[18px] font-medium text-forest">
            {isMerge ? "Confirm the merge target" : "Which value is correct?"}
          </h3>
        </div>
      </div>

      {/* body */}
      <div className="min-h-0 flex-1 overflow-auto px-7 py-5">
        {/* why flagged */}
        <div className="rounded-[11px] border border-gold/20 bg-gold/[0.06] px-4 py-3 text-[13px] leading-relaxed text-grey/85">
          {whyFlagged(item)}
        </div>

        {/* candidate value(s) */}
        <div className="mt-4">
          <div className="eyebrow mb-2 text-grey/45">{isMerge ? "Candidate match" : "Suggested value"}</div>
          {isMerge ? (
            <div className="rounded-[11px] border border-linen bg-canvas px-4 py-3.5">
              <div className="text-[11px] text-grey/55">
                Extracted alias
                <span className="ml-1.5 font-mono text-[12px] text-clay">{ctx.alias ?? "—"}</span>
              </div>
              <div className="mt-2.5 text-[11px] text-grey/55">Best matches</div>
              {candidates.length > 0 ? (
                <ul className="mt-1.5 flex flex-col gap-1.5">
                  {candidates.map((c, i) => (
                    <li
                      key={i}
                      className={cn(
                        "rounded-[8px] border px-3 py-2 text-[12.5px]",
                        i === 0 ? "border-aston/40 bg-aston/[0.05] font-semibold text-aston" : "border-linen text-forest",
                      )}
                    >
                      {candidateLabel(c)}
                      {i === 0 && <span className="ml-2 text-[10px] font-normal text-aston/70">top match</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-1.5 text-[12px] text-grey/45">No candidate matches returned.</p>
              )}
            </div>
          ) : (
            <div className="flex gap-2.5">
              <div className="flex-1 rounded-[11px] border border-aston/40 bg-aston/[0.04] px-4 py-3.5 text-center shadow-[inset_0_0_0_1px_var(--color-aston)]">
                <div className="eyebrow text-grey/45">Suggested</div>
                <div className="mt-1 font-mono text-[24px] font-bold text-aston">{suggestedDisplay ?? contextDisplay ?? "—"}</div>
              </div>
              {contextVal && suggested && contextVal !== suggested && (
                <div className="flex-1 rounded-[11px] border border-linen bg-canvas px-4 py-3.5 text-center">
                  <div className="eyebrow text-grey/45">In source</div>
                  <div className="mt-1 font-mono text-[24px] font-bold text-forest">{contextDisplay}</div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* evidence */}
        {(ctx.quote || ctx.document_name || blobHref) && (
          <div className="mt-5">
            <div className="eyebrow mb-2 text-grey/45">Evidence{ctx.document_name ? ` — ${ctx.document_name}` : ""}</div>
            {ctx.quote ? (
              <blockquote className="relative rounded-[8px] border border-linen border-l-[3px] border-l-gold bg-canvas px-3.5 py-3 font-mono text-[11.5px] leading-relaxed text-grey/80">
                {ctx.page != null && <span className="absolute right-2.5 top-2 text-[9px] text-grey/40">p.{ctx.page}</span>}
                {renderQuote(ctx.quote, quoteNeedles)}
              </blockquote>
            ) : (
              <div className="rounded-[8px] border border-dashed border-linen bg-canvas px-3.5 py-3 text-[12px] text-grey/45">
                No quote was captured in the document’s text layer.
              </div>
            )}
            {blobHref && (
              <a
                href={blobHref}
                target="_blank"
                rel="noreferrer"
                className="mt-2.5 inline-block text-[12.5px] font-semibold text-aston outline-none hover:text-forest focus-visible:ring-2 focus-visible:ring-gold"
              >
                View source document →
              </a>
            )}
          </div>
        )}

        {/* inline correction input */}
        {correcting && (
          <div className="mt-5 rounded-[11px] border border-gold/30 bg-gold/[0.05] px-4 py-3.5">
            <label htmlFor="review-correct" className="eyebrow text-golddk">
              Enter the corrected value
            </label>
            <div className="mt-2 flex items-center gap-2">
              <input
                id="review-correct"
                ref={correctRef}
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    submitCorrect();
                  }
                }}
                placeholder={figure ?? "e.g. -2.55"}
                className="flex-1 rounded-[8px] border border-linen bg-canvas px-3 py-2 font-mono text-[13px] text-forest outline-none focus-visible:ring-2 focus-visible:ring-gold"
              />
              <button
                type="button"
                onClick={submitCorrect}
                disabled={pending || !draft.trim()}
                className="rounded-[8px] bg-gold px-3.5 py-2 text-[12.5px] font-semibold text-forest outline-none transition-colors hover:bg-golddk hover:text-canvas focus-visible:ring-2 focus-visible:ring-forest disabled:opacity-40"
              >
                Save correction
              </button>
            </div>
          </div>
        )}
      </div>

      {/* resolution bar */}
      <div className="flex items-center gap-2.5 border-t border-linen bg-paper/40 px-7 py-3.5">
        <button
          type="button"
          onClick={() => onResolve("accept")}
          disabled={pending}
          className="inline-flex items-center gap-2 rounded-[10px] bg-aston px-4 py-2.5 text-[13px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-40"
        >
          {acceptLabel} <Kbd>A</Kbd>
        </button>
        <button
          type="button"
          onClick={handleCorrect}
          disabled={pending}
          className={cn(
            "inline-flex items-center gap-2 rounded-[10px] border px-4 py-2.5 text-[13px] font-semibold outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-40",
            correcting ? "border-gold bg-gold/15 text-golddk" : "border-linen bg-canvas text-forest hover:bg-linen/50",
          )}
        >
          Correct… <Kbd>C</Kbd>
        </button>
        <button
          type="button"
          onClick={() => onResolve("reject")}
          disabled={pending}
          className="inline-flex items-center gap-2 rounded-[10px] border border-clay/30 bg-canvas px-4 py-2.5 text-[13px] font-semibold text-clay outline-none transition-colors hover:bg-clay/[0.06] focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-40"
        >
          Reject <Kbd>R</Kbd>
        </button>
        <span className="ml-auto text-[12px] text-grey/60">
          <span className="font-semibold text-forest tnum">{position}</span> of <span className="tnum">{count}</span>
          <span className="text-grey/40"> · resolving updates Returns live</span>
        </span>
        {count > 1 && (
          <button
            type="button"
            onClick={onSkip}
            disabled={pending}
            className="text-[12px] font-semibold text-aston outline-none hover:text-forest focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-40"
          >
            Skip →
          </button>
        )}
      </div>
    </>
  );
}
