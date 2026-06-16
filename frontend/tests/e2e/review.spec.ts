import { test } from "@playwright/test";

// Review queue: trust meter + queue + decision panel (auto-selects first item).
test("review queue + decision panel", async ({ page }) => {
  await page.setViewportSize({ width: 1480, height: 940 });
  await page.goto("/review");
  await page.getByText(/auto-verified|to review/i).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(900);
  await page.screenshot({ path: "tests/e2e/review.png" });
});
