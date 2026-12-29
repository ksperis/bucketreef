import { expect, test } from "@playwright/test";

test("user editor splits direct and group-granted associations into separate rows", async ({ page }) => {
  // Sam Martin (id 2) has a direct link to every account; the Design group
  // also grants his direct "Helios Retail" link, so both rows must appear.
  await page.goto("/admin/users?edit=2&search=sam.martin%40example.com");
  await page.getByRole("tab", { name: "Resource access" }).click();
  const heliosRows = page.getByRole("row").filter({ hasText: "Helios Retail" });
  await expect(heliosRows).toHaveCount(2);
  const directRow = heliosRows.filter({ hasNotText: "via UI group" });
  await expect(directRow).toHaveCount(1);
  await expect(directRow.getByRole("combobox").first()).toBeEnabled();
  await expect(directRow.getByRole("button", { name: "Remove" })).toBeVisible();
  await expect(directRow.getByRole("link", { name: /Edit UI group/ })).toHaveCount(0);
  const groupRow = heliosRows.filter({ hasText: "via UI group: Design" });
  await expect(groupRow).toHaveCount(1);
  await expect(groupRow.getByRole("combobox").first()).toBeDisabled();
  await expect(groupRow.getByRole("link", { name: "Edit UI group Design" })).toBeVisible();
  await expect(groupRow.getByRole("button", { name: "Remove" })).toHaveCount(0);
});

test("user editor lists group-only associations as read-only rows with an edit group link", async ({ page }) => {
  // Avery Martin (id 8) has no direct link to the account granted by Design.
  await page.goto("/admin/users?edit=8&search=avery.martin%40example.com");
  await page.getByRole("tab", { name: "Resource access" }).click();
  const row = page.getByRole("row").filter({ hasText: "via UI group: Design" }).first();
  await expect(row).toBeVisible();
  await expect(row).toContainText("Helios Retail");
  await expect(row).toContainText("Account administrator");
  await expect(row.getByRole("combobox").first()).toBeDisabled();
  await expect(row.getByRole("link", { name: "Edit UI group Design" })).toHaveAttribute(
    "href",
    "/admin/groups?edit=203&search=",
  );
  await expect(row.getByRole("button", { name: "Remove" })).toHaveCount(0);
});