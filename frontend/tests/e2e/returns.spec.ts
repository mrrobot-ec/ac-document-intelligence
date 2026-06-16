import { test } from "@playwright/test";

// Captures the Returns Explorer against the real seeded API (dev API on :8000 with
// CORS allowing this test's port). Always screenshots whatever rendered, then opens
// the provenance drawer on the first data cell if present.
test("returns explorer + provenance drawer", async ({ page }) => {
  await page.setViewportSize({ width: 1480, height: 920 });
  await page.goto("/returns");
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(1800); // let the TanStack query settle
  await page.screenshot({ path: "tests/e2e/returns.png" });

  const cell = page.locator("table button").filter({ hasText: "%" }).first();
  if (await cell.count()) {
    await cell.click();
    await page.waitForTimeout(700); // drawer open animation
    await page.screenshot({ path: "tests/e2e/returns-drawer.png" });
  }
});
