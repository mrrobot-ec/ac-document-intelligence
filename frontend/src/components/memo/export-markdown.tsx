"use client";
import { useState } from "react";

/* Export Markdown: GET /api/memos/{id}/markdown (text/markdown) → client-side download.
 * No PDF (cut line). Uses fetch directly because the endpoint returns raw text, not the
 * JSON the openapi-fetch client expects. */

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

export function ExportMarkdownButton({ memoId }: { memoId: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function download() {
    setBusy(true);
    setError(null);
    try {
      const res = await fetch(`${API_BASE}/api/memos/${memoId}/markdown`, {
        headers: { Accept: "text/markdown" },
      });
      if (!res.ok) throw new Error(`Export failed (${res.status})`);
      const text = await res.text();
      const blob = new Blob([text], { type: "text/markdown" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `memo-${memoId.slice(0, 8)}.md`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Export failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex items-center gap-2">
      {error && <span className="text-[11px] text-clay">{error}</span>}
      <button
        type="button"
        onClick={download}
        disabled={busy}
        className="inline-flex items-center gap-1.5 rounded-[10px] border border-linen bg-canvas px-3 py-1.5 text-[12px] font-semibold text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
      >
        {busy ? "Exporting…" : "Export Markdown"}
      </button>
    </div>
  );
}
