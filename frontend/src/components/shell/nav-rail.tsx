"use client";
import { useState, useSyncExternalStore } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { cn } from "@/lib/cn";
import { useReviewStats } from "@/lib/api/hooks";
import { activeItemForPath, WORKSPACES, workspaceForPath, type Workspace } from "@/lib/workspace";

const STORAGE_KEY = "ac-workspace";

function parseStored(v: string | null): Workspace | null {
  return v === "docintel" || v === "memo" ? v : null;
}

/* localStorage as an external store, read via useSyncExternalStore so the
 * stored workspace stays SSR-safe: getServerSnapshot returns null, so the
 * server render and the first client render both compute
 * workspaceForPath(pathname, null) — deterministic, no hydration mismatch.
 * The real stored value is reconciled after hydration and only ever changes
 * the result for shared/unowned routes (the URL wins everywhere else). */
const listeners = new Set<() => void>();
function emit() {
  for (const l of listeners) l();
}
const workspaceStore = {
  subscribe(cb: () => void) {
    listeners.add(cb);
    if (typeof window !== "undefined") window.addEventListener("storage", cb);
    return () => {
      listeners.delete(cb);
      if (typeof window !== "undefined") window.removeEventListener("storage", cb);
    };
  },
  getSnapshot(): string | null {
    return typeof window === "undefined" ? null : window.localStorage.getItem(STORAGE_KEY);
  },
  getServerSnapshot(): string | null {
    return null;
  },
  set(next: Workspace) {
    if (typeof window !== "undefined") window.localStorage.setItem(STORAGE_KEY, next);
    emit();
  },
};

export function NavRail() {
  const pathname = usePathname();
  const router = useRouter();
  const storedRaw = useSyncExternalStore(
    workspaceStore.subscribe,
    workspaceStore.getSnapshot,
    workspaceStore.getServerSnapshot,
  );
  const stored = parseStored(storedRaw);
  const [open, setOpen] = useState(false);

  // Unresolved review items drive the Review nav badge (docintel only). Read from
  // the shared review-stats query; on error/loading `data` is undefined → 0, so the
  // badge silently stays hidden rather than flashing a spinner or error.
  const reviewStats = useReviewStats();
  const reviewCount = reviewStats.data?.unresolved ?? 0;

  const ws = workspaceForPath(pathname, stored);
  const active = WORKSPACES[ws];
  // Exactly one nav item is active per route: the item whose longest declared
  // prefix matches (longest-match-wins). Computed across every item in the
  // workspace so sub-tabs under /universe/{id}/... beat the Universe item.
  const activeItem = activeItemForPath(
    pathname,
    active.groups.flatMap((g) => g.items),
  );

  function selectWorkspace(next: Workspace) {
    workspaceStore.set(next);
    setOpen(false);
    router.push(WORKSPACES[next].home);
  }

  return (
    <nav aria-label="Primary" className="flex h-full w-[200px] shrink-0 flex-col gap-6 bg-forest px-3 py-5 text-linen">
      <div
        className="relative"
        onKeyDown={(e) => {
          if (e.key === "Escape") setOpen(false);
        }}
        onBlur={(e) => {
          if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(false);
        }}
      >
        <div className="flex items-center gap-2.5 px-1">
          <Link href={active.home} aria-label={`${active.label} home`} className="outline-none focus-visible:ring-2 focus-visible:ring-gold rounded-[9px]">
            <span className="grid h-[34px] w-[34px] place-items-center rounded-[9px] bg-gold font-serif text-[17px] font-medium text-forest">
              AC
            </span>
          </Link>
          <button
            type="button"
            aria-expanded={open}
            aria-haspopup="menu"
            aria-controls="workspace-switcher"
            onClick={() => setOpen((v) => !v)}
            className="flex min-w-0 flex-1 items-center justify-between gap-1 rounded-[8px] py-0.5 pr-1 text-left leading-tight outline-none transition-colors hover:bg-aston/30 focus-visible:ring-2 focus-visible:ring-gold"
          >
            <span className="min-w-0">
              <span className="block font-serif text-[15px] text-linen">AC</span>
              <span className="eyebrow !text-linen/55 block truncate">{active.label}</span>
            </span>
            <span aria-hidden className={cn("text-[10px] text-linen/45 transition-transform", open && "rotate-180")}>▾</span>
          </button>
        </div>
        {open && (
          <div
            id="workspace-switcher"
            role="menu"
            aria-label="Switch workspace"
            className="absolute left-1 top-full z-10 mt-1 flex w-max min-w-full max-w-[260px] flex-col gap-0.5 rounded-[9px] border border-linen/10 bg-forest p-1 shadow-lg"
          >
            {(Object.keys(WORKSPACES) as Workspace[]).map((key) => {
              const w = WORKSPACES[key];
              const isActive = key === ws;
              return (
                <button
                  key={key}
                  type="button"
                  role="menuitemradio"
                  aria-checked={isActive}
                  onClick={() => selectWorkspace(key)}
                  className={cn(
                    "flex items-center justify-between gap-2 rounded-[7px] px-2.5 py-1.5 text-left text-[13px] outline-none transition-colors",
                    "focus-visible:ring-2 focus-visible:ring-gold",
                    isActive ? "bg-aston text-linen" : "text-linen/80 hover:bg-aston/30",
                  )}
                >
                  <span className="truncate">{w.label}</span>
                  {isActive && <span aria-hidden className="text-gold">✓</span>}
                </button>
              );
            })}
          </div>
        )}
      </div>
      {active.groups.map((g) => (
        <div key={g.label} className="flex flex-col gap-1">
          <span className="eyebrow !text-linen/45 px-2">{g.label}</span>
          {g.items.map((it) => {
            const isActive = it === activeItem;
            return (
              <Link
                key={it.href}
                href={it.href}
                className={cn(
                  "relative rounded-[8px] px-3 py-2 text-[13px] outline-none transition-colors",
                  "focus-visible:ring-2 focus-visible:ring-gold",
                  isActive ? "bg-aston text-linen" : "text-linen/80 hover:bg-aston/30",
                )}
              >
                {isActive && (
                  <span className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-full bg-gold" />
                )}
                <span className="flex items-center justify-between">
                  {it.label}
                  {ws === "docintel" && it.label === "Review" && reviewCount > 0 && (
                    <span className="rounded-full bg-clay px-1.5 py-0.5 text-[10px] font-semibold text-linen">
                      {reviewCount}
                    </span>
                  )}
                </span>
              </Link>
            );
          })}
        </div>
      ))}
    </nav>
  );
}
