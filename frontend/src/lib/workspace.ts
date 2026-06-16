export type Workspace = "docintel" | "memo";

export interface NavItem {
  href: string;
  label: string;
  /**
   * Path prefixes that should light this item as active. The rail picks the item
   * whose *longest* matching prefix wins, so a deep route
   * (`/universe/{id}/dashboard`) beats a shallow one (`/universe`) and exactly one
   * item is active per route. Omit to fall back to `[href]`.
   */
  match?: string[];
}

export const WORKSPACES: Record<Workspace, {
  label: string; home: string;
  groups: { label: string; items: NavItem[] }[];
}> = {
  docintel: {
    label: "Document Intelligence", home: "/returns",
    groups: [
      { label: "Workspace", items: [
        { href: "/documents", label: "Documents" },
        { href: "/returns", label: "Returns" },
        { href: "/review", label: "Review" },
        { href: "/funds", label: "Funds" },
      ]},
      { label: "Intelligence", items: [
        { href: "/ask", label: "Ask" },
        { href: "/observability", label: "Observability" },
      ]},
    ],
  },
  memo: {
    label: "Memo Builder", home: "/universe",
    groups: [
      { label: "Workspace", items: [
        // Universe owns the list + the dataset detail ONLY — never its sub-tabs.
        { href: "/universe", label: "Universe", match: ["/universe"] },
        // Dashboard owns the redirector, the per-dataset dashboard, and the fund
        // drill-in (it's analytics).
        { href: "/dashboard", label: "Dashboard", match: [
          "/dashboard",
          "/universe/[id]/dashboard",
          "/universe/[id]/funds",
        ] },
        // Mandate owns the redirector, the per-dataset mandate screen, and the
        // draft memo (still the mandate flow).
        { href: "/mandate", label: "Mandate", match: [
          "/mandate",
          "/universe/[id]/mandate",
        ] },
        { href: "/memos", label: "Memos", match: ["/memos"] },
      ]},
      { label: "Intelligence", items: [
        { href: "/observability", label: "Observability" },
      ]},
    ],
  },
};

/* ── Active nav-item matching ───────────────────────────────────────
 * The rail can't use a loose `pathname.startsWith(item.href)`: in the memo
 * workspace the sub-tabs live UNDER `/universe/{id}/...`, so a plain startsWith
 * lights "Universe" for every sub-route. Instead each item declares `match`
 * prefixes (with `[param]` placeholders for dynamic segments) and we pick the
 * item whose longest matching prefix wins — longest-match so a deep route beats
 * a shallow one and exactly one item is ever active.
 */

/** Split a path into non-empty segments ("/a/b/" → ["a","b"]). */
function segments(path: string): string[] {
  return path.split("/").filter(Boolean);
}

/**
 * True when `pattern` is a segment-wise prefix of `pathname`. A `[param]`
 * segment in the pattern matches any single non-empty segment, so
 * "/universe/[id]/dashboard" matches "/universe/abc/dashboard" (and anything
 * nested below it) but not "/universe/abc".
 */
function matchesPrefix(pathname: string, pattern: string): boolean {
  const pathSegs = segments(pathname);
  const patSegs = segments(pattern);
  if (patSegs.length > pathSegs.length) return false;
  for (let i = 0; i < patSegs.length; i += 1) {
    const p = patSegs[i];
    if (p.startsWith("[") && p.endsWith("]")) continue; // dynamic segment: any non-empty value
    if (p !== pathSegs[i]) return false;
  }
  return true;
}

/** The `match` prefixes for an item, defaulting to its own href. */
function itemMatchers(item: NavItem): string[] {
  return item.match ?? [item.href];
}

/**
 * Pick the single nav item that should be active for `pathname` — the item with
 * the longest matching prefix (measured in segments). Returns null when nothing
 * matches (e.g. a route owned by the other workspace). Pure + unit-testable.
 */
export function activeItemForPath<T extends NavItem>(
  pathname: string,
  items: readonly T[],
): T | null {
  let best: T | null = null;
  let bestLen = -1;
  for (const item of items) {
    for (const pattern of itemMatchers(item)) {
      if (!matchesPrefix(pathname, pattern)) continue;
      const len = segments(pattern).length;
      if (len > bestLen) {
        bestLen = len;
        best = item;
      }
    }
  }
  return best;
}

const MEMO_PREFIXES = ["/universe", "/dashboard", "/mandate", "/memos", "/memo"];

/** Deep-link rule: the URL wins; localStorage only breaks ties on shared routes. */
export function workspaceForPath(pathname: string, stored: Workspace | null): Workspace {
  if (MEMO_PREFIXES.some((p) => pathname.startsWith(p))) return "memo";
  const docintelOwn = WORKSPACES.docintel.groups.flatMap((g) => g.items)
    .map((i) => i.href).filter((h) => h !== "/observability");
  if (docintelOwn.some((h) => pathname.startsWith(h))) return "docintel";
  return stored ?? "docintel";
}
