import { test } from "@playwright/test";

// The Documents screen holds an SSE connection open, so "networkidle" never fires —
// wait for the list content instead. Always screenshots the list, then opens the
// preview drawer on the first document.
test("documents screen + preview drawer", async ({ page }) => {
  await page.setViewportSize({ width: 1480, height: 920 });
  await page.goto("/documents");
  await page.getByText(/\.pdf/i).first().waitFor({ timeout: 20000 });
  await page.waitForTimeout(500);
  await page.screenshot({ path: "tests/e2e/documents.png" });

  await page.getByText(/\.pdf/i).first().click();
  await page.waitForTimeout(700);
  await page.screenshot({ path: "tests/e2e/documents-drawer.png" });
});
