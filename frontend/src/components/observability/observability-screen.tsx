"use client";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { PipelineTab } from "@/components/observability/pipeline-tab";
import { EvalsTab } from "@/components/observability/evals-tab";
import { AskTracesTab } from "@/components/observability/ask-traces-tab";

type Tab = "pipeline" | "evals" | "ask-traces";

const TABS: { id: Tab; label: string }[] = [
  { id: "pipeline", label: "Pipeline" },
  { id: "evals", label: "Evals" },
  { id: "ask-traces", label: "Ask traces" },
];

export function ObservabilityScreen() {
  const [tab, setTab] = useState<Tab>("pipeline");

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      {/* sub-tab bar + static time-range caption (range is fixed for now) */}
      <div className="flex items-center gap-4 border-b border-linen px-7">
        <div role="tablist" aria-label="Observability sections" className="flex gap-6">
          {TABS.map((t) => {
            const on = t.id === tab;
            return (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={on}
                onClick={() => setTab(t.id)}
                className={cn(
                  "-mb-px border-b-2 px-0 pb-2.5 pt-3 text-[13px] font-semibold outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
                  on ? "border-gold text-forest" : "border-transparent text-grey/55 hover:text-forest",
                )}
              >
                {t.label}
              </button>
            );
          })}
        </div>

        <span className="eyebrow ml-auto">Last 14 days</span>
      </div>

      {/* tab body */}
      <div className="min-h-0 flex-1 overflow-auto px-7 py-5">
        {tab === "pipeline" && <PipelineTab />}
        {tab === "evals" && <EvalsTab />}
        {tab === "ask-traces" && <AskTracesTab />}
      </div>
    </div>
  );
}
