"use client";
import { useState } from "react";
import { cn } from "@/lib/cn";
import { useUniverseWatch, useSetUniverseFolder, useUniverseSync } from "@/lib/api/hooks";
import { problemMessage } from "@/lib/api/problem";
import { FolderPicker } from "@/components/documents/folder-picker";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

/**
 * Universe Drive connection bar — the Option-B twin of Documents'
 * {@link import("@/components/documents/connection-bar").ConnectionBar}, watching a
 * SEPARATE Drive folder of fund-universe CSVs over the SAME shared Google
 * connection. It reuses Option A's pieces verbatim:
 *   • OAuth connect → the shared `GET /api/google/connect` (no second flow).
 *   • Folder list → the reused {@link FolderPicker} (connection-level
 *     `GET /api/google/folders`), pointed at `useSetUniverseFolder` so it POSTs to
 *     the universe target instead of the ingestion one.
 *
 * State machine, driven by `useUniverseWatch`:
 *   • not connected (`connected:false`)        → "Connect Google Drive"
 *   • connected, no folder (`folder_id:null`)  → "Choose universe folder →"
 *   • connected + folder + `status:"active"`   → "· <folder>", Change, Sync now
 *   • connected + folder + `status:"stale"`    → as above + a Reconnect hint
 *
 * Unlike Documents this has no live/SSE pulse (Option B polls — see `useDatasets`);
 * freshness is conveyed by the backend `status` field instead.
 */
export function UniverseConnectionBar() {
  const watch = useUniverseWatch();
  const setFolder = useSetUniverseFolder();
  const sync = useUniverseSync();
  const [pickerOpen, setPickerOpen] = useState(false);

  const connected = watch.data?.connected ?? false;
  const folderId = watch.data?.folder_id ?? null;
  const folder = watch.data?.folder_name ?? null;
  const status = watch.data?.status ?? "disconnected";
  // Connected but no folder chosen yet — the user is stranded until they pick one.
  const needsFolder = connected && !folderId;
  // Shared connection went stale (token expired / revoked elsewhere): mirror
  // Option A's reconnect treatment so re-auth uses the same connect flow.
  const isStale = connected && status === "stale";

  const syncMsg = sync.data
    ? `+${sync.data.created} new · ${sync.data.superseded} superseded`
    : sync.isError
      ? problemMessage(sync.error, "Sync failed")
      : null;

  return (
    <>
      <div className="flex flex-wrap items-center gap-2.5 rounded-[12px] border border-linen bg-canvas px-4 py-3">
        {/* Drive status pill */}
        {connected ? (
          <span className="inline-flex items-center gap-2 rounded-[10px] border border-linen bg-canvas px-3 py-1.5 text-[12px]">
            <span
              className={cn(
                "h-2 w-2 rounded-full",
                isStale
                  ? "bg-gold shadow-[0_0_0_3px_rgba(224,169,32,0.16)]"
                  : "bg-aston shadow-[0_0_0_3px_rgba(25,78,59,0.14)]",
              )}
            />
            <span className="font-semibold text-forest">Google Drive · connected</span>
            {folder ? (
              <>
                <span className="text-grey/55">· {folder}</span>
                <button
                  type="button"
                  onClick={() => setPickerOpen(true)}
                  className="ml-0.5 text-[11px] font-medium text-aston/80 outline-none hover:text-forest hover:underline focus-visible:ring-2 focus-visible:ring-gold"
                >
                  Change
                </button>
              </>
            ) : (
              <button
                type="button"
                onClick={() => setPickerOpen(true)}
                className="ml-0.5 inline-flex items-center gap-1 rounded-[7px] bg-gold/15 px-2 py-0.5 text-[11.5px] font-semibold text-golddk outline-none transition-colors hover:bg-gold/25 focus-visible:ring-2 focus-visible:ring-gold"
              >
                Choose universe folder →
              </button>
            )}
          </span>
        ) : (
          <span className="inline-flex items-center gap-2 rounded-[10px] border border-linen bg-canvas px-3 py-1.5 text-[12px]">
            <span className="h-2 w-2 rounded-full bg-grey/40" />
            <span className="font-medium text-grey/70">Not connected</span>
            <a
              href={`${API_BASE}/api/google/connect`}
              className="ml-1 font-semibold text-aston outline-none hover:underline focus-visible:ring-2 focus-visible:ring-gold"
            >
              Connect Google Drive →
            </a>
          </span>
        )}

        {/* One-line purpose hint when not yet connected. */}
        {!connected && (
          <span className="text-[11.5px] text-grey/55">
            Watches a Drive folder of fund-universe CSVs.
          </span>
        )}

        {/* Stranded hint: connected but no watch folder chosen yet */}
        {needsFolder && (
          <span className="text-[11.5px] text-golddk">Pick a folder to start watching →</span>
        )}

        {/* Stale connection → reconnect via the shared connect flow (Option A treatment). */}
        {isStale && (
          <span className="inline-flex items-center gap-1.5 text-[11.5px] text-golddk">
            Connection expired
            <a
              href={`${API_BASE}/api/google/connect`}
              className="font-semibold text-aston outline-none hover:underline focus-visible:ring-2 focus-visible:ring-gold"
            >
              Reconnect →
            </a>
          </span>
        )}

        {/* Sync result line */}
        {syncMsg && (
          <span className={cn("text-[11.5px]", sync.isError ? "text-clay" : "text-golddk")}>
            {syncMsg}
          </span>
        )}

        {/* Actions */}
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={() => sync.mutate()}
            disabled={sync.isPending || !connected || !folderId}
            title={
              !connected
                ? "Connect Google Drive to sync"
                : !folderId
                  ? "Choose a universe folder to sync"
                  : undefined
            }
            className="inline-flex items-center gap-1.5 rounded-[10px] bg-aston px-3.5 py-2 text-[12px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:cursor-not-allowed disabled:opacity-50"
          >
            {sync.isPending ? "Syncing…" : "↻ Sync now"}
          </button>
        </div>
      </div>

      {connected && (
        <FolderPicker
          open={pickerOpen}
          onOpenChange={setPickerOpen}
          currentFolderId={folderId}
          setFolder={setFolder}
          title="Choose a universe folder to watch"
          description="New fund-universe CSVs in this Google Drive folder are ingested automatically."
        />
      )}
    </>
  );
}
