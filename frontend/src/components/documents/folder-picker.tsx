"use client";
import { useEffect, useMemo, useRef, useState } from "react";
import type { UseMutationResult } from "@tanstack/react-query";
import * as Dialog from "@radix-ui/react-dialog";
import { cn } from "@/lib/cn";
import { problemMessage } from "@/lib/api/problem";
import { useFolders, type DriveFolder } from "@/lib/api/hooks";
import {
  GROUP_LETTERS,
  groupFolders,
  matchesFolder,
  presentGroupKeys,
  sortFolders,
} from "@/lib/folders";

/**
 * Drive folder picker — a focused modal launched from a connection bar.
 *
 * Fetches the connected account's folders on open (deferred via `useFolders`'s
 * `enabled`) and POSTs the chosen folder via the `setFolder` mutation handed in
 * by the caller. Both callers reuse the SAME connection-level folder list
 * (`GET /api/google/folders`) but POST to different targets: Documents →
 * `useSetFolder` (the watched ingestion folder), Universe → `useSetUniverseFolder`
 * (the watched fund-universe CSV folder). The mutation owns its own success
 * invalidation, so the right bar flips to "· <folder>".
 *
 * The owner can have hundreds of folders, so the list is searchable and indexed
 * A–Z. Default view groups folders under sticky `#`/A–Z headers with a vertical
 * letter rail (iOS-contacts style, pinned to the right of the scroll area — it
 * fits this narrow modal better than a horizontal strip). Typing a query
 * switches to a flat filtered list (rail disabled) with an "N of M" count.
 *
 * Handles every load state explicitly: loading, error (problem-details shape),
 * an empty folder list, and an empty *search* result.
 */
export function FolderPicker({
  open,
  onOpenChange,
  currentFolderId,
  setFolder,
  title = "Choose a folder to watch",
  description = "New files in this Google Drive folder are ingested automatically.",
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Highlight the folder already being watched, if any. */
  currentFolderId?: string | null;
  /**
   * The "set watched folder" mutation. Both Documents (`useSetFolder`) and
   * Universe (`useSetUniverseFolder`) expose the identical shape, so the picker
   * stays target-agnostic — it just calls `.mutate(folder)`.
   */
  setFolder: UseMutationResult<DriveFolder, Error, DriveFolder>;
  /** Modal title — defaults to the Documents wording. */
  title?: string;
  /** Modal sub-line — defaults to the Documents wording. */
  description?: string;
}) {
  // Only fetch while the modal is open.
  const folders = useFolders(open);

  // The row mid-flight, so we can show a spinner on the right one and disable peers.
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [query, setQuery] = useState("");

  // Scroll container + per-group header refs so the rail can jump to a letter by
  // scrolling WITHIN this div (not the page).
  const scrollRef = useRef<HTMLDivElement>(null);
  const headerRefs = useRef<Map<string, HTMLElement>>(new Map());

  // The setFolder mutation is owned by the parent connection bar and reused
  // across opens, so a prior failure's error/data lingers on the mutation object.
  // Reset that external (react-query) state when the picker (re)opens, so a stale
  // error banner from a previous attempt doesn't show on reopen (R7-F8). (Local
  // `query` is already cleared on close; `pendingId` clears on settle.)
  const resetFolder = setFolder.reset;
  useEffect(() => {
    if (open) resetFolder();
  }, [open, resetFolder]);

  // Stable identity so the memos below don't recompute on every render.
  const allFolders = useMemo(() => folders.data ?? [], [folders.data]);
  const searching = query.trim() !== "";

  // Flat, sorted, filtered list for the search view.
  const filtered = useMemo(
    () => sortFolders(allFolders).filter((f) => matchesFolder(f, query)),
    [allFolders, query],
  );
  // Grouped view for the default (no-query) state.
  const groups = useMemo(() => groupFolders(allFolders), [allFolders]);
  const present = useMemo(() => presentGroupKeys(allFolders), [allFolders]);

  function choose(folder: DriveFolder) {
    if (setFolder.isPending) return;
    setPendingId(folder.folder_id);
    setFolder.mutate(folder, {
      onSuccess: () => {
        setPendingId(null);
        onOpenChange(false);
      },
      onError: () => setPendingId(null),
    });
  }

  function jumpTo(letter: string) {
    headerRefs.current.get(letter)?.scrollIntoView({ block: "start" });
  }

  const hasFolders = allFolders.length > 0;
  const showList = !folders.isLoading && !folders.error && hasFolders;

  return (
    <Dialog.Root
      open={open}
      onOpenChange={(next) => {
        if (setFolder.isPending) return;
        if (!next) setQuery(""); // reset search when the modal closes
        onOpenChange(next);
      }}
    >
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-forest/25 data-[state=open]:[animation:overlay-in_150ms_ease]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 flex max-h-[80vh] w-[440px] max-w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 flex-col rounded-[14px] border border-linen bg-canvas text-grey shadow-2xl outline-none data-[state=open]:[animation:overlay-in_150ms_ease]">
          {/* Header */}
          <div className="flex items-start justify-between border-b border-linen px-5 py-4">
            <div>
              <Dialog.Title className="font-serif text-[16px] font-medium text-forest">
                {title}
              </Dialog.Title>
              <Dialog.Description className="mt-0.5 text-[12px] text-grey/60">
                {description}
              </Dialog.Description>
            </div>
            <Dialog.Close
              aria-label="Close"
              disabled={setFolder.isPending}
              className="rounded p-1 text-[13px] text-grey/50 outline-none hover:text-grey focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-40"
            >
              ✕
            </Dialog.Close>
          </div>

          {/* Search — only once there's a list to filter. */}
          {showList && (
            <div className="border-b border-linen px-3 py-2.5">
              <div className="relative">
                <span
                  aria-hidden
                  className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[13px] text-grey/40"
                >
                  ⌕
                </span>
                <input
                  // Intentional autofocus: the picker exists to find a folder fast.
                  autoFocus
                  type="text"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Search folders…"
                  aria-label="Search folders"
                  className="w-full rounded-[10px] border border-linen bg-paper/40 py-2 pl-8 pr-8 text-[13px] text-forest outline-none placeholder:text-grey/40 focus-visible:border-aston/40 focus-visible:ring-2 focus-visible:ring-gold"
                />
                {searching && (
                  <button
                    type="button"
                    onClick={() => setQuery("")}
                    aria-label="Clear search"
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-1 text-[13px] text-grey/45 outline-none hover:text-grey focus-visible:ring-2 focus-visible:ring-gold"
                  >
                    ✕
                  </button>
                )}
              </div>
              {searching && (
                <p className="mt-1.5 px-1 text-[11px] text-grey/55">
                  {filtered.length} of {allFolders.length} folders
                </p>
              )}
            </div>
          )}

          {/* Body */}
          <div className="flex min-h-0 flex-1">
            <div ref={scrollRef} className="min-h-0 flex-1 overflow-auto px-3 py-3">
              {folders.isLoading ? (
                <PickerNote>Loading folders…</PickerNote>
              ) : folders.error ? (
                <PickerError
                  message={problemMessage(folders.error, "Couldn’t load your Drive folders.")}
                  onRetry={() => void folders.refetch()}
                  retrying={folders.isFetching}
                />
              ) : !hasFolders ? (
                <EmptyFolders
                  onRefresh={() => void folders.refetch()}
                  refreshing={folders.isFetching}
                />
              ) : searching ? (
                filtered.length === 0 ? (
                  <NoMatches onClear={() => setQuery("")} />
                ) : (
                  <ul className="flex flex-col gap-1">
                    {filtered.map((f) => (
                      <FolderRow
                        key={f.folder_id}
                        folder={f}
                        isCurrent={f.folder_id === currentFolderId}
                        isPending={pendingId === f.folder_id}
                        disabled={setFolder.isPending}
                        onChoose={choose}
                      />
                    ))}
                  </ul>
                )
              ) : (
                <div className="flex flex-col gap-2">
                  {groups.map((group) => (
                    <section key={group.key} aria-label={`Folders under ${group.key}`}>
                      <h3
                        ref={(el) => {
                          if (el) headerRefs.current.set(group.key, el);
                          else headerRefs.current.delete(group.key);
                        }}
                        className="sticky top-0 z-10 bg-canvas/95 px-2 py-1 text-[11px] font-semibold uppercase tracking-wide text-gold backdrop-blur-sm"
                      >
                        {group.key}
                      </h3>
                      <ul className="flex flex-col gap-1">
                        {group.folders.map((f) => (
                          <FolderRow
                            key={f.folder_id}
                            folder={f}
                            isCurrent={f.folder_id === currentFolderId}
                            isPending={pendingId === f.folder_id}
                            disabled={setFolder.isPending}
                            onChoose={choose}
                          />
                        ))}
                      </ul>
                    </section>
                  ))}
                </div>
              )}
            </div>

            {/* Letter rail — only in the grouped (non-search) view with folders. */}
            {showList && !searching && (
              <nav
                aria-label="Jump to letter"
                className="flex shrink-0 select-none flex-col items-center justify-center gap-px py-3 pr-2 pl-0.5"
              >
                {GROUP_LETTERS.map((letter) => {
                  const enabled = present.has(letter);
                  return (
                    <button
                      key={letter}
                      type="button"
                      disabled={!enabled}
                      onClick={() => jumpTo(letter)}
                      aria-label={`Jump to ${letter}`}
                      className={cn(
                        "h-[14px] w-[14px] rounded text-[9.5px] font-semibold leading-[14px] outline-none transition-colors focus-visible:ring-2 focus-visible:ring-gold",
                        enabled
                          ? "text-aston hover:bg-linen/70 hover:text-forest"
                          : "cursor-default text-grey/25",
                      )}
                    >
                      {letter}
                    </button>
                  );
                })}
              </nav>
            )}
          </div>

          {/* Footer: surface a mutation failure without losing the list */}
          {setFolder.isError && (
            <div className="border-t border-linen px-5 py-2.5 text-[12px] text-clay">
              {problemMessage(setFolder.error, "Couldn’t set that folder.")}
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function FolderRow({
  folder,
  isCurrent,
  isPending,
  disabled,
  onChoose,
}: {
  folder: DriveFolder;
  isCurrent: boolean;
  isPending: boolean;
  disabled: boolean;
  onChoose: (folder: DriveFolder) => void;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={() => onChoose(folder)}
        disabled={disabled}
        aria-current={isCurrent}
        className={cn(
          "flex w-full items-center gap-2.5 rounded-[10px] border px-3 py-2.5 text-left text-[13px] outline-none transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-gold disabled:cursor-not-allowed",
          isCurrent ? "border-aston/40 bg-aston/[0.06]" : "border-transparent hover:bg-linen/60",
          disabled && !isPending && "opacity-50",
        )}
      >
        <span aria-hidden className="text-[14px] text-gold">
          ▸
        </span>
        <span className="min-w-0 flex-1 truncate font-medium text-forest">{folder.name}</span>
        {isCurrent && !isPending && (
          <span className="shrink-0 text-[10.5px] font-semibold text-aston">current</span>
        )}
        {isPending && <span className="shrink-0 text-[11px] text-grey/55">Setting…</span>}
      </button>
    </li>
  );
}

function PickerNote({ children }: { children: React.ReactNode }) {
  return <div className="px-2 py-6 text-center text-[13px] text-grey/50">{children}</div>;
}

function NoMatches({ onClear }: { onClear: () => void }) {
  return (
    <div className="grid place-items-center px-4 py-10 text-center">
      <div className="font-serif text-[15px] text-forest">No folders match</div>
      <button
        type="button"
        onClick={onClear}
        className="mt-2 text-[12.5px] font-semibold text-aston outline-none hover:text-forest focus-visible:ring-2 focus-visible:ring-gold"
      >
        Clear search
      </button>
    </div>
  );
}

function PickerError({
  message,
  onRetry,
  retrying,
}: {
  message: string;
  onRetry: () => void;
  retrying: boolean;
}) {
  return (
    <div className="m-1 rounded-[10px] border border-clay/30 bg-clay/[0.06] px-4 py-4 text-[12.5px] text-clay">
      <p>{message}</p>
      <button
        type="button"
        onClick={onRetry}
        disabled={retrying}
        className="mt-2.5 font-semibold text-aston outline-none hover:text-forest focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
      >
        {retrying ? "Retrying…" : "Try again →"}
      </button>
    </div>
  );
}

function EmptyFolders({ onRefresh, refreshing }: { onRefresh: () => void; refreshing: boolean }) {
  return (
    <div className="grid place-items-center px-4 py-10 text-center">
      <div className="font-serif text-[15px] text-forest">No folders found</div>
      <p className="mt-1 max-w-xs text-[12.5px] text-grey/55">
        Create a folder in Google Drive, then refresh to pick it here.
      </p>
      <button
        type="button"
        onClick={onRefresh}
        disabled={refreshing}
        className="mt-3 rounded-[9px] border border-linen bg-canvas px-3.5 py-1.5 text-[12px] font-semibold text-aston outline-none transition-colors hover:bg-linen/50 focus-visible:ring-2 focus-visible:ring-gold disabled:opacity-50"
      >
        {refreshing ? "Refreshing…" : "↻ Refresh"}
      </button>
    </div>
  );
}
