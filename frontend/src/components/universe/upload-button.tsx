"use client";
import { useRef } from "react";
import { useUploadUniverse } from "@/lib/api/hooks";

/**
 * Right-aligned "Upload CSV" action for the Universe list header. Mirrors the
 * documents upload idiom (`connection-bar.tsx`): a hidden file input driven by a
 * styled button, disabled + spinner-label while pending, inline clay error text.
 *
 * `variant="cta"` renders the larger aston-filled call-to-action used in the
 * empty state; the default renders the compact outline button for the header.
 */
export function UploadButton({ variant = "header" }: { variant?: "header" | "cta" }) {
  const upload = useUploadUniverse();
  const fileInput = useRef<HTMLInputElement>(null);

  const isCta = variant === "cta";

  return (
    <div className={isCta ? "flex flex-col items-center gap-1.5" : "flex items-center gap-2"}>
      <button
        type="button"
        onClick={() => fileInput.current?.click()}
        disabled={upload.isPending}
        className={
          isCta
            ? "inline-flex items-center gap-1.5 rounded-[10px] bg-aston px-4 py-2 text-[12.5px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
            : "inline-flex items-center gap-1.5 rounded-[10px] border border-linen bg-canvas px-3.5 py-2 text-[12px] font-semibold text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
        }
      >
        {upload.isPending ? "Uploading…" : "↑ Upload CSV"}
      </button>
      <input
        ref={fileInput}
        type="file"
        accept=".csv,text/csv"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          if (file) upload.mutate(file);
          e.target.value = "";
        }}
      />
      {upload.isError && (
        <span className="text-[11.5px] text-clay">
          {upload.error instanceof Error ? upload.error.message : "Upload failed."}
        </span>
      )}
    </div>
  );
}
