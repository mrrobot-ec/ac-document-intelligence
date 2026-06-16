import { expect, test, type Page } from "@playwright/test";

/**
 * Universe (Memo Builder) e2e against the real seeded API (dev API on :8000,
 * CORS allowing this test's :3137 origin). Precondition: the backend is running
 * and `tools/seed_universe_demo.py` has been run, so the dirty/cleaned demo pair
 * exists (blocked + validated). See docs/runbooks/local-dev.md.
 */

const DIRTY_NAME = "Demo universe — dirty (2016-2026)";
const CLEANED_NAME = "Demo universe — cleaned (2016-2026)";

/** Open the rail's workspace switcher and pick a workspace by label. */
async function switchWorkspace(page: Page, label: string): Promise<void> {
  // The monogram header is the switcher trigger (aria-haspopup="menu"). Scope to
  // the rail: the Next.js Dev Tools button also exposes aria-haspopup="menu".
  const rail = page.getByRole("navigation", { name: "Primary" });
  await rail.locator('button[aria-haspopup="menu"]').click();
  await page.getByRole("menu", { name: "Switch workspace" }).waitFor();
  await page.getByRole("menuitemradio", { name: label }).click();
}

/** The row link in the dataset table for a dataset of the given name. */
function datasetLink(page: Page, name: string) {
  return page.getByRole("link", { name });
}

test.beforeEach(async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
});

test("switcher navigates from Doc Intelligence to Memo Builder", async ({ page }) => {
  await page.goto("/returns");
  await expect(page.getByText("Document Intelligence")).toBeVisible();

  await switchWorkspace(page, "Memo Builder");

  await expect(page).toHaveURL(/\/universe$/);
  await expect(page.getByRole("heading", { name: "Universe" })).toBeVisible();

  // Rail in Memo Builder mode: Universe + Observability only — none of A's items.
  const rail = page.getByRole("navigation", { name: "Primary" });
  await expect(rail.getByRole("link", { name: "Universe" })).toBeVisible();
  await expect(rail.getByRole("link", { name: "Observability" })).toBeVisible();
  for (const gone of ["Documents", "Returns", "Review", "Funds", "Ask"]) {
    await expect(rail.getByRole("link", { name: gone, exact: true })).toHaveCount(0);
  }
});

test("dataset list shows both seeded datasets with Blocked + Ready chips", async ({ page }) => {
  await page.goto("/universe");
  await page.waitForLoadState("networkidle");
  await datasetLink(page, DIRTY_NAME).waitFor({ timeout: 20000 });

  // Each row carries its status chip; scope the chip text to the dataset's row. The cleaned
  // demo now computes metrics end-to-end (B3) so it reaches `ready` ("Ready"), not "Validated".
  const dirtyRow = page.locator("tr", { has: datasetLink(page, DIRTY_NAME) });
  const cleanedRow = page.locator("tr", { has: datasetLink(page, CLEANED_NAME) });
  await expect(dirtyRow.getByText("Blocked")).toBeVisible();
  await expect(cleanedRow.getByText("Ready")).toBeVisible();

  await page.screenshot({ path: "tests/e2e/universe.png" });
});

test("dirty dataset: mapping-review surfaces the duplicate-month blocker", async ({ page }) => {
  await page.goto("/universe");
  await datasetLink(page, DIRTY_NAME).waitFor({ timeout: 20000 });
  await datasetLink(page, DIRTY_NAME).click();
  await expect(page).toHaveURL(/\/universe\/.+/);

  // Blocked dataset → the mapping panel opens in editable "Review & confirm" mode with an
  // in-UI remediation path (remap a colliding month to "ignore"), and a collision banner names
  // the duplicate month that blocks validation.
  await expect(page.getByRole("heading", { name: /Column mapping/ })).toBeVisible({ timeout: 20000 });
  await expect(page.getByText("Review & confirm")).toBeVisible();
  await expect(page.getByText(/Duplicate month/i).first()).toBeVisible();
  // The blocked-state copy spells out the remediation (set a colliding month to "ignore").
  await expect(page.getByText(/validation found blockers/i)).toBeVisible();

  await page.waitForTimeout(300);
  await page.screenshot({ path: "tests/e2e/universe-dirty.png", fullPage: true });
});

test("cleaned dataset: ready detail renders with the Ready status chip", async ({ page }) => {
  await page.goto("/universe");
  await datasetLink(page, CLEANED_NAME).waitFor({ timeout: 20000 });
  await datasetLink(page, CLEANED_NAME).click();
  await expect(page).toHaveURL(/\/universe\/.+/);

  // The cleaned demo is `ready` (metrics computed) — its detail page header shows the dataset
  // name and the Ready chip; the funds table is gated to validated/blocked, so the metrics view
  // lives on the dashboard (covered by memo-builder.spec). Here we assert the ready detail loads.
  await expect(page.getByRole("heading", { level: 1, name: /Demo universe — cleaned/ })).toBeVisible({
    timeout: 20000,
  });
  await expect(page.getByText("Ready").first()).toBeVisible();

  await page.waitForTimeout(300);
  await page.screenshot({ path: "tests/e2e/universe-cleaned.png", fullPage: true });
});

test("deep-link /universe lands in Memo Builder mode regardless of stored workspace", async ({ browser }) => {
  // Fresh context = no localStorage; the URL must win (workspaceForPath).
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  const page = await context.newPage();
  await page.goto("/universe");

  const rail = page.getByRole("navigation", { name: "Primary" });
  await expect(rail.getByText("Memo Builder")).toBeVisible();
  await expect(rail.getByRole("link", { name: "Universe" })).toBeVisible();
  await expect(rail.getByRole("link", { name: "Returns", exact: true })).toHaveCount(0);

  await context.close();
});
