"use client";
import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/cn";
import { useSync, useUpload, useDisconnect, useSetFolder, type ConnectionStatus } from "@/lib/api/hooks";
import { problemMessage } from "@/lib/api/problem";
import { FolderPicker } from "@/components/documents/folder-picker";

const API_BASE = process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

function syncedLabel(live: boolean, lastSync: number | null): string {
  if (lastSync === null) return live ? "live" : "—";
  const secs = Math.max(0, Math.round((Date.now() - lastSync) / 1000));
  if (secs < 5) return "synced just now";
  if (secs < 60) return `synced ${secs}s ago`;
  const mins = Math.round(secs / 60);
  return `synced ${mins}m ago`;
}

export function ConnectionBar({
  connection,
  live,
  lastSync,
}: {
  connection: ConnectionStatus | undefined;
  live: boolean;
  lastSync: number | null;
}) {
  const sync = useSync();
  const upload = useUpload();
  const disconnect = useDisconnect();
  const setFolder = useSetFolder();
  const fileInput = useRef<HTMLInputElement>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  // Inline two-step confirm for the destructive disconnect (no dialog component, no
  // window.confirm — the codebase has no two-step-confirm precedent, so this is the minimal
  // swap-in-place pattern). Reset to idle whenever the bar leaves the connected state.
  const [confirmingDisconnect, setConfirmingDisconnect] = useState(false);

  // Re-render the "synced Ns ago" label on a 1s tick.
  const [, setTick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(id);
  }, []);

  const connected = connection?.connected ?? false;
  const folderId = connection?.watch_folder_id ?? null;
  const folder = connection?.watch_folder_name ?? null;
  // Connected but no folder chosen yet — the user is stranded until they pick one.
  const needsFolder = connected && !folderId;

  const syncMsg = sync.data
    ? `+${sync.data.new} new · ${sync.data.updated} updated`
    : sync.isError
      ? "Sync failed"
      : null;

  const uploadMsg = upload.isError ? "Upload failed" : null;
  const disconnectMsg = disconnect.isError
    ? problemMessage(disconnect.error, "Couldn’t disconnect. Please try again.")
    : null;

  return (
    <>
    <div className="flex flex-wrap items-center gap-2.5 rounded-[12px] border border-linen bg-canvas px-4 py-3">
      {/* Drive status pill */}
      {connected ? (
        <span className="inline-flex items-center gap-2 rounded-[10px] border border-linen bg-canvas px-3 py-1.5 text-[12px]">
          <span className="h-2 w-2 rounded-full bg-aston shadow-[0_0_0_3px_rgba(25,78,59,0.14)]" />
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
              Choose folder →
            </button>
          )}

          {/* Disconnect — unobtrusive, clay/danger tone, inline two-step confirm */}
          <span aria-hidden className="text-grey/25">|</span>
          {confirmingDisconnect ? (
            <span className="inline-flex items-center gap-1.5 text-[11px]">
              <span className="font-medium text-clay">Disconnect?</span>
              <button
                type="button"
                onClick={() =>
                  disconnect.mutate(undefined, {
                    // Success unmounts this branch (connected → false); reset so a later
                    // reconnect opens idle. Errors stay in the confirm so the user can retry.
                    onSuccess: () => setConfirmingDisconnect(false),
                  })
                }
                disabled={disconnect.isPending}
                className="font-semibold text-clay underline underline-offset-2 outline-none hover:text-clay/80 focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
              >
                {disconnect.isPending ? "Disconnecting…" : "Yes"}
              </button>
              <button
                type="button"
                onClick={() => setConfirmingDisconnect(false)}
                disabled={disconnect.isPending}
                className="font-medium text-grey/60 outline-none hover:text-grey focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
              >
                Cancel
              </button>
            </span>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmingDisconnect(true)}
              className="text-[11px] font-medium text-clay/80 outline-none hover:text-clay hover:underline focus-visible:ring-2 focus-visible:ring-gold"
            >
              Disconnect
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
            Connect Drive →
          </a>
        </span>
      )}

      {/* Live / synced indicator — only meaningful while connected. */}
      {connected && (
        <span className="inline-flex items-center gap-1.5 text-[11.5px] text-aston/80">
          <span
            className={cn(
              "h-1.5 w-1.5 rounded-full",
              live ? "bg-aston motion-safe:animate-pulse" : "bg-grey/30",
            )}
          />
          {syncedLabel(live, lastSync)}
        </span>
      )}

      {/* Stranded hint: connected but no watch folder chosen yet */}
      {needsFolder && (
        <span className="text-[11.5px] text-golddk">Pick a folder to start watching →</span>
      )}

      {/* Sync result line */}
      {syncMsg && (
        <span className={cn("text-[11.5px]", sync.isError ? "text-clay" : "text-golddk")}>{syncMsg}</span>
      )}
      {uploadMsg && <span className="text-[11.5px] text-clay">{uploadMsg}</span>}
      {disconnectMsg && <span className="text-[11.5px] text-clay">{disconnectMsg}</span>}

      {/* Actions */}
      <div className="ml-auto flex items-center gap-2">
        <button
          type="button"
          onClick={() => sync.mutate()}
          disabled={sync.isPending || !connected || needsFolder}
          title={
            !connected
              ? "Connect Google Drive to sync"
              : needsFolder
                ? "Choose a folder to sync"
                : undefined
          }
          className="inline-flex items-center gap-1.5 rounded-[10px] bg-aston px-3.5 py-2 text-[12px] font-semibold text-canvas outline-none transition-colors hover:bg-forest focus-visible:ring-2 focus-visible:ring-gold disabled:cursor-not-allowed disabled:opacity-50"
        >
          {sync.isPending ? "Syncing…" : "↻ Sync now"}
        </button>

        <button
          type="button"
          onClick={() => fileInput.current?.click()}
          disabled={upload.isPending}
          className="inline-flex items-center gap-1.5 rounded-[10px] border border-linen bg-canvas px-3.5 py-2 text-[12px] font-semibold text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
        >
          {upload.isPending ? "Uploading…" : "↑ Upload"}
        </button>
        <input
          ref={fileInput}
          type="file"
          className="hidden"
          onChange={(e) => {
            const file = e.target.files?.[0];
            if (file) upload.mutate(file);
            e.target.value = "";
          }}
        />
      </div>
    </div>

      {connected && (
        <FolderPicker
          open={pickerOpen}
          onOpenChange={setPickerOpen}
          currentFolderId={folderId}
          setFolder={setFolder}
        />
      )}
    </>
  );
}
