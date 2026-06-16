import { test } from "@playwright/test";

// Ask: loads the seeded grounded conversation (answer + citation chips + ⓘ trace).
test("ask grounded answer + trace", async ({ page }) => {
  await page.setViewportSize({ width: 1480, height: 940 });
  await page.goto("/ask");
  await page.getByText(/January 2025|returned/i).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(800);
  await page.screenshot({ path: "tests/e2e/ask.png" });

  const how = page.getByText(/how i got this/i).first();
  if (await how.count()) {
    await how.click();
    await page.waitForTimeout(900);
    await page.screenshot({ path: "tests/e2e/ask-trace.png" });
  }
});
