"use client";
import { useMemo, useState } from "react";
import { cn } from "@/lib/cn";
import type { CreateMandateBody, MandateParamsIn } from "@/lib/api/hooks";

/* The constraint form. Liquidity buckets use the API enum verbatim (see
 * domain/scoring.py _BUCKET_ORDER). Vol / drawdown are entered as PERCENT in the UI and
 * converted to the decimals the backend expects on submit. Strategy include/exclude are
 * tri-state chips derived from the dataset's distinct strategies. */

/** Liquidity bucket option — `value` is the API enum literal verbatim, so the
 *  <select> can never emit a value the backend doesn't accept (typecheck enforces
 *  this against the regenerated `MandateParamsIn` enum). */
type LiquidityBucket = MandateParamsIn["max_liquidity_bucket"];

const LIQUIDITY_BUCKETS: { value: LiquidityBucket; label: string }[] = [
  { value: "liquid_week", label: "Liquid · within a week" },
  { value: "liquid_quarter", label: "Liquid · within a quarter" },
  { value: "semi_liquid", label: "Semi-liquid · within a year" },
  { value: "illiquid", label: "Illiquid · over a year" },
];

/** number from a % text input → decimal, or null when blank/non-numeric. */
function pctToDecimal(raw: string): number | null {
  const t = raw.trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n / 100 : null;
}

type StrategyState = "off" | "include" | "exclude";

function StrategyChip({
  strategy,
  state,
  onCycle,
}: {
  strategy: string;
  state: StrategyState;
  onCycle: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onCycle}
      aria-pressed={state !== "off"}
      className={cn(
        "rounded-full border px-2.5 py-1 text-[11.5px] font-medium outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
        state === "include" && "border-aston/40 bg-aston/10 text-aston",
        state === "exclude" && "border-clay/40 bg-clay/10 text-clay line-through",
        state === "off" && "border-linen bg-canvas text-grey/60 hover:bg-linen/50",
      )}
    >
      {state === "include" && <span aria-hidden>＋ </span>}
      {state === "exclude" && <span aria-hidden>－ </span>}
      {strategy}
    </button>
  );
}

const Label = ({ htmlFor, children }: { htmlFor: string; children: React.ReactNode }) => (
  <label htmlFor={htmlFor} className="eyebrow mb-1 block">
    {children}
  </label>
);

const inputCls =
  "w-full rounded-[9px] border border-linen bg-canvas px-3 py-1.5 text-[12.5px] text-forest outline-none placeholder:text-grey/35 focus-visible:ring-2 focus-visible:ring-gold";

export function MandateForm({
  datasetId,
  strategies,
  onSubmit,
  pending,
  error,
}: {
  datasetId: string;
  strategies: string[];
  onSubmit: (body: CreateMandateBody) => void;
  pending: boolean;
  error?: string | null;
}) {
  const [bucket, setBucket] = useState<LiquidityBucket>("illiquid");
  const [volMin, setVolMin] = useState("");
  const [volMax, setVolMax] = useState("");
  const [maxDd, setMaxDd] = useState("");
  const [minTrack, setMinTrack] = useState("");
  const [stratStates, setStratStates] = useState<Record<string, StrategyState>>({});

  const sortedStrategies = useMemo(() => [...strategies].sort(), [strategies]);

  function cycle(strategy: string) {
    setStratStates((prev) => {
      const cur = prev[strategy] ?? "off";
      const next: StrategyState = cur === "off" ? "include" : cur === "include" ? "exclude" : "off";
      return { ...prev, [strategy]: next };
    });
  }

  function submit(e: React.FormEvent) {
    e.preventDefault();
    const include = Object.entries(stratStates)
      .filter(([, s]) => s === "include")
      .map(([k]) => k);
    const exclude = Object.entries(stratStates)
      .filter(([, s]) => s === "exclude")
      .map(([k]) => k);
    const params: MandateParamsIn = {
      max_liquidity_bucket: bucket,
      min_track_months: minTrack.trim() === "" ? 0 : Math.max(0, Math.trunc(Number(minTrack) || 0)),
      target_vol_min: pctToDecimal(volMin),
      target_vol_max: pctToDecimal(volMax),
      max_drawdown: pctToDecimal(maxDd),
      strategies_include: include,
      strategies_exclude: exclude,
    };
    onSubmit({ dataset_id: datasetId, params });
  }

  return (
    <form
      onSubmit={submit}
      className="rounded-[13px] border border-linen bg-canvas px-4 py-4"
      aria-label="Mandate constraints"
    >
      <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-3">
        <div className="sm:col-span-2 lg:col-span-1">
          <Label htmlFor="mandate-bucket">Max liquidity bucket</Label>
          <select
            id="mandate-bucket"
            value={bucket}
            onChange={(e) => setBucket(e.target.value as LiquidityBucket)}
            className={inputCls}
          >
            {LIQUIDITY_BUCKETS.map((b) => (
              <option key={b.value} value={b.value}>
                {b.label}
              </option>
            ))}
          </select>
        </div>

        <div>
          <Label htmlFor="mandate-vol-min">Target vol min (%)</Label>
          <input
            id="mandate-vol-min"
            type="number"
            inputMode="decimal"
            step="0.1"
            value={volMin}
            onChange={(e) => setVolMin(e.target.value)}
            placeholder="—"
            className={inputCls}
          />
        </div>

        <div>
          <Label htmlFor="mandate-vol-max">Target vol max (%)</Label>
          <input
            id="mandate-vol-max"
            type="number"
            inputMode="decimal"
            step="0.1"
            value={volMax}
            onChange={(e) => setVolMax(e.target.value)}
            placeholder="—"
            className={inputCls}
          />
        </div>

        <div>
          <Label htmlFor="mandate-maxdd">Max drawdown (%)</Label>
          <input
            id="mandate-maxdd"
            type="number"
            inputMode="decimal"
            step="0.1"
            value={maxDd}
            onChange={(e) => setMaxDd(e.target.value)}
            placeholder="—"
            className={inputCls}
          />
        </div>

        <div>
          <Label htmlFor="mandate-mintrack">Min track (months)</Label>
          <input
            id="mandate-mintrack"
            type="number"
            inputMode="numeric"
            step="1"
            min="0"
            value={minTrack}
            onChange={(e) => setMinTrack(e.target.value)}
            placeholder="0"
            className={inputCls}
          />
        </div>
      </div>

      {sortedStrategies.length > 0 && (
        <div className="mt-4">
          <div className="eyebrow mb-1.5">
            Strategies
            <span className="ml-2 font-medium normal-case tracking-normal text-grey/45">
              click to cycle include → exclude → off
            </span>
          </div>
          <div className="flex flex-wrap gap-1.5">
            {sortedStrategies.map((s) => (
              <StrategyChip
                key={s}
                strategy={s}
                state={stratStates[s] ?? "off"}
                onCycle={() => cycle(s)}
              />
            ))}
          </div>
        </div>
      )}

      <div className="mt-4 flex items-center gap-3">
        <button
          type="submit"
          disabled={pending}
          className="inline-flex items-center gap-1.5 rounded-[10px] bg-aston px-3.5 py-2 text-[12.5px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
        >
          {pending ? "Screening…" : "Run screening"}
        </button>
        {error && <span className="text-[11.5px] text-clay">{error}</span>}
      </div>
    </form>
  );
}
