import { expect, test } from "@playwright/test";

test("shell renders and navigates", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/returns$/); // home redirect
  await expect(page.getByText("Document Intelligence")).toBeVisible(); // rail brand
  await expect(page.getByRole("heading", { name: "Returns Explorer" })).toBeVisible();
  await page.getByRole("link", { name: "Funds" }).click();
  await expect(page).toHaveURL(/\/funds$/);
  await expect(page.getByRole("heading", { name: "Funds" })).toBeVisible();
});

test("capture shell screenshot", async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/returns");
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: "tests/e2e/shell.png" });
});
