"use client";
import { PageHeader } from "@/components/shell/page-header";
import { useDatasets } from "@/lib/api/hooks";
import { DatasetTable } from "@/components/universe/dataset-table";
import { UploadButton } from "@/components/universe/upload-button";
import { UniverseConnectionBar } from "@/components/universe/universe-connection-bar";

export default function UniversePage() {
  const { data, isLoading, error } = useDatasets();
  const datasets = data?.items ?? [];
  const isEmpty = !isLoading && !error && datasets.length === 0;

  return (
    <>
      <PageHeader
        eyebrow="Memo Builder"
        title="Universe"
        subtitle="Fund-universe CSVs — mapped, validated, and ready for memos."
        actions={<UploadButton />}
      />

      <div className="flex-1 overflow-auto px-7 py-5">
        {/* Watch a Drive folder of universe CSVs — manual Upload (header) stays as the
            alternative, exactly like Option A keeps Upload alongside Drive. */}
        <div className="mb-4">
          <UniverseConnectionBar />
        </div>

        {isLoading && (
          <div className="rounded-[12px] border border-linen bg-canvas p-6 text-[13px] text-grey/50">Loading…</div>
        )}

        {error && !isLoading && (
          <div className="rounded-[12px] border border-clay/30 bg-clay/[0.06] p-6 text-[13px] text-clay">
            Couldn’t load universes. {error instanceof Error ? error.message : "Please try again."}
          </div>
        )}

        {isEmpty && (
          <div className="grid place-items-center rounded-[12px] border border-dashed border-linen bg-canvas px-6 py-16 text-center">
            <div className="font-serif text-[15px] text-forest">No universes yet</div>
            <p className="mt-1 mb-4 max-w-sm text-[12.5px] text-grey/55">
              Drop a fund-universe CSV to map its columns and validate the funds.
            </p>
            <UploadButton variant="cta" />
          </div>
        )}

        {!isLoading && !error && datasets.length > 0 && <DatasetTable datasets={datasets} />}
      </div>
    </>
  );
}
