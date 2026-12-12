import { test, expect } from "@playwright/test";
import { demoApi as api, openDemo as open } from "./helpers";

test("static website: unconfigured and saved buckets return the website contract", async ({ page }) => {
  const bucketPage = "/manager/buckets/alpine-documents?ctx=104";
  const website = "/manager/buckets/alpine-documents/website?context_id=104";
  const empty = {
    index_document: null,
    error_document: null,
    redirect_all_requests_to: null,
    routing_rules: [],
  };
  await open(page, bucketPage);
  expect(await api(page, website)).toEqual({ status: 200, data: empty });

  const configured = {
    ...empty,
    index_document: "index.html",
    error_document: "error.html",
    routing_rules: [{ Condition: { HttpErrorCodeReturnedEquals: "404" }, Redirect: { ReplaceKeyWith: "error.html" } }],
  };
  expect((await api(page, website, "PUT", configured)).status).toBe(200);
  await open(page, bucketPage);
  expect((await api(page, website)).data).toEqual(configured);

  expect((await api(page, website, "DELETE")).status).toBe(204);
  await open(page, bucketPage);
  expect((await api(page, website)).data).toEqual(empty);
  await page.getByText("Properties", { exact: true }).click();
  const card = page.getByTestId("bucket-feature-website");
  await expect(card.getByRole("button", { name: "Configure" })).toBeEnabled();
  await expect(card.getByRole("status")).toHaveText("Inactive");
  await expect(card).not.toContainText(/undefined|\.length/);
});

test("bucket quotas share exact storage bytes across Manager and Ceph Admin", async ({ page }) => {
  const manager = "/manager/buckets/helios-documents";
  const ceph = "/ceph-admin/endpoints/11/buckets/helios-documents";
  const bytes = 2 * 1024 ** 3 + 1024;
  await open(page, manager + "?ctx=101");
  expect((await api(page, manager + "/quota?context_id=101", "PUT", {
    enabled: true, max_size_bytes: bytes, max_objects: 123,
  })).status).toBe(204);
  expect((await api(page, manager + "/stats?context_id=101")).data).toMatchObject({
    quota_max_size_bytes: bytes, quota_max_objects: 123,
  });
  await open(page, "/ceph-admin/buckets");
  expect((await api(page, ceph + "/stats")).data).toMatchObject({
    quota_max_size_bytes: bytes, quota_max_objects: 123,
  });
  expect((await api(page, ceph + "/quota", "PUT", {
    enabled: true, max_size_bytes: bytes + 1024, max_objects: 456,
  })).status).toBe(204);
  await open(page, manager + "?ctx=101");
  expect((await api(page, manager + "/stats?context_id=101")).data).toMatchObject({
    quota_max_size_bytes: bytes + 1024, quota_max_objects: 456,
  });
  expect((await api(page, manager + "/quota?context_id=101", "PUT", { enabled: false })).status).toBe(204);
  expect((await api(page, manager + "/stats?context_id=101")).data).toMatchObject({
    quota_max_size_bytes: null, quota_max_objects: null,
  });
});

test("manager bucket: Objects tab loads the demo object preview", async ({ page }) => {
  const bucketPage = "/manager/buckets/alpine-documents?ctx=104";
  const objectsPath = "/manager/buckets/alpine-documents/objects?context_id=104";
  await open(page, bucketPage);

  const contract = await api(page, objectsPath);
  expect(contract.status).toBe(200);
  expect(contract.data).toMatchObject({
    prefix: "",
    objects: expect.arrayContaining([
      expect.objectContaining({ key: "README.txt" }),
    ]),
    prefixes: ["exports/"],
    is_truncated: false,
    next_continuation_token: null,
  });

  await page.getByRole("tab", { name: "Objects" }).click();
  await expect(page.getByText("README.txt", { exact: true })).toBeVisible();
  await expect(page.getByText("exports/", { exact: true }).first()).toBeVisible();
  await expect(page.getByText(/Not covered by the demo/)).toHaveCount(0);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("governance: users, groups, associations and endpoints persist", async ({ page }) => {
  await open(page, "/admin/users");
  const created = await api(page, "/admin/users", "POST", { email: "new.user@example.com", full_name: "New User", password: "discard-this", account_links: [{ account_id: 101, portal_role: "portal_user" }] });
  expect(created.status).toBe(201); expect(created.data.password).toBeUndefined();
  const id = created.data.id;
  const group = (await api(page, "/admin/groups", "POST", { name: "Demo reviewers", user_ids: [id, 3], account_links: [{ account_id: 103, portal_role: "portal_user" }] })).data;
  expect((await api(page, `/admin/users/${id}`, "PATCH", { full_name: "Updated demo user" })).data.full_name).toBe("Updated demo user");
  expect((await api(page, `/admin/groups/${group.id}`, "PATCH", { name: "Updated reviewers" })).data.name).toBe("Updated reviewers");
  expect((await api(page, `/admin/users/${id}`)).data.group_details.some((g: { id: number }) => g.id === group.id)).toBe(true);
  expect((await api(page, "/admin/accounts/103")).data.group_links.some((g: { group_id: number }) => g.group_id === group.id)).toBe(true);
  await open(page, "/portal");
  expect((await api(page, "/portal/accounts")).data.some((a: { id: number }) => a.id === 103)).toBe(true);
  await open(page, "/admin/storage-endpoints");
  const endpoint = await api(page, "/admin/storage-endpoints", "POST", { name: "Demo test endpoint", endpoint_url: "https://local-scenario.demo.invalid" });
  expect(endpoint.status).toBe(201);
  expect((await api(page, `/admin/storage-endpoints/${endpoint.data.id}`, "PATCH", { region: "eu-west-3" })).data.region).toBe("eu-west-3");
  await page.reload(); await expect(page.locator("main")).toBeVisible();
  expect((await api(page, `/admin/storage-endpoints/${endpoint.data.id}`)).data.region).toBe("eu-west-3");
  expect((await api(page, `/admin/groups/${group.id}`, "DELETE")).status).toBe(204);
  expect((await api(page, `/admin/users/${id}`, "DELETE")).status).toBe(204);
  expect((await api(page, `/admin/storage-endpoints/${endpoint.data.id}`, "DELETE")).status).toBe(204);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("iam: policies, membership and fictitious keys share Ceph inventory", async ({ page }) => {
  await open(page, "/manager/users");
  const user = await api(page, "/manager/iam/users?context_id=101", "POST", { name: "demo-service", create_key: true });
  expect(user.status).toBe(201); expect(user.data.access_key.secret_access_key).toContain("DEMO-ONLY");
  expect((await api(page, "/manager/iam/users/demo-service?context_id=101", "PATCH", { path: "/services/" })).status).toBe(200);
  const document = { Version: "2012-10-17", Statement: [{ Effect: "Allow", Action: ["s3:GetObject"], Resource: ["arn:aws:s3:::helios-documents/*"] }] };
  const policy = (await api(page, "/manager/iam/policies?context_id=101", "POST", { name: "DemoReader", document })).data;
  expect((await api(page, "/manager/iam/users/demo-service/policies?context_id=101", "POST", { arn: policy.arn })).status).toBe(201);
  expect((await api(page, "/manager/iam/groups/applications/users?context_id=101", "POST", { name: "demo-service" })).status).toBe(201);
  expect((await api(page, "/manager/iam/users/demo-service/inline-policies/ReadOnly?context_id=101", "PUT", { document })).status).toBe(200);
  await open(page, "/ceph-admin/users");
  const rgw = (await api(page, "/ceph-admin/endpoints/11/users/101%3Ademo-service/detail")).data;
  expect(rgw.keys[0].access_key).toBe(user.data.access_key.access_key_id);
  const account = (await api(page, "/ceph-admin/endpoints/11/accounts")).data.items.find((a: { account_name: string }) => a.account_name === "Helios Retail");
  const accountQuotaBytes = 700 * 1024 ** 3 + 1024;
  await api(page, `/ceph-admin/endpoints/11/accounts/${account.account_id}/config`, "PATCH", { quota_enabled: true, quota_max_size_bytes: accountQuotaBytes, max_users: 150 });
  const created = await api(page, "/ceph-admin/endpoints/11/users", "POST", { uid: "new-rgw-user", account_id: account.account_id, display_name: "Demo RGW", generate_key: true, quota_enabled: true, quota_max_size_bytes: 2 * 1024 ** 3 });
  expect(created.data.generated_key.secret_key).toContain("DEMO-ONLY"); expect(created.data.detail.quota.max_size_bytes).toBe(2 * 1024 ** 3);
  const keyId = encodeURIComponent(created.data.generated_key.access_key);
  expect((await api(page, `/ceph-admin/endpoints/11/users/${encodeURIComponent(created.data.detail.uid)}/keys/${keyId}/status`, "PUT", { active: false })).status).toBe(200);
  const updatedRgwUser = await api(page, `/ceph-admin/endpoints/11/users/${encodeURIComponent(created.data.detail.uid)}/config`, "PATCH", { display_name: "Updated demo RGW" });
  expect(updatedRgwUser.data.display_name).toBe("Updated demo RGW");
  await open(page, "/manager/users");
  await expect(page.getByText("new-rgw-user", { exact: true }).first()).toBeVisible();
  expect((await api(page, "/manager/context?context_id=101&include_limits=true")).data.quota_max_size_bytes).toBe(accountQuotaBytes);
  expect((await api(page, "/manager/iam/users/demo-service/inline-policies?context_id=101")).data[0].document).toEqual(document);
  await open(page, "/admin/accounts");
  const adminAccount = await api(page, "/admin/accounts/101");
  expect(adminAccount.status).toBe(200);
  expect(adminAccount.data.quota_max_size_bytes).toBe(accountQuotaBytes);
  const updatedAccountQuotaBytes = accountQuotaBytes + 1024;
  const updatedAccount = await api(page, "/admin/accounts/101", "PATCH", { quota_max_size_bytes: updatedAccountQuotaBytes });
  expect(updatedAccount.status).toBe(200);
  expect(updatedAccount.data.quota_max_size_bytes).toBe(updatedAccountQuotaBytes);
  await open(page, "/ceph-admin/accounts");
  expect((await api(page, `/ceph-admin/endpoints/11/accounts/${account.account_id}/detail`)).data.quota.max_size_bytes).toBe(updatedAccountQuotaBytes);
  await open(page, "/manager/users");
  expect((await api(page, "/manager/context?context_id=101&include_limits=true")).data.quota_max_size_bytes).toBe(updatedAccountQuotaBytes);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("portal: shared space, Viewer restrictions, settings, archive and removal", async ({ page }) => {
  await open(page, "/portal/storage-spaces?demoPersona=project-manager");
  const created = await api(page, "/portal/storage-spaces?account_id=101", "POST", { name: "Team review", visibility: "shared", share_scope: "restricted" });
  expect(created.status).toBe(201); const space = created.data;
  expect((await api(page, `/portal/storage-spaces/${space.id}/shares?account_id=101`, "POST", { user_id: 3, role: "Viewer" })).status).toBe(201);
  expect((await api(page, `/portal/storage-spaces/${space.id}/shares/3?account_id=101`, "PUT", { role: "Viewer" })).status).toBe(200);
  await api(page, `/portal/storage-spaces/${space.id}/settings?account_id=101`, "PUT", { versioning_enabled: true, lifecycle_enabled: true, version_history_retention_days: 45 });
  expect((await api(page, `/portal/storage-spaces/${space.id}/settings?account_id=101`)).data.version_history_retention_days).toBe(45);
  await open(page, "/browser?demoPersona=member");
  const bucket = (await api(page, "/browser/buckets?context_id=101")).data.items.find((b: { name: string }) => b.name === space.internal_bucket_name);
  expect(bucket.role).toBe("Viewer");
  expect((await api(page, `/browser/buckets/${bucket.name}/folders?context_id=101`, "POST", { prefix: "forbidden/" })).status).toBe(403);
  await open(page, "/portal/storage-spaces?demoPersona=project-manager");
  await api(page, `/portal/storage-spaces/${space.id}`, "PATCH", { archived: true }); // explicit context is required
  expect((await api(page, `/portal/storage-spaces/${space.id}?account_id=101`, "PATCH", { archived: true })).status).toBe(200);
  expect((await api(page, `/portal/storage-spaces/${space.id}/settings?account_id=101`, "PUT", { versioning_enabled: false })).status).toBe(403);
  await api(page, `/portal/storage-spaces/${space.id}?account_id=101`, "PATCH", { archived: false });
  expect((await api(page, `/portal/storage-spaces/${space.id}?account_id=101`, "DELETE")).status).toBe(204);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("files: import boundaries include retained versions and rejected writes are atomic", async ({ page }) => {
  await open(page, "/manager/browser?bucket=helios-documents&ctx=101");
  const statuses = await page.evaluate(async () => {
    const upload = async (bytes: number) => {
      const data = new FormData(); data.append("key", "limits.bin"); data.append("file", new Blob([new Uint8Array(bytes)]), "limits.bin");
      return (await fetch("/api/browser/buckets/helios-documents/proxy-upload?context_id=101", {
        method: "POST",
        headers: { "X-S3-Workspace": "manager-browser" },
        body: data,
      })).status;
    };
    const results = [await upload(20 * 1024 ** 2 + 1)];
    for (let i = 0; i < 5; i++) results.push(await upload(20 * 1024 ** 2));
    results.push(await upload(1)); return results;
  });
  expect(statuses).toEqual([413, 204, 204, 204, 204, 204, 413]);
  expect((await api(page, "/browser/buckets/helios-documents/versions?context_id=101&prefix=limits.bin")).data.versions).toHaveLength(5);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("persistence: incompatible data waits for explicit reset", async ({ page }) => {
  await open(page, "/manager");
  await page.evaluate(() => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open("bucketreef-demo", 1);
    request.onsuccess = () => { const db = request.result; const tx = db.transaction("demo", "readwrite"); const store = tx.objectStore("demo"); const read = store.get("state"); read.onsuccess = () => store.put({ ...read.result, demoDataVersion: 999 }, "state"); tx.oncomplete = () => { db.close(); resolve(); }; tx.onerror = () => reject(tx.error); };
  }));
  await page.reload();
  await expect(page.getByText("Your saved data has been kept.", { exact: false })).toBeVisible();
  page.once("dialog", dialog => dialog.dismiss()); await page.getByRole("button", { name: "Reset saved demo data" }).click();
  await expect(page.getByText("Your saved data has been kept.", { exact: false })).toBeVisible();
  page.once("dialog", dialog => dialog.accept()); await page.getByRole("button", { name: "Reset saved demo data" }).click();
  await expect(page.locator("main")).toBeVisible();
});
