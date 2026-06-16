import { test } from "@playwright/test";

test("observability tabs + trace drawer", async ({ page }) => {
  await page.setViewportSize({ width: 1480, height: 1000 });
  await page.goto("/observability");
  await page.getByText(/auto.?verified|processed|cost/i).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(1600); // charts render
  await page.screenshot({ path: "tests/e2e/observability.png", fullPage: true });

  // Evals tab
  await page.getByText("Evals", { exact: true }).first().click().catch(() => {});
  await page.waitForTimeout(800);
  await page.screenshot({ path: "tests/e2e/observability-evals.png", fullPage: true });

  // Ask traces tab → open the trace drawer
  await page.getByText(/Ask traces/i).first().click().catch(() => {});
  await page.waitForTimeout(700);
  const viewTrace = page.getByText(/view trace/i).first();
  if (await viewTrace.count()) {
    await viewTrace.click();
    await page.waitForTimeout(900);
    await page.screenshot({ path: "tests/e2e/observability-trace.png" });
  }
});
