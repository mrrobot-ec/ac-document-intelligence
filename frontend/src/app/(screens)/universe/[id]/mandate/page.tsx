"use client";
import { use, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  useCreateMandate,
  useDataset,
  useDatasetMetrics,
  useMandate,
  useMandates,
  type CreateMandateBody,
} from "@/lib/api/hooks";
import { datasetDisplayName } from "@/lib/universe-format";
import { MandateForm } from "@/components/memo/mandate-form";
import { PassFailMatrix, Shortlist } from "@/components/memo/mandate-results";
import { PriorMandates } from "@/components/memo/prior-mandates";

/* The mandate workbench: constraint form → screening → results (pass/fail matrix +
 * shortlist), with a "Draft IC memo" CTA and the dataset's prior mandates. The active
 * mandate id lives in component state, seeded from a `?mandate=` query param so prior
 * mandates and post-create links deep-link straight to a result. */

export default function MandatePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const router = useRouter();
  const search = useSearchParams();

  const { data: dataset } = useDataset(id);
  const { data: metrics, isLoading: metricsLoading, error: metricsError } = useDatasetMetrics(id);
  const { data: mandateList } = useMandates(id);
  const create = useCreateMandate();

  // Active mandate: explicit state once created, else whatever ?mandate= points at.
  const [createdMandateId, setCreatedMandateId] = useState<string | null>(null);
  const queryMandateId = search.get("mandate");
  const activeMandateId = createdMandateId ?? queryMandateId ?? null;

  const { data: mandate, isLoading: mandateLoading } = useMandate(activeMandateId ?? undefined);

  // Distinct strategies from the dataset's metrics rows (for the include/exclude chips).
  const strategies = useMemo(() => {
    const set = new Set<string>();
    for (const row of metrics?.rows ?? []) {
      if (row.strategy) set.add(row.strategy);
    }
    return [...set];
  }, [metrics]);

  function onSubmit(body: CreateMandateBody) {
    create.mutate(body, {
      onSuccess: (summary) => {
        setCreatedMandateId(summary.mandate_id);
        // Reflect it in the URL without a navigation so refresh/back keeps the result.
        router.replace(`/universe/${id}/mandate?mandate=${summary.mandate_id}`);
      },
    });
  }

  const displayName = dataset ? datasetDisplayName(dataset.name) : "Universe";
  const ready = dataset?.status === "ready";

  return (
    <div className="flex-1 overflow-auto">
      <header className="header-wash border-b border-linen px-7 pb-5 pt-6">
        <div className="text-[11px] text-grey/55">
          <Link href="/universe" className="text-grey/70 outline-none hover:text-forest focus-visible:underline">
            Universe
          </Link>{" "}
          /{" "}
          <Link
            href={`/universe/${id}`}
            className="text-grey/70 outline-none hover:text-forest focus-visible:underline"
          >
            {displayName}
          </Link>{" "}
          / Mandate
        </div>
        <h1 className="mt-1 font-serif text-[26px] font-medium leading-tight text-forest">Mandate</h1>
        <p className="mt-1 text-[13px] text-grey/70">
          Screen {displayName} against an IC mandate, then draft the memo.
        </p>
      </header>

      <div className="flex flex-col gap-3.5 px-7 py-5">
        {metricsLoading ? (
          <div className="rounded-[13px] border border-linen bg-canvas px-4 py-8 text-center text-[12.5px] text-grey/50">
            Loading universe metrics…
          </div>
        ) : metricsError ? (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load metrics for this dataset.{" "}
            {!ready && "It may not have finished computing — run the dataset's metrics first."}
          </div>
        ) : (
          <>
            <MandateForm
              datasetId={id}
              strategies={strategies}
              onSubmit={onSubmit}
              pending={create.isPending}
              error={create.isError ? "Screening failed — please try again." : null}
            />

            {activeMandateId && (
              <>
                {mandateLoading ? (
                  <div className="rounded-[13px] border border-linen bg-canvas px-4 py-8 text-center text-[12.5px] text-grey/50">
                    Loading results…
                  </div>
                ) : mandate ? (
                  <>
                    <div className="flex items-center justify-between gap-3">
                      <span className="text-[12px] text-grey/55">
                        Results for mandate{" "}
                        <span className="font-mono text-grey/75">{mandate.mandate_id.slice(0, 8)}</span>
                      </span>
                      <Link
                        href={`/universe/${id}/mandate/${mandate.mandate_id}/draft`}
                        className="inline-flex items-center gap-1.5 rounded-[10px] bg-gold px-3.5 py-2 text-[12.5px] font-semibold text-forest outline-none transition-colors hover:bg-golddk hover:text-canvas focus-visible:ring-2 focus-visible:ring-aston"
                      >
                        Draft IC memo →
                      </Link>
                    </div>
                    <PassFailMatrix results={mandate.results} />
                    <Shortlist results={mandate.results} />
                  </>
                ) : null}
              </>
            )}

            {mandateList && (
              <PriorMandates
                datasetId={id}
                items={mandateList.items}
                activeMandateId={activeMandateId}
              />
            )}
          </>
        )}
      </div>
    </div>
  );
}
