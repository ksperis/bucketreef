import { test, expect } from "@playwright/test";

const routes = [
  "/manager/buckets", "/manager/buckets/helios-documents", "/manager/users", "/manager/groups", "/manager/roles", "/manager/iam/policies", "/manager/metrics",
  "/manager/browser?bucket=helios-documents&ctx=101",
  "/manager/users/backup-service", "/manager/users/backup-service/keys", "/manager/users/backup-service/groups", "/manager/users/backup-service/policies",
  "/manager/groups/applications", "/manager/groups/applications/members", "/manager/groups/applications/policies", "/manager/groups/applications/users",
  "/manager/roles/ApplicationReadOnly", "/manager/roles/ApplicationReadOnly/trust", "/manager/roles/ApplicationReadOnly/policies",
  "/admin/users", "/admin/groups", "/admin/s3-accounts", "/admin/storage-endpoints", "/admin/s3-connections", "/admin/general-settings", "/admin/authentication-settings", "/admin/portal-requests", "/admin/access-audit", "/admin/audit", "/admin/metrics", "/admin/cost", "/admin/cost/subject/account/104?month=2026-11&endpoint_id=12", "/admin/manager-settings", "/admin/browser-settings", "/admin/portal-settings", "/admin/webhook-settings", "/admin/api-tokens", "/admin/endpoint-status", "/admin/endpoint-status/11",
  "/portal/storage-spaces", "/portal/storage-spaces/space-1", "/portal/shares", "/portal/requests", "/portal/usage", "/portal/history", "/portal/access-keys",
  "/ceph-admin/accounts", "/ceph-admin/users", "/ceph-admin/buckets", "/ceph-admin/metrics",
  "/ceph-admin/multisite", "/ceph-admin/multisite/bucket", "/ceph-admin/multisite/logs",
  "/ceph-admin/buckets?ep=11&configure=helios-documents",
];
test("coverage: retained screens resolve every business request", async ({ page }) => {
  test.setTimeout(360_000);
  const problems: string[] = [];
  page.on("pageerror", error => problems.push(`${page.url()}: ${error.message}`));
  for (const route of routes) {
    await page.goto(route);
    await page.getByRole("navigation", { name: "Demo profiles" }).waitFor();
    await expect(page.locator("main"), `${route}: workspace rendered`).toBeVisible();
    await expect(page.getByText("Loading...", { exact: true })).toHaveCount(0);
    await page.waitForFunction(() => window.__bucketreefDemo.requests.length === window.__bucketreefDemo.responses.length);
    const failures = await page.evaluate(() => [...window.__bucketreefDemo.failures, ...window.__bucketreefDemo.responses.filter(r => r.status >= 400).map(r => `${r.path}: HTTP ${r.status}`)]);
    problems.push(...failures.map(f => `${route}: ${f}`));
  }
  expect(problems).toEqual([]);
});

test("metrics: shows the account and S3 user breakdown for the selected endpoint", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error") errors.push(message.text());
  });
  await page.goto("/admin/metrics");

  const legend = (title: string) => page.getByText(title, { exact: true }).locator("..").getByRole("list");
  const accountsVolume = legend("Accounts (volume)");
  const accountsObjects = legend("Accounts (objects)");
  const usersVolume = legend("S3 users (volume)");
  const usersObjects = legend("S3 users (objects)");

  await expect(accountsObjects.getByRole("listitem").filter({ hasText: "Helios Retail" })).toContainText("720");
  await expect(accountsVolume.getByRole("listitem").filter({ hasText: "Helios Retail" })).toContainText("720 objects");
  await expect(usersVolume.getByText("Helios Analytics", { exact: true })).toBeVisible();
  await expect(usersObjects.getByRole("listitem").filter({ hasText: "Helios Analytics" })).toContainText("149");
  await expect(accountsObjects.getByText("Northwind Research", { exact: true })).toHaveCount(0);
  await expect(usersObjects.getByText("Northwind Reader", { exact: true })).toHaveCount(0);

  await page.getByRole("combobox", { name: "Ceph endpoint", exact: true }).selectOption({ label: "Lyon · Archive" });
  await expect(accountsVolume.getByText("Northwind Research", { exact: true })).toBeVisible();
  await expect(accountsObjects.getByRole("listitem").filter({ hasText: "Northwind Research" })).toContainText("780");
  await expect(usersVolume.getByText("Northwind Reader", { exact: true })).toBeVisible();
  await expect(usersObjects.getByRole("listitem").filter({ hasText: "Northwind Reader" })).toContainText("780");
  await expect(accountsObjects.getByText("Helios Retail", { exact: true })).toHaveCount(0);
  await expect(usersObjects.getByText("Helios Analytics", { exact: true })).toHaveCount(0);
  expect(errors).toEqual([]);
});
