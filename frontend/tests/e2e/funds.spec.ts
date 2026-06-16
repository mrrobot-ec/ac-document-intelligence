import { test } from "@playwright/test";

// Captures the Funds list, a fund profile (forest band + chart + heat-grid + terms),
// and a provenance drawer opened from a term chip / heat cell.
test("funds list + profile + provenance", async ({ page }) => {
  await page.setViewportSize({ width: 1480, height: 1000 });
  await page.goto("/funds");
  await page.locator('a[href^="/funds/"]').first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(500);
  await page.screenshot({ path: "tests/e2e/funds.png" });

  await page.locator('a[href^="/funds/"]').first().click();
  await page.waitForURL(/\/funds\/.+/, { timeout: 15000 });
  await page.waitForTimeout(2200); // chart + data settle
  await page.screenshot({ path: "tests/e2e/fund-profile.png", fullPage: true });

  const prov = page.getByText(/p\.\s*\d/).first();
  if (await prov.count()) {
    await prov.click();
    await page.waitForTimeout(700);
    await page.screenshot({ path: "tests/e2e/fund-provenance.png" });
  }
});
