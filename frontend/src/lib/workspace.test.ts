import { describe, expect, it } from "vitest";
import { activeItemForPath, WORKSPACES, workspaceForPath } from "@/lib/workspace";

const memoItems = WORKSPACES.memo.groups.flatMap((g) => g.items);
const docintelItems = WORKSPACES.docintel.groups.flatMap((g) => g.items);

describe("workspaceForPath", () => {
  it("a /universe deep-link is memo regardless of the stored workspace", () => {
    expect(workspaceForPath("/universe/abc", null)).toBe("memo");
    expect(workspaceForPath("/universe/abc", "docintel")).toBe("memo");
    expect(workspaceForPath("/universe/abc", "memo")).toBe("memo");
  });

  it("the memo workspace's new deep-links (dashboard/mandate/memos/memo) are memo", () => {
    expect(workspaceForPath("/dashboard", null)).toBe("memo");
    expect(workspaceForPath("/universe/abc/dashboard", null)).toBe("memo");
    expect(workspaceForPath("/mandate", "docintel")).toBe("memo");
    expect(workspaceForPath("/universe/abc/mandate", null)).toBe("memo");
    expect(workspaceForPath("/memos", "docintel")).toBe("memo");
    expect(workspaceForPath("/memos/abc", null)).toBe("memo");
    expect(workspaceForPath("/memo/abc", null)).toBe("memo");
  });

  it("a docintel-owned route is docintel regardless of the stored workspace", () => {
    expect(workspaceForPath("/returns", null)).toBe("docintel");
    expect(workspaceForPath("/returns", "memo")).toBe("docintel");
    expect(workspaceForPath("/returns", "docintel")).toBe("docintel");
  });

  it("the shared /observability route follows the stored workspace when it is memo", () => {
    expect(workspaceForPath("/observability", "memo")).toBe("memo");
  });

  it("the shared /observability route defaults to docintel with no stored value", () => {
    expect(workspaceForPath("/observability", null)).toBe("docintel");
  });

  it("an unowned route (/) follows the stored workspace", () => {
    expect(workspaceForPath("/", "memo")).toBe("memo");
    expect(workspaceForPath("/", null)).toBe("docintel");
  });
});

describe("WORKSPACES", () => {
  it("each workspace home points at its own first item", () => {
    expect(WORKSPACES.docintel.home).toBe("/returns");
    expect(WORKSPACES.memo.home).toBe("/universe");
  });

  it("the memo workspace exposes the dashboard/mandate/memos nav items", () => {
    const hrefs = WORKSPACES.memo.groups.flatMap((g) => g.items).map((i) => i.href);
    expect(hrefs).toEqual(
      expect.arrayContaining(["/universe", "/dashboard", "/mandate", "/memos"]),
    );
  });
});

describe("activeItemForPath (memo workspace — exactly one active item per route)", () => {
  const activeHref = (pathname: string) => activeItemForPath(pathname, memoItems)?.href ?? null;

  // The original bug: every /universe/... route lit "Universe" because the rail
  // used a loose startsWith. Each real route must light EXACTLY its own sub-tab.
  it.each([
    // Universe owns the list + the dataset detail ONLY.
    ["/universe", "/universe"],
    ["/universe/abc", "/universe"],
    // Dashboard owns its redirector, the per-dataset dashboard, and the fund drill-in.
    ["/dashboard", "/dashboard"],
    ["/universe/abc/dashboard", "/dashboard"],
    ["/universe/abc/funds/f1", "/dashboard"],
    // Mandate owns its redirector, the per-dataset mandate, and the draft memo.
    ["/mandate", "/mandate"],
    ["/universe/abc/mandate", "/mandate"],
    ["/universe/abc/mandate/m1/draft", "/mandate"],
    // Memos.
    ["/memos", "/memos"],
    ["/memos/abc", "/memos"],
    // Shared.
    ["/observability", "/observability"],
  ])("%s lights %s (and nothing else)", (pathname, expected) => {
    expect(activeHref(pathname)).toBe(expected);
  });

  it("a /universe sub-tab does NOT light the Universe item (the original bug)", () => {
    expect(activeHref("/universe/abc/dashboard")).not.toBe("/universe");
    expect(activeHref("/universe/abc/mandate")).not.toBe("/universe");
    expect(activeHref("/universe/abc/funds/f1")).not.toBe("/universe");
    expect(activeHref("/universe/abc/mandate/m1/draft")).not.toBe("/universe");
  });

  it("the dataset detail still lights Universe (it is not a sub-tab)", () => {
    expect(activeHref("/universe/abc")).toBe("/universe");
  });

  it("longest-prefix wins so a deep route never ties back to a shallow item", () => {
    // /universe (1 seg) and /universe/[id]/dashboard (3 segs) both 'could' match
    // the dashboard route's ancestry; the deeper one must win.
    expect(activeHref("/universe/abc/dashboard")).toBe("/dashboard");
  });
});

describe("activeItemForPath (docintel workspace — flat routes incl. nested ids)", () => {
  const activeHref = (pathname: string) => activeItemForPath(pathname, docintelItems)?.href ?? null;

  it.each([
    ["/documents", "/documents"],
    ["/returns", "/returns"],
    ["/review", "/review"],
    ["/funds", "/funds"],
    ["/funds/abc", "/funds"], // fund drill-in lights Funds
    ["/ask", "/ask"],
    ["/observability", "/observability"],
  ])("%s lights %s", (pathname, expected) => {
    expect(activeHref(pathname)).toBe(expected);
  });
});
