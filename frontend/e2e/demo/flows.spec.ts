import { test, expect, type Page } from "@playwright/test";

async function api(page: Page, path: string, method = "GET", body?: unknown) {
  return page.evaluate(async ({ path, method, body }) => {
    const headers: Record<string, string> = {};
    if (body !== undefined) headers["Content-Type"] = "application/json";
    if (path.startsWith("/browser/") && location.pathname.startsWith("/manager/")) {
      headers["X-S3-Workspace"] = "manager-browser";
    } else if (path.startsWith("/browser/") && location.pathname.startsWith("/portal/")) {
      headers["X-S3-Workspace"] = "portal";
    }
    const response = await fetch(`/api${path}`, {
      method,
      ...(Object.keys(headers).length ? { headers } : {}),
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
    const text = await response.text(); return { status: response.status, data: text ? JSON.parse(text) : null };
  }, { path, method, body });
}
async function open(page: Page, path: string) { await page.goto(path); await expect(page.locator("main")).toBeVisible(); }

test("cross-workspace: real bucket form, shared configuration, persistence and reset", async ({ page }) => {
  await open(page, "/manager/buckets");
  await page.getByRole("button", { name: "Create bucket", exact: true }).click();
  await page.getByLabel("Bucket name", { exact: true }).fill("demo-created-bucket");
  await page.getByRole("button", { name: "Create bucket", exact: true }).click();
  await expect(page.getByText("demo-created-bucket", { exact: true })).toBeVisible();
  expect((await api(page, "/manager/buckets/demo-created-bucket/versioning?context_id=101", "PUT", { enabled: true })).status).toBe(204);
  expect((await api(page, "/manager/buckets/demo-created-bucket/lifecycle?context_id=101", "PUT", { rules: [{ ID: "archive", Status: "Enabled", Filter: { Prefix: "archive/" }, Expiration: { Days: 30 } }] })).status).toBe(200);
  await open(page, "/ceph-admin/buckets");
  await expect(page.getByText("demo-created-bucket", { exact: true }).first()).toBeVisible();
  expect((await api(page, "/ceph-admin/endpoints/11/buckets/demo-created-bucket/versioning")).data.enabled).toBe(true);
  await page.reload(); await expect(page.locator("main")).toBeVisible();
  expect((await api(page, "/ceph-admin/endpoints/11/buckets/demo-created-bucket/lifecycle")).data.rules[0].ID).toBe("archive");
  page.once("dialog", dialog => dialog.accept()); await page.getByRole("button", { name: "Reset demo", exact: true }).click();
  await expect(page.getByText("demo-created-bucket", { exact: true })).toHaveCount(0);
});

test("restrictions: managed RGW Users and shared S3 Connections are disabled", async ({ page }) => {
  await open(page, "/admin/general-settings");
  expect((await api(page, "/settings/general")).data).toMatchObject({
    managed_rgw_users_enabled: false, shared_s3_connections_enabled: false, private_s3_connections_enabled: true,
  });
  for (const [route, feature] of [["/admin/s3-users", "RGW Users"], ["/admin/s3-connections", "S3 Connections"]]) {
    await expect(page.getByRole("link", { name: feature, exact: true })).toHaveCount(0);
    await open(page, route);
    await expect(page.getByText(`The ${feature} feature is disabled.`, { exact: false })).toBeVisible();
    expect((await api(page, route)).status).toBe(403);
  }
  await open(page, "/manager?demoPersona=manager");
  const contexts = (await api(page, "/me/execution-contexts?workspace=manager")).data;
  expect(contexts.length).toBeGreaterThan(0);
  expect(contexts.every((context: { kind: string; connection_scope: string }) => context.kind !== "s3_user" && context.connection_scope !== "shared")).toBe(true);
  for (const contextId of ["s3u-10100", "conn-301"]) {
    expect((await api(page, `/manager/context?context_id=${contextId}`)).status).toBe(403);
  }
  await open(page, "/browser?demoPersona=browser-user");
  expect((await api(page, "/connections")).data).toEqual(expect.arrayContaining([expect.objectContaining({ id: 303, is_shared: false })]));
  expect((await api(page, "/browser/buckets?context_id=conn-303")).status).toBe(200);
});

test("portal-approval: request form to Admin approval to Portal collaborator", async ({ page }) => {
  await open(page, "/portal/requests?demoPersona=project-manager");
  await page.getByRole("button", { name: "Manage membership", exact: true }).click();
  await page.getByLabel("Name", { exact: true }).fill("Demo Reviewer");
  await page.getByLabel("Email", { exact: true }).fill("reviewer@example.com");
  await page.getByRole("button", { name: "Send request", exact: true }).click();
  await expect.poll(async () => (await api(page, "/portal/requests?account_id=101")).data.some((r: { payload: { target_email?: string } }) => r.payload.target_email === "reviewer@example.com")).toBe(true);
  await open(page, "/admin/portal-requests");
  const row = page.getByRole("row").filter({ hasText: "reviewer@example.com" });
  await row.getByRole("button", { name: "Approve", exact: true }).click();
  await expect.poll(async () => (await api(page, "/admin/portal-requests")).data.items.find((r: { payload: { target_email?: string } }) => r.payload.target_email === "reviewer@example.com").status).toBe("approved");
  await open(page, "/portal/shares?demoPersona=project-manager");
  await expect(page.getByText("reviewer@example.com", { exact: true }).first()).toBeVisible();
  const result = await api(page, "/portal/requests?account_id=101");
  expect(result.data.find((r: { payload: { target_email?: string } }) => r.payload.target_email === "reviewer@example.com").status).toBe("approved");
});

test("portal-approval: fractional storage limit keeps the same byte target", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await open(page, "/portal/requests?demoPersona=project-manager");
  await page.getByRole("button", { name: "Change limit", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Change project storage limit" });
  await dialog.getByLabel("New limit").fill("600.01");
  await dialog.getByRole("button", { name: "Send request", exact: true }).click();
  const bytes = Math.trunc(600.01 * 1024 ** 3);
  await expect.poll(async () => (await api(page, "/portal/requests?account_id=101")).data.some(
    (r: { payload: { target_quota_bytes?: number } }) => r.payload.target_quota_bytes === bytes,
  )).toBe(true);
  await page.getByRole("tab", { name: /History/ }).click();
  await expect(page.getByText("Raise to 600.01 GiB", { exact: true })).toBeVisible();

  await open(page, "/admin/portal-requests");
  const row = page.getByRole("row").filter({ hasText: "Raise to 600.01 GiB" });
  await row.getByRole("button", { name: "Approve", exact: true }).click();
  await expect.poll(async () => (await api(page, "/admin/portal-requests")).data.items.find(
    (r: { payload: { target_quota_bytes?: number } }) => r.payload.target_quota_bytes === bytes,
  )?.status).toBe("approved");
  expect((await api(page, "/admin/accounts/101")).data.quota_max_size_bytes).toBe(bytes);
  expect(errors).toEqual([]);
});

test("portal requests use desktop row actions and the mobile More menu", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.setViewportSize({ width: 1440, height: 900 });
  await open(page, "/admin/portal-requests");
  const row = page.locator("tbody tr:has(td[data-mobile-primary=true])").filter({ hasText: "new-colleague-1@example.com" });
  const actions = row.locator(".ui-list-actions");
  await expect(actions.getByRole("button")).toHaveCount(3);
  const positions = await actions.getByRole("button").evaluateAll(buttons => buttons.map(button => button.getBoundingClientRect().top));
  expect(Math.max(...positions) - Math.min(...positions)).toBeLessThan(1);
  await expect(row.getByRole("button", { name: "More actions" })).toHaveCount(0);

  await page.setViewportSize({ width: 390, height: 900 });
  const more = row.getByRole("button", { name: "More actions" });
  await expect(more).toBeVisible();
  await expect(row.getByRole("button")).toHaveCount(1);
  await row.locator("td[data-mobile-primary=true]").click();
  await expect(page.getByLabel("Message", { exact: true })).toBeVisible();
  await row.locator("td[data-mobile-primary=true]").click();
  await expect(page.getByLabel("Message", { exact: true })).toHaveCount(0);
  await more.click();
  const menu = page.getByRole("dialog", { name: "More actions" });
  await expect(menu).toHaveClass(/modal-dialog-bottom-sheet/);
  await expect(menu.getByRole("button", { name: "Approve", exact: true })).toBeVisible();
  await expect(menu.getByRole("button", { name: "Reject", exact: true })).toBeVisible();
  await menu.getByRole("button", { name: "Details", exact: true }).click();
  await expect(page.getByLabel("Message", { exact: true })).toBeVisible();
  await page.getByLabel("Message", { exact: true }).fill("Reviewed on mobile");
  await more.click();
  await menu.getByRole("button", { name: "Reject", exact: true }).click();
  await expect.poll(async () => (await api(page, "/admin/portal-requests")).data.items.find(
    (request: { id: number }) => request.id === 502,
  )?.status).toBe("rejected");
  await more.click();
  await expect(menu.getByRole("button", { name: "Approve", exact: true })).toHaveCount(0);
  await expect(menu.getByRole("button", { name: "Reject", exact: true })).toHaveCount(0);
  await expect(menu.getByRole("button", { name: "Details", exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("files: bytes, tags, versions, restore, deletion and reload", async ({ page }) => {
  const browserPage = "/browser?demoPersona=browser-user&ctx=conn-303&bucket=helios-documents";
  const browserBucketApi = "/browser/buckets/helios-documents";
  const browserContext = "context_id=conn-303";
  await open(page, browserPage);
  const upload = (text: string) => page.evaluate(async ({ text, path }) => {
    const form = new FormData(); form.append("key", "demo-note.txt"); form.append("file", new Blob([text], { type: "text/plain" }), "demo-note.txt");
    return (await fetch(path, {
      method: "POST",
      body: form,
    })).status;
  }, { text, path: `/api${browserBucketApi}/proxy-upload?${browserContext}` });
  expect(await upload("first version")).toBe(204); expect(await upload("second version")).toBe(204);
  expect((await api(page, `${browserBucketApi}/object-tags?${browserContext}`, "PUT", { key: "demo-note.txt", tags: [{ key: "project", value: "demo" }] })).status).toBe(200);
  const versions = (await api(page, `${browserBucketApi}/versions?${browserContext}&prefix=demo-note.txt`)).data.versions;
  expect(versions).toHaveLength(2);
  await open(page, "/portal/storage-spaces/space-1");
  expect((await api(page, "/portal/storage-spaces/space-1/objects/restore?account_id=101", "POST", { key: "demo-note.txt", version_id: versions[1].version_id })).status).toBe(200);
  await page.reload(); await expect(page.locator("main")).toBeVisible();
  expect(await page.evaluate(async () => (await fetch("/api/portal/storage-spaces/space-1/objects/download?account_id=101&key=demo-note.txt")).text())).toBe("first version");
  await open(page, browserPage);
  expect((await api(page, `${browserBucketApi}/object-tags?${browserContext}&key=demo-note.txt`)).data.tags[0].value).toBe("demo");
  expect((await api(page, `${browserBucketApi}/delete?${browserContext}`, "POST", { objects: [{ key: "demo-note.txt" }] })).data.deleted).toBe(1);
  expect((await api(page, `${browserBucketApi}/objects?${browserContext}&query=demo-note.txt`)).data.objects).toHaveLength(0);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("restrictions: Cost is disabled in demo settings, navigation and API", async ({ page }) => {
  await open(page, "/admin/general-settings");
  expect((await api(page, "/settings/general")).data.cost_enabled).toBe(false);
  expect((await api(page, "/admin/settings/general-feature-locks")).data.cost_enabled.forced).toBe(true);
  await expect(page.getByRole("link", { name: "Cost", exact: true })).toHaveCount(0);
  for (const route of ["/admin/cost", "/admin/cost/subject/account/104?month=2026-11&endpoint_id=12"]) {
    await open(page, route);
    await expect(page.getByText("The Cost feature is disabled.", { exact: false })).toBeVisible();
    expect(await page.evaluate(() => window.__bucketreefDemo.requests.some(path => path.startsWith("/admin/cost/")))).toBe(false);
  }
  for (const path of ["/admin/cost/summary", "/manager/cost/summary", "/portal/cost/me"]) {
    expect(await api(page, path)).toEqual({ status: 403, data: { detail: { code: "cost_disabled", message: "Cost is disabled" } } });
  }
});

test("restrictions: immutable flags, missing requests and migration deep links", async ({ page }) => {
  await open(page, "/admin/general-settings");
  const settings = (await api(page, "/admin/settings")).data;
  expect(settings.manager.feature_policies.bucket_migration).toBe("disabled");
  settings.manager.feature_policies.bucket_migration = "default_on";
  expect((await api(page, "/admin/settings", "PUT", settings)).status).toBe(403);
  for (const path of ["/manager/migrations", "/manager/buckets/purge/stream", "/browser/buckets/helios-documents/multipart", "/portal/storage-spaces/space-1/versions/cleanup/stream"]) expect((await api(page, path, "POST", {})).status).toBe(403);
  expect((await api(page, "/uncovered-demo-contract")).status).toBe(501);
  await page.goto("/manager/migrations/new");
  await expect(page.getByText("This operation is disabled in the demo.", { exact: false })).toBeVisible();
  expect(await page.evaluate(() => window.__bucketreefDemo.requests.some(p => p.includes("/migrations")))).toBe(false);
});
