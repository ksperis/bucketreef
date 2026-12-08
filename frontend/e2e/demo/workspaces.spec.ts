import { test, expect } from "@playwright/test";
import { demoApi, openDemo } from "./helpers";

test("demo profiles expose only their intended workspaces", async ({ page }) => {
  await openDemo(page, "/manager");
  for (const [profile, path] of [
    ["admin", "/admin"], ["manager", "/manager"],
    ["browser-user", "/browser"],
  ]) {
    await page.getByLabel("Demo profile", { exact: true }).selectOption(profile);
    await expect(page).toHaveURL(new RegExp(`${path}(?:\\?|$)`));
    await expect(page.locator("main")).toBeVisible();
    await expect(page.getByRole("button", { name: "Switch workspace", exact: true })).toHaveCount(0);
    const access = (await demoApi(page, "/me/workspace-access")).data;
    expect(Object.entries(access).filter(([, value]) => typeof value === "object" && value !== null && "available" in value && value.available).map(([key]) => key)).toEqual([profile === "browser-user" ? "browser" : profile.replace("-", "_")]);
  }
  await page.getByLabel("Demo profile", { exact: true }).selectOption("ceph-admin");
  await expect(page).toHaveURL(/\/ceph-admin(?:\?|$)/);
  await expect(page.locator("main")).toBeVisible();
  const cephAccess = (await demoApi(page, "/me/workspace-access")).data;
  expect(cephAccess).toMatchObject({
    admin: { available: true }, ceph_admin: { available: true },
    manager: { available: false }, portal: { available: false }, browser: { available: false },
    default_workspace: "ceph-admin",
  });
  const cephSwitcher = page.getByRole("button", { name: "Switch workspace", exact: true });
  await cephSwitcher.click();
  const cephOptions = page.getByRole("listbox", { name: "Switch workspace" }).getByRole("option");
  await expect(cephOptions).toHaveCount(2);
  await cephOptions.filter({ hasText: /^Admin/ }).click();
  await expect(page).toHaveURL(/\/admin(?:\?|$)/);
  await page.reload();
  await expect(page.getByLabel("Demo profile", { exact: true })).toHaveValue("ceph-admin");
  expect((await demoApi(page, "/users/me")).data.full_name).toBe("Taylor Martin");
  await cephSwitcher.click();
  await cephOptions.filter({ hasText: "Ceph Admin" }).click();
  await expect(page).toHaveURL(/\/ceph-admin(?:\?|$)/);
  await page.getByLabel("Demo profile", { exact: true }).selectOption("member");
  await expect(page).toHaveURL(/\/portal(?:\?|$)/);
  for (const identity of ["member", "project-manager"]) {
    await page.getByLabel("End user identity").selectOption(identity);
    await expect(page.getByLabel("End user identity")).toHaveValue(identity);
    const switcher = page.getByRole("button", { name: "Switch workspace", exact: true });
    await switcher.click();
    const options = page.getByRole("listbox", { name: "Switch workspace" }).getByRole("option");
    await expect(options).toHaveCount(2);
    await expect(options.filter({ hasText: "Portal" })).toHaveCount(1);
    await expect(options.filter({ hasText: "Browser" })).toHaveCount(1);
    await options.filter({ hasText: "Browser" }).click();
    await expect(page).toHaveURL(/\/browser(?:\?|$)/);
    await page.reload();
    await expect(page.getByLabel("End user identity")).toHaveValue(identity);
  }
});

for (const path of ["/manager", "/admin", "/portal", "/browser", "/ceph-admin"]) {
  test(`workspaces: ${path} opens as a static deep link`, async ({ page }) => {
    const errors: string[] = []; const network: string[] = [];
    page.on("pageerror", error => errors.push(error.message));
    page.on("request", request => { if (request.url().includes("/api/") || (request.url().startsWith("http") && !request.url().startsWith("http://127.0.0.1:4187/"))) network.push(request.url()); });
    await page.goto(path);
    await expect(page.getByRole("navigation", { name: "Demo profiles" })).toBeVisible();
    await expect(page.locator("main")).toBeVisible();
    await expect(page.getByText("Loading...", { exact: true })).toHaveCount(0);
    await page.waitForTimeout(600);
    expect(errors).toEqual([]);
    expect(network).toEqual([]);
    expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
    await expect(page.locator("main")).not.toContainText("Unable to");
    await page.reload();
    await expect(page.locator("main")).toBeVisible();
  });
}
