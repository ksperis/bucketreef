import { expect, test } from "@playwright/test";

test("user editor marks direct associations also granted by a UI group", async ({ page }) => {
  await page.goto("/admin/users?edit=2&search=sam.martin%40example.com");
  await page.getByRole("tab", { name: "Resource access" }).click();
  const row = page.getByRole("row").filter({ hasText: "also via UI group: Design" }).first();
  await expect(row).toBeVisible();
  await expect(row).toContainText("Helios Retail");
  await expect(row.getByRole("button", { name: "Remove" })).toBeVisible();
  await expect(row.getByRole("link", { name: "Edit UI group Design" })).toHaveCount(0);
});

test("user editor lists group-only associations as read-only rows with an edit group link", async ({ page }) => {
  await page.goto("/admin/users?edit=8&search=avery.martin%40example.com");
  await page.getByRole("tab", { name: "Resource access" }).click();
  const row = page.getByRole("row").filter({ hasText: "via UI group: Design" }).first();
  await expect(row).toBeVisible();
  await expect(row).toContainText("Helios Retail");
  await expect(row).toContainText("Account administrator");
  await expect(row.getByRole("link", { name: "Edit UI group Design" })).toHaveAttribute(
    "href",
    "/admin/groups?edit=203&search=",
  );
  await expect(row.getByRole("button", { name: "Remove" })).toHaveCount(0);
});
