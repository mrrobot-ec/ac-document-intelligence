import { expect, test, type Page } from "@playwright/test";

/**
 * Memo Builder (Dashboard + Mandate + Memo/Audit) e2e against the real seeded API
 * (dev API on :8000, CORS allowing this test's :3137 origin). Preconditions, both
 * from docs/runbooks/local-dev.md:
 *   1. `tools/seed_universe_demo.py` — the cleaned demo universe is `ready`.
 *   2. `tools/seed_memo_demo.py` — ONE demo mandate (gate fund Ironwood Credit
 *      fails liquidity; short-track Umberton fails min_track) + ONE memo with a
 *      surviving `mismatch` claim, generated through the real MemoService.
 *
 * The dashboard/fund/mandate tests drive the cleaned demo dataset; the memo tests
 * drive whatever seeded memo the list surfaces (one, here). Selectors mirror the
 * house conventions in universe.spec.ts (role queries, networkidle waits, 1440px).
 */

const CLEANED_NAME = "Demo universe — cleaned (2016-2026)";
const GATE_FUND = "Ironwood Credit Fund";

/** Resolve the cleaned demo dataset's id from the universe list (no hard-coded uuid). */
async function cleanedDatasetId(page: Page): Promise<string> {
  await page.goto("/universe");
  await page.waitForLoadState("networkidle");
  const link = page.getByRole("link", { name: CLEANED_NAME });
  await link.first().waitFor({ timeout: 20000 });
  const href = await link.first().getAttribute("href");
  const id = href?.split("/universe/")[1]?.split(/[/?#]/)[0];
  expect(id, "cleaned demo dataset must be present (run seed_universe_demo)").toBeTruthy();
  return id as string;
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
});

test("/dashboard redirects into the most-recent ready universe's dashboard", async ({ page }) => {
  await page.goto("/dashboard");
  // The redirector replaces into /universe/{id}/dashboard once a ready dataset loads.
  await expect(page).toHaveURL(/\/universe\/[0-9a-f-]+\/dashboard$/, { timeout: 20000 });
  await expect(page.getByRole("heading", { level: 1 })).toBeVisible();
});

test("dashboard: metrics table renders with benchmark badge + sortable aria-sort header", async ({ page }) => {
  const id = await cleanedDatasetId(page);
  await page.goto(`/universe/${id}/dashboard`);
  await page.waitForLoadState("networkidle");

  // Benchmark badge: "<series> · <source> · <window>" (seeded yahoo S&P 500 TR).
  await expect(page.getByText(/SP500TR\s*·\s*yahoo/)).toBeVisible({ timeout: 20000 });
  // rf note (rf=0 — no FRED key in the demo).
  await expect(page.getByText(/rf=0/i)).toBeVisible();

  // The metrics table: the funds column header is a sortable button; the table carries
  // aria-sort on its headers (default sort is on the first metric column, descending).
  const table = page.locator("table").first();
  await expect(table.locator("tbody tr")).toHaveCount(25, { timeout: 20000 });
  await expect(page.getByText(GATE_FUND).first()).toBeVisible();

  // Column headers render DISPLAY LABELS (CAGR/Vol/Sharpe…), never the backend's raw snake_case
  // keys, and a percent-shaped metric prints as a percent (regression guard for the metrics-table
  // label + percent-formatting fix). The raw keys must never leak into the UI.
  for (const label of ["CAGR", "Vol", "Sharpe", "MaxDD"]) {
    await expect(table.getByRole("button", { name: new RegExp(`^${label}`) }).first()).toBeVisible();
  }
  await expect(table.getByText(/annualized_return|annualized_vol|pct_positive/i)).toHaveCount(0);
  // a CAGR/Vol/MaxDD cell prints a signed 1dp percent (e.g. "+7.3%" / "-16.2%"), not a bare ratio.
  await expect(table.locator("tbody").getByText(/[+-]\d+\.\d%/).first()).toBeVisible();

  // At least one header is actively sorted (aria-sort=descending by default).
  await expect(page.locator('th[aria-sort="descending"]').first()).toBeVisible();

  // Clicking the Fund header toggles its aria-sort to a directional value. Use exact match —
  // the per-row fund-name cells are also buttons whose accessible names contain "Fund".
  const fundHeaderButton = page.getByRole("button", { name: "Fund", exact: true });
  const fundHeader = page.locator("th", { has: fundHeaderButton });
  await fundHeaderButton.click();
  await expect(fundHeader).toHaveAttribute("aria-sort", /ascending|descending/);

  await page.screenshot({ path: "tests/e2e/memo-dashboard.png", fullPage: true });
});

test("fund drill-in: two recharts SVGs + the monthly heatmap grid", async ({ page }) => {
  const id = await cleanedDatasetId(page);
  await page.goto(`/universe/${id}/dashboard`);
  await page.waitForLoadState("networkidle");

  // Drill into the first fund row.
  await page.locator("tbody tr").first().click();
  await expect(page).toHaveURL(new RegExp(`/universe/${id}/funds/[0-9a-f-]+$`), { timeout: 20000 });

  // KPI cards + the two charts (growth-of-$1000 line, drawdown area) render as recharts SVGs.
  await expect(page.getByRole("heading", { name: "Growth of $1,000" })).toBeVisible({ timeout: 20000 });
  await expect(page.getByRole("heading", { name: "Drawdown" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Monthly returns" })).toBeVisible();
  const svgs = page.locator(".recharts-surface");
  await expect.poll(async () => svgs.count(), { timeout: 20000 }).toBeGreaterThanOrEqual(2);

  // The heatmap is a CSS grid with month labels (Jan..Dec) — assert a couple are present.
  await expect(page.getByText("Jan", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Dec", { exact: true }).first()).toBeVisible();

  await page.screenshot({ path: "tests/e2e/memo-fund-drilldown.png", fullPage: true });
});

test("mandate: form → screen → gate fund fails with effective-liquidity + shortlist score bars", async ({ page }) => {
  const id = await cleanedDatasetId(page);
  await page.goto(`/universe/${id}/mandate`);
  await page.waitForLoadState("networkidle");

  // Configure the demo mandate: max liquidity bucket = within a quarter, min track 12 months.
  await page.getByLabel("Max liquidity bucket").selectOption("liquid_quarter");
  await page.getByLabel("Min track (months)").fill("12");
  await page.getByRole("button", { name: /run screening/i }).click();

  // Results render in-place (no nav): the pass/fail matrix appears.
  await expect(page.getByRole("heading", { name: "Pass / fail matrix" })).toBeVisible({ timeout: 20000 });

  // The gate fund row fails; expanding it shows the verbatim effective-liquidity explanation.
  const gateRow = page.locator("tr", { hasText: GATE_FUND }).first();
  await expect(gateRow).toBeVisible();
  await expect(gateRow.getByText("Fail")).toBeVisible();
  await gateRow.click();
  // The expanded reasons render the verbatim effective-liquidity explanation. Scope to the
  // explanation paragraph (a bare /illiquid/i also matches the hidden <option> in the form).
  const explanation = page.getByText(/redemption window/i).first();
  await expect(explanation).toBeVisible();
  await expect(explanation).toContainText(/illiquid/i);

  // The shortlist renders with 0–100 gold score bars (rounded gold fills).
  await expect(page.getByRole("heading", { name: "Shortlist" })).toBeVisible();
  await expect(page.locator("div.bg-gold").first()).toBeVisible();

  await page.screenshot({ path: "tests/e2e/memo-mandate-results.png", fullPage: true });
});

test("memo audit: mismatch survives, claim marker opens drawer with evidence, sort toggles, export downloads", async ({ page }) => {
  // The memos list surfaces the seeded memo.
  await page.goto("/memos");
  await page.waitForLoadState("networkidle");
  const memoLink = page.getByRole("link", { name: /IC memo ·/ }).first();
  await memoLink.waitFor({ timeout: 20000 });
  await memoLink.click();

  await expect(page).toHaveURL(/\/memos\/[0-9a-f-]+$/, { timeout: 20000 });
  await expect(page.getByRole("heading", { name: "IC memo" })).toBeVisible({ timeout: 20000 });

  // Stats headline shows ≥1 mismatch (the surviving wrong number).
  const mismatchChip = page.locator("span", { hasText: /^\d+\s*Mismatch$/ }).first();
  await expect(mismatchChip).toBeVisible();
  const mismatchCount = Number.parseInt((await mismatchChip.locator(".tnum").textContent())?.trim() ?? "0", 10);
  expect(mismatchCount).toBeGreaterThanOrEqual(1);

  // Open the all-claims table and click the mismatch (clay/loud) claim marker.
  // The loud markers are filled clay (bg-clay text-canvas) — distinct from the others.
  await expect(page.getByRole("heading", { name: /All claims/ })).toBeVisible();
  const loudMarker = page.locator("button.bg-clay").first();
  await expect(loudMarker).toBeVisible({ timeout: 20000 });
  await loudMarker.click();

  // The drawer opens with the claim's resolved evidence (a fact card) + verifier detail.
  const drawer = page.getByRole("dialog");
  await expect(drawer).toBeVisible();
  // Exact match on the evidence-card label — the mismatch banner copy also contains "computed fact".
  await expect(drawer.getByText("Computed fact", { exact: true })).toBeVisible();
  await expect(drawer.getByText("Verifier detail", { exact: true })).toBeVisible();
  // The mismatch banner explains the surviving-by-design discrepancy.
  await expect(drawer.getByText(/does not match the computed fact within tolerance/i)).toBeVisible();
  await page.screenshot({ path: "tests/e2e/memo-audit.png", fullPage: true });

  // Close the drawer, then toggle the all-claims sort (worst-first ↔ reading order).
  await drawer.getByRole("button", { name: "Close" }).click();
  await expect(drawer).toBeHidden();
  await page.getByRole("button", { name: "Reading order" }).click();
  await expect(page.getByRole("button", { name: "Reading order" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Worst first" }).click();
  await expect(page.getByRole("button", { name: "Worst first" })).toHaveAttribute("aria-pressed", "true");

  // Export Markdown → a non-empty download.
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Markdown" }).click();
  const download = await downloadPromise;
  expect(download.suggestedFilename()).toMatch(/^memo-[0-9a-f]+\.md$/);
  const path = await download.path();
  const { size } = await import("node:fs").then((fs) => fs.promises.stat(path));
  expect(size).toBeGreaterThan(0);
});
