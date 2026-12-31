import { expect, test } from "@playwright/test";

import type { User } from "../../src/api/users";
import { E2E_ADMIN_STORAGE_STATE_PATH } from "../helpers/config";

import { collectApplicationErrors } from "../helpers/application-errors";

// The isolated admin session rotates its refresh token on every 401 replay
// guard, so persist the rotated cookies after each passing test; otherwise the
// stored state replays a consumed token and the suite loses its session.
test.afterEach(async ({ page }, testInfo) => {
  if (testInfo.status === "passed") await page.context().storageState({ path: E2E_ADMIN_STORAGE_STATE_PATH });
});

test("creates an organization from the authenticated provider workspace", async ({ page }) => {
  const errors = collectApplicationErrors(page);
  const name = `Organization browser smoke ${Date.now()}`;
  await page.goto("/admin/organizations");
  await expect(page.getByRole("heading", { name: "Organizations", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "New organization" }).click();
  await page.getByLabel("Name", { exact: true }).fill(name);
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
  await expect(page.getByRole("tab", { name: "Members and administrators" })).toBeVisible();
  await page.getByRole("tab", { name: "Members and administrators" }).click();
  const membersPanel = page.getByRole("tabpanel");
  await expect(membersPanel.getByRole("heading", { name: "Administrators", exact: true })).toBeVisible();
  await expect(membersPanel.getByRole("button", { name: "Add UI users" }).first()).toBeVisible();
  await expect(page).toHaveURL(/\/admin\/organizations\?organization_id=\d+$/);
  await page.reload();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Back" }).click();
  const row = page.getByRole("row").filter({ hasText: name });
  await expect(row).toBeVisible();
  await expect(row).toContainText("Active");
  await expect(row.getByText("0", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(2);
  expect(errors).toEqual([]);
});

test("switches between explicitly delegated organizations without exposing an ungranted one", async ({ page }) => {
  const errors = collectApplicationErrors(page);
  await page.goto("/admin");
  const csrf = (await page.context().cookies()).find((cookie) => cookie.name === "csrf_token");
  expect(csrf).toBeDefined();
  const headers = { Origin: new URL(page.url()).origin, "X-CSRF-Token": csrf!.value };
  const me = await page.request.get("/api/users/me");
  expect(me.ok()).toBe(true);
  const actor = await me.json() as { id: number };
  const readSettings = await page.request.get("/api/admin/settings");
  expect(readSettings.ok()).toBe(true);
  const settings = await readSettings.json();
  const enabled = await page.request.put("/api/admin/settings", {
    headers, data: { ...settings, general: { ...settings.general, organizations_enabled: true } },
  });
  expect(enabled.ok()).toBe(true);
  const stamp = Date.now();
  const ids = await Promise.all(["Research", "Engineering", "Private"].map(async (label) => {
    const response = await page.request.post("/api/admin/organizations", { headers, data: { name: `${label} ${stamp}` } });
    expect(response.status()).toBe(201);
    return (await response.json() as { id: number }).id;
  }));
  for (const id of ids.slice(0, 2)) {
    const grant = await page.request.put(`/api/admin/organizations/${id}/administrators/user/${actor.id}`, { headers });
    expect(grant.status()).toBe(204);
  }
  const access = await page.request.get("/api/me/workspace-access");
  expect((await access.json()).organization).toEqual({ available: true, context_count: 2 });

  // Enter the Organization workspace through the global switcher; the flat
  // /organization entry deep-links to a delegated organization dashboard.
  await page.reload();
  await expect(page.getByRole("button", { name: "Switch workspace" })).toBeVisible();
  await page.getByRole("button", { name: "Switch workspace" }).click();
  await page.getByRole("option", { name: "Organization", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`/organization/(?:${ids[0]}|${ids[1]})$`));

  // Only delegated organizations are selectable; the ungranted one is absent.
  // Select Research explicitly so the remaining assertions are deterministic.
  const orgSelector = page.getByRole("button", { name: "Select organization" });
  await orgSelector.click();
  await expect(page.getByRole("option", { name: `Private ${stamp}` })).toHaveCount(0);
  await expect(page.getByRole("option", { name: `Research ${stamp}` })).toBeVisible();
  await expect(page.getByRole("option", { name: `Engineering ${stamp}` })).toBeVisible();
  await page.getByRole("option", { name: `Research ${stamp}` }).click();
  await expect(page.getByRole("heading", { name: `Research ${stamp}`, exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Organization report", exact: true })).toBeVisible();
  // The dashboard summarizes allocations; a fresh organization has none yet.
  await expect(page.getByText("No storage allocations")).toBeVisible();
  const main = page.getByRole("main");
  const nav = page.getByLabel("Organization navigation");
  await expect(nav.getByRole("link", { name: "Members", exact: true })).toHaveAttribute("href", `/organization/${ids[0]}/members`);
  await expect(nav.getByRole("link", { name: "Groups", exact: true })).toHaveAttribute("href", `/organization/${ids[0]}/groups`);

  await main.getByRole("link", { name: "Open allocations", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Allocation", exact: true })).toBeVisible();
  await expect(page.getByText("No storage allocations")).toBeVisible();

  // Create a group on the first organization (step-up is satisfied by the fresh e2e session).
  await nav.getByRole("link", { name: "Groups", exact: true }).click();
  await expect(page.getByRole("button", { name: "New group", exact: true })).toHaveClass(/\bui-list-action\b/);
  await page.getByRole("button", { name: "New group", exact: true }).click();
  await page.getByLabel("Group name", { exact: true }).fill("Lab users");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(main.getByText("Lab users")).toBeVisible();

  // The groups list opens the full editor; a rename persists through the list.
  await main.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Edit group", exact: true })).toBeVisible();
  await expect(main.getByRole("tab")).toHaveText(["General", "Members", "Resource access"]);
  await page.getByLabel("Group name", { exact: true }).fill("Lab users updated");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(main.getByText("Lab users updated")).toBeVisible();

  // The members page is scoped and offers delegated local member creation (D2);
  // reactivation stays provider-only.
  await nav.getByRole("link", { name: "Members", exact: true }).click();
  await expect(main.getByText("No members")).toBeVisible();
  await expect(main.getByRole("button", { name: "Create member" })).toHaveClass(/\bui-list-action\b/);
  await page.goto(new URL(page.url()).pathname);
  await expect(main.getByText("No members")).toBeVisible();

  // A delegate creates a local member with an initial password: the role is
  // fixed, the identity stays scoped, and the new row appears in the list.
  await page.getByRole("button", { name: "Create member", exact: true }).click();
  const memberDialog = page.getByRole("dialog", { name: "Create member", exact: true });
  await memberDialog.getByLabel("Email", { exact: true }).fill(`lab.member.${stamp}@example.com`);
  await memberDialog.getByLabel("Full name", { exact: true }).fill("Lab member");
  await memberDialog.getByLabel("Password", { exact: true }).fill("A-Long-Initial-Password-1");
  await memberDialog.getByRole("button", { name: "Create member", exact: true }).click();
  await expect(main.locator("tbody tr", { hasText: `lab.member.${stamp}@example.com` })).toBeVisible();

  // The member editor exposes group membership as a server-side delta and the
  // allocated-resource grant table; the fresh organization has no allocation,
  // so both sides start from their picker-driven empty states.
  await main.locator("tbody tr", { hasText: `lab.member.${stamp}@example.com` })
    .getByRole("button", { name: "View", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Lab member", exact: true })).toBeVisible();
  await main.getByRole("tab", { name: "Groups", exact: true }).click();
  await expect(main.getByRole("tabpanel").getByText("No linked groups yet.")).toBeVisible();
  await main.getByRole("button", { name: "Add UI groups", exact: true }).click();
  await main.getByRole("checkbox", { name: "Lab users updated" }).check();
  await main.getByRole("button", { name: "Add selected" }).click();
  await main.getByRole("button", { name: "Save", exact: true }).click();
  await expect(main.getByRole("tabpanel").getByRole("link", { name: "Lab users updated" })).toBeVisible();
  await main.getByRole("tab", { name: "Resource access" }).click();
  await expect(main.getByRole("tabpanel").getByText("No workspace grants")).toBeVisible();
  await expect(main.getByRole("button", { name: "Add RGW Accounts" })).toBeDisabled();
  await main.getByRole("button", { name: "Back", exact: true }).click();
  await expect(main.locator("tbody tr", { hasText: `lab.member.${stamp}@example.com` })).toBeVisible();

  // The RGW accounts and users pages derive flat lists from the allocations;
  // a fresh organization has no allocation, so both show their empty state
  // without a creation action (there is no headroom to provision into).
  await nav.getByRole("link", { name: "RGW Accounts", exact: true }).click();
  await expect(main.getByText("No RGW accounts")).toBeVisible();
  await expect(main.getByRole("button", { name: "Create RGW account" })).toHaveCount(0);
  await nav.getByRole("link", { name: "RGW Users", exact: true }).click();
  await expect(main.getByText("No RGW users")).toBeVisible();
  const organizationId = new URL(page.url()).pathname.split("/")[2];
  await page.goto(`/organization/${organizationId}/accounts`);
  await expect(main.getByText("No RGW accounts")).toBeVisible();

  // The activity page surfaces the group-creation audit event.
  await nav.getByRole("link", { name: "Activity", exact: true }).click();
  await expect(page.getByText(/organization_group_create/)).toBeVisible();

  // Return to the groups list, then switch organization: isolation hides the
  // first organization's group because the selector keeps the current page.
  await nav.getByRole("link", { name: "Groups", exact: true }).click();
  await expect(main.getByText("Lab users updated")).toBeVisible();
  await orgSelector.click();
  await page.getByRole("option", { name: `Engineering ${stamp}` }).click();
  await expect(main.getByText("Lab users updated")).toHaveCount(0);
  await expect(page.getByText("No groups")).toBeVisible();
  await expect(orgSelector).toContainText(`Engineering ${stamp}`);

  // The second organization's dashboard is reachable and scoped to itself.
  await nav.getByRole("link", { name: "Dashboard", exact: true }).click();
  await expect(page.getByRole("heading", { name: `Engineering ${stamp}`, exact: true })).toBeVisible();

  // A deep link to an organization without delegation is refused without leaking data.
  await page.goto(`/organization/${ids[2]}`);
  await expect(page.getByText("Organization not found", { exact: true })).toBeVisible();

  // The isolated app uses Moto; inject the inventory returned for a populated
  // allocation while preserving both routes' real session and access checks.
  const allocation = {
    id: 501, storage_endpoint_id: 501, storage_endpoint_name: "Ceph capacity fixture",
    capacity_bytes: "4096", scope_kind: "zone", scope_key: "fixture-zone",
    assigned_bytes: "2048", reserved_bytes: "0", available_bytes: "2048",
    reconciliation_required: false, resources: [{
      kind: "account", id: 501, name: "Allocated RGW account", description: null,
      rgw_identifier: "RGW501", rgw_tenant: "", email: "account@example.com", quota_bytes: "1024",
    }, {
      kind: "s3_user", id: 502, name: "Allocated RGW user", description: null,
      rgw_identifier: "rgw-user", rgw_tenant: "", email: "rgw-user@example.com", quota_bytes: "1024",
    }],
  };
  await page.route(new RegExp(`/api/(?:admin/)?organizations/${ids[0]}$`), async (route) => {
    const response = await route.fetch();
    expect(response.ok()).toBe(true);
    await route.fulfill({ response, json: { ...await response.json(), allocations: [allocation] } });
  });
  const capacity = page.getByRole("region", { name: allocation.storage_endpoint_name });
  await page.goto(`/organization/${ids[0]}/allocations`);
  await expect(capacity.getByText("Allocated RGW account", { exact: false })).toBeVisible();
  await expect(capacity.getByText("Unavailable", { exact: true })).toBeVisible();
  await expect(capacity.getByRole("button")).toHaveCount(0);
  await page.reload();
  await expect(capacity.getByText("Capacity", { exact: true })).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/organization/${ids[0]}/accounts`);
  const createAccount = main.getByRole("button", { name: "Create RGW account", exact: true });
  await expect(createAccount).toBeVisible();
  expect(await createAccount.evaluate((button) => button.getBoundingClientRect().height)).toBeGreaterThanOrEqual(36);
  await expect(main.getByPlaceholder("Search by name, description, or RGW ID")).toBeVisible();
  await page.setViewportSize({ width: 1728, height: 972 });
  await page.route(`**/api/organizations/${ids[0]}/allocations/501/resources/*/*/grants`, (route) =>
    route.fulfill({ json: [] }));
  for (const resource of allocation.resources) {
    await page.goto(`/organization/${ids[0]}/${resource.kind === "account" ? "accounts" : "users"}`);
    await main.getByRole("row").filter({ hasText: resource.name }).getByRole("button", { name: "Edit", exact: true }).click();
    await expect(main.getByRole("heading", { name: `Edit ${resource.name}` })).toBeVisible();
    await expect(main.getByRole("tab")).toHaveText(["General", "User access", "Delete"]);
    await expect(main.getByText(resource.email, { exact: true })).toBeVisible();
    await expect(main.getByLabel("Storage quota", { exact: true })).toBeVisible();
    await expect(main.getByLabel("Object quota", { exact: true })).toHaveCount(0);
    await main.getByRole("tab", { name: "User access" }).click();
    await expect(main.getByRole("tabpanel").getByText("No workspace grants")).toBeVisible();
    await expect(main.getByRole("tabpanel").getByRole("button", { name: "Add UI users" })).toBeVisible();
    await expect(main.getByRole("tabpanel").getByRole("button", { name: "Add UI groups" })).toBeVisible();
  }
  await page.goto(`/admin/organizations?organization_id=${ids[0]}`);
  await page.getByRole("tab", { name: "Allocations", exact: true }).click();
  await expect(capacity.getByRole("button", { name: "Resize allocation" })).toBeVisible();
  await expect(capacity.getByRole("button", { name: "Delete allocation" })).toBeDisabled();
  await expect(capacity.getByText("Usage", { exact: true })).toHaveCount(0);
  await page.unrouteAll({ behavior: "wait" });

  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(2);
  expect(errors).toEqual([]);
  expect((await page.request.put("/api/admin/settings", { headers, data: settings })).ok()).toBe(true);
});

test("keeps the read-only access audit compact on desktop and usable on mobile", async ({ page }) => {
  const errors = collectApplicationErrors(page);
  const principal = { id: 12, email: "user@example.com", full_name: "Example User", role: "ui_user", is_active: true };
  const direct = { kind: "direct", group_id: null, group_name: null };
  const items = [
    { key: "12:platform", principal, scope: "platform", target: { id: null, name: "Platform", identifier: null }, rights: [
      { code: "ceph_admin", sources: [direct] }, { code: "storage_ops", sources: [direct] },
      { code: "manager_bucket_compare", sources: [direct] }, { code: "manager_bucket_migration", sources: [direct] },
    ] },
    { key: "12:rgw_account:42", principal, scope: "rgw_account", target: { id: 42, name: "Project01", identifier: "RGW80394397075943568" }, rights: [
      { code: "account_administrator", sources: [direct] }, { code: "portal_manager", sources: [direct] },
      { code: "manager_browser_data_access", sources: [direct] }, { code: "browser_personal_iam", sources: [direct] },
    ] },
  ];
  await page.route("**/api/settings/general", async route => {
    const response = await route.fetch();
    await route.fulfill({ json: { ...await response.json(), browser_enabled: true, browser_root_enabled: true } });
  });
  await page.route(/\/api\/admin\/access-audit(?:\?.*)?$/, route => route.fulfill({ json: {
    items, total: items.length, page: 1, page_size: 25, has_next: false,
  } }));
  await page.goto("/admin/access-audit");
  const target = page.getByText("Project01", { exact: true });
  await expect(target).toBeVisible();
  await expect(page.getByRole("button", { name: "Revoke Browser self-service" })).toHaveCount(0);
  await expect(page.getByRole("columnheader", { name: "Actions" })).toHaveCount(0);
  for (const width of [1856, 1440, 1024, 390, 320]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(target).toBeVisible();
    const geometry = await target.evaluate(element => ({
      rowHeight: element.closest("tr")?.getBoundingClientRect().height,
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    }));
    expect(geometry.overflow, `${width}px page overflow`).toBeLessThanOrEqual(1);
    if (width >= 768) {
      expect(geometry.rowHeight, `${width}px row height`).toBeLessThanOrEqual(100);
    }
  }
  await page.unrouteAll({ behavior: "wait" });
  expect(errors).toEqual([]);
});

test("saves Ceph Admin enablement through standard settings without endpoint activation", async ({ page }, testInfo) => {
  const errors = collectApplicationErrors(page);
  let enabled = false;
  const saved: boolean[] = [];
  const activationRequests: string[] = [];
  await page.route("**/api/admin/settings", async route => {
    if (route.request().method() === "PUT") {
      const settings = route.request().postDataJSON();
      enabled = settings.general.ceph_admin_enabled;
      saved.push(enabled);
      await route.fulfill({ json: settings });
      return;
    }
    const response = await route.fetch();
    const settings = await response.json();
    settings.general.ceph_admin_enabled = enabled;
    await route.fulfill({ response, json: settings });
  });
  await page.route("**/api/admin/settings/ceph-admin", async route => {
    activationRequests.push(route.request().url());
    await route.fulfill({ status: 404, json: { detail: "Removed" } });
  });
  await page.goto("/admin/general-settings");
  const toggle = page.getByRole("switch", { name: "Ceph Admin feature" });
  await toggle.click();
  await expect(toggle).toBeChecked();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Manage endpoints" })).toHaveCount(0);
  await page.getByRole("button", { name: "Save changes", exact: true }).click();
  await expect.poll(() => saved).toEqual([true]);
  await expect(page.getByRole("button", { name: "Save changes", exact: true })).toHaveCount(0);
  await toggle.click();
  await page.getByRole("button", { name: "Save changes", exact: true }).click();
  await expect.poll(() => saved).toEqual([true, false]);
  expect(activationRequests).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("ceph-admin-standard-settings.png") });
  expect(errors).toEqual([]);
  await page.unrouteAll({ behavior: "ignoreErrors" });
  await page.context().storageState({ path: E2E_ADMIN_STORAGE_STATE_PATH });
});

test("preserves configured Runtime and Supervision and requires explicit external replacements", async ({ page }, testInfo) => {
  const errors = collectApplicationErrors(page);
  await page.route(/\/api\/admin\/storage-endpoints(?:\?.*)?$/, async route => {
    const response = await route.fetch();
    const rows = await response.json();
    await route.fulfill({ response, json: [{ ...rows[0], id: 901, name: "Ceph Runtime identity", provider: "ceph", is_editable: true,
      admin_access_key: "OPERATOR", has_admin_secret: true,
      capabilities: { admin: true, account: true, metrics: false, usage: false },
      features: { ...rows[0].features, admin: { enabled: true }, account: { enabled: true }, metrics: { enabled: false }, usage: { enabled: false } },
      service_identities: [
        { kind: "runtime", mode: "managed", status: "ready", credentials_configured: true },
        { kind: "supervision", mode: "managed", status: "ready", credentials_configured: true },
      ],
      admin_ops_permissions: { users_read: true, users_write: true, accounts_read: true, accounts_write: false },
    }] });
  });
  await page.route("**/api/admin/storage-endpoints/detect-features", route => route.fulfill({ json: {
    admin: true, account: true, metrics: false, usage: false, warnings: [],
    admin_ops_permissions: { users_read: true, users_write: true, accounts_read: true, accounts_write: false },
    credential_checks: { admin: { status: "valid" }, runtime: { status: "not_configured" }, supervision: { status: "not_configured" } },
  } }));
  await page.goto("/admin/storage-endpoints/901");
  await page.getByRole("tab", { name: "Credentials", exact: true }).click();
  await expect(page.getByRole("group", { name: "Runtime Read Ops", exact: true }).getByText("Configured", { exact: true })).toBeVisible();
  await expect(page.getByRole("group", { name: "Supervision Ops", exact: true }).getByText("Configured", { exact: true })).toBeVisible();
  await expect(page.getByText("Recommended Admin Ops", { exact: true })).toBeVisible();
  await expect(page.getByText("Advanced: restrict Admin Ops permissions", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Runtime access key", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Supervision access key", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Ceph Admin access key", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("Ceph Admin secret key", { exact: true })).toHaveValue("");
  await expect(page.getByRole("switch", { name: "Allow Ceph Admin on this endpoint" })).toBeVisible();
  await page.getByLabel("Identity management").selectOption("external");
  await expect(page.getByText(/Pending save · Current saved configuration: Managed by BucketReef/)).toBeVisible();
  await expect(page.getByText(/Saving replaces and revokes those managed identities/)).toBeVisible();
  await expect(page.getByLabel("Runtime access key", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("Runtime secret key", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("Supervision access key", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("Supervision secret key", { exact: true })).toHaveValue("");
  await page.getByText("Prepare Ceph Admin keys", { exact: true }).click();
  await expect(page.getByLabel("Ceph Admin access key", { exact: true })).toBeVisible();
  for (const label of ["Runtime access key", "Runtime secret key", "Supervision access key", "Supervision secret key"]) {
    await expect(page.getByLabel(label, { exact: true })).toHaveAttribute("required", "");
  }
  await page.screenshot({ path: testInfo.outputPath("runtime-external-replacement.png") });
  expect(errors).toEqual([]);
  await page.context().storageState({ path: E2E_ADMIN_STORAGE_STATE_PATH });
});

for (const mode of ["managed", "external"] as const) {
  test(`saves Ceph Admin only in ${mode} mode without requiring service keys`, async ({ page }, testInfo) => {
    const errors = collectApplicationErrors(page);
    let saved: Record<string, unknown> | null = null;
    let reconciliations = 0;
    const template = (await (await page.request.get("/api/admin/storage-endpoints")).json())[0];
    await page.route(/\/api\/admin\/storage-endpoints(?:\?.*)?$/, async route => {
      if (route.request().method() === "POST") saved = route.request().postDataJSON();
      const endpoint = { ...template, ...saved, id: 902, name: "Ceph Admin only", provider: "ceph",
        is_editable: true, admin_access_key: null, has_admin_secret: false, ceph_admin_allowed: true,
        capabilities: { admin: false, account: false, metrics: false, usage: false },
        features: { ...template.features, admin: { enabled: false }, account: { enabled: false },
          metrics: { enabled: false }, usage: { enabled: false } },
        service_identities: [
          { kind: "runtime", mode, status: mode === "managed" ? "not_provisioned" : "missing", credentials_configured: false },
          { kind: "supervision", mode, status: mode === "managed" ? "not_provisioned" : "missing", credentials_configured: false },
          { kind: "ceph_admin", mode: "external", status: "ready", credentials_configured: true },
        ],
      };
      delete endpoint.ceph_admin_access_key;
      delete endpoint.ceph_admin_secret_key;
      await route.fulfill({ json: route.request().method() === "POST" ? endpoint : saved ? [endpoint] : [] });
    });
    await page.route("**/api/admin/storage-endpoints/*/service-identities/reconcile", async route => {
      reconciliations += 1;
      await route.fulfill({ status: 500, json: { detail: "Unused service identities must not be created" } });
    });
    await page.route("**/api/admin/storage-endpoints/detect-features", async route => {
      const payload = route.request().postDataJSON();
      await route.fulfill({ json: { admin: false, account: false, metrics: false, usage: false, warnings: [],
        credential_checks: { admin: { status: "not_configured" }, runtime: { status: "not_configured" },
          supervision: { status: "not_configured" },
          ceph_admin: { status: payload.ceph_admin_access_key && payload.ceph_admin_secret_key ? "valid" : "not_configured" } },
      } });
    });
    await page.goto("/admin/storage-endpoints");
    await page.getByRole("button", { name: "New endpoint" }).click();
    await page.getByLabel("Endpoint name", { exact: true }).fill("Ceph Admin only");
    await page.getByLabel("S3 endpoint URL", { exact: true }).fill("https://ceph-only.example.test");
    await page.getByRole("tab", { name: "Credentials", exact: true }).click();
    await page.getByLabel("Identity management").selectOption(mode);
    await page.getByRole("switch", { name: "Allow Ceph Admin on this endpoint" }).click();
    await page.getByLabel("Ceph Admin access key", { exact: true }).fill("FIXTURE-CEPH-AK");
    await page.getByLabel("Ceph Admin secret key", { exact: true }).fill("FIXTURE-CEPH-SK");
    await expect(page.getByLabel("Admin access key", { exact: true })).not.toHaveAttribute("required", "");
    if (mode === "external") {
      for (const label of ["Runtime access key", "Runtime secret key", "Supervision access key", "Supervision secret key"]) {
        await expect(page.getByLabel(label, { exact: true })).not.toHaveAttribute("required", "");
      }
    }
    await page.getByRole("tab", { name: "Capabilities & health", exact: true }).click();
    await expect(page.getByRole("switch", { name: "Metrics enabled", exact: true })).toBeDisabled();
    await expect(page.getByRole("switch", { name: "Usage Log enabled", exact: true })).toBeDisabled();
    await page.getByRole("tab", { name: "Credentials", exact: true }).click();
    await page.screenshot({ path: testInfo.outputPath(`ceph-admin-only-${mode}.png`) });
    await page.getByRole("button", { name: "Create endpoint", exact: true }).click();
    await expect.poll(() => saved).toMatchObject({ ceph_admin_allowed: true, service_identity_mode: mode,
      ceph_admin_access_key: "FIXTURE-CEPH-AK", ceph_admin_secret_key: "FIXTURE-CEPH-SK" });
    await expect(page.getByRole("heading", { name: "S3 Endpoints", exact: true })).toBeVisible();
    await page.unrouteAll({ behavior: "wait" });
    expect(reconciliations).toBe(0);
    expect(errors).toEqual([]);
  });
}

test("keeps Ceph Admin usage composition available without supervision metric requests", async ({ page }, testInfo) => {
  const errors = collectApplicationErrors(page);
  const metricRequests: string[] = [];
  const cephAdminUser = (user: User) => ({
    ...user, can_access_ceph_admin: true,
    effective_access: { ...user.effective_access, can_access_ceph_admin: true },
  });
  await page.route("**/api/auth/session", async route => {
    const response = await route.fetch();
    const session = await response.json();
    await route.fulfill({ response, json: { ...session, user: cephAdminUser(session.user) } });
  });
  // The workspace switcher refreshes the same effective access through /users/me.
  await page.route("**/api/users/me", async route => {
    const response = await route.fetch();
    await route.fulfill({ response, json: cephAdminUser(await response.json()) });
  });
  await page.route("**/api/settings/general", async route => {
    const response = await route.fetch();
    const settings = await response.json();
    await route.fulfill({ response, json: { ...settings, ceph_admin_enabled: true } });
  });
  await page.route("**/api/me/workspace-access", route => route.fulfill({ json: {
    admin: { available: true, context_count: 0 }, ceph_admin: { available: true, context_count: 1 },
    storage_ops: { available: false, context_count: 0 }, manager: { available: false, context_count: 0 },
    portal: { available: false, context_count: 0 }, browser: { available: true, context_count: 1 },
    organization: { available: false, context_count: 0 },
  } }));
  await page.route("**/api/ceph-admin/endpoints", route => route.fulfill({ json: [{
    id: 902, name: "Ceph Admin only", endpoint_url: "https://ceph-only.example.test", is_default: true,
    capabilities: { admin: false, account: false, metrics: false, usage: false }, tags: [],
  }] }));
  await page.route("**/api/ceph-admin/endpoints/902/access*", route => route.fulfill({ json: {
    endpoint_id: 902, can_admin: true, can_accounts: true, can_metrics: false, availability_status: "available",
  } }));
  await page.route("**/api/ceph-admin/endpoints/902/metrics/*", async route => {
    metricRequests.push(route.request().url());
    await route.fulfill({ status: 500, json: { detail: "Supervision unavailable" } });
  });
  await page.route("**/api/ceph-admin/endpoints/902/usage-stats/latest", route => route.fulfill({ json: { aggregate: {
    scope_kind: "ceph_admin", scope_id: "902", scope_name: "Ceph Admin only", bucket_count: 3,
    buckets_with_snapshot: 2, missing_bucket_count: 1, partial_scan_count: 0, object_version_count: 4,
    current_version_count: 3, noncurrent_version_count: 1, delete_marker_count: 0, total_bytes: 4096,
    current_bytes: 3072, noncurrent_bytes: 1024, warnings: [], data_type_distribution: [],
    storage_class_distribution: [], size_distribution: [], age_distribution: [], current_vs_noncurrent: [],
  } } }));
  await page.goto("/ceph-admin/metrics?ep=902");
  await expect(page.getByRole("heading", { name: "Usage & Metrics", exact: true })).toBeVisible();
  await expect(page.getByText("Supervision credentials are not configured for this endpoint.", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Usage composition", exact: true }).click();
  await expect(page.getByText("2 / 3 buckets covered", { exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("ceph-admin-only-composition.png") });
  await page.getByRole("tab", { name: "Traffic", exact: true }).click();
  await expect(page.getByText("Supervision credentials are not configured for this endpoint.", { exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("ceph-admin-only-traffic.png") });
  await page.unrouteAll({ behavior: "wait" });
  expect(metricRequests).toEqual([]);
  expect(errors).toEqual([]);
});

test("keeps the compact endpoint inventory authenticated and preserves filters through its editor", async ({ page }, testInfo) => {
  const errors = collectApplicationErrors(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/admin/storage-endpoints");
  await expect(page.getByRole("heading", { name: "S3 Endpoints" })).toBeVisible();
  await expect(page.locator("tbody tr").first().locator(".endpoint-name")).toBeVisible();
  const name = await page.locator(".endpoint-name").first().innerText();
  await page.getByRole("searchbox", { name: "Search" }).fill(name);
  await page.locator(".endpoint-actions [data-table-default-action]").first().click();
  await expect(page.getByRole("tab")).toHaveCount(3);
  await page.getByRole("tab", { name: "Credentials", exact: true }).click();
  await page.getByRole("tab", { name: "Capabilities & health", exact: true }).click();
  await page.getByRole("button", { name: "Back to endpoints", exact: true }).first().click();
  await expect(page.getByRole("searchbox", { name: "Search" })).toHaveValue(name);
  await page.screenshot({ path: testInfo.outputPath("endpoints-authenticated.png") });
  await page.reload();
  await expect(page.getByRole("heading", { name: "S3 Endpoints" })).toBeVisible();
  expect((await page.request.get("/api/auth/session")).ok()).toBe(true);
  expect(errors).toEqual([]);
});

test("keeps an authenticated administrator session across reloads", async ({
  page,
}) => {
  const applicationErrors = collectApplicationErrors(page);

  await page.goto("/admin");
  await expect(page).toHaveURL(/\/admin(?:\?.*)?$/);
  await expect(
    page.getByRole("heading", { name: "Admin overview" }),
  ).toBeVisible();
  expect((await page.request.get("/api/auth/session")).ok()).toBe(true);

  await page.reload();
  await expect(page).toHaveURL(/\/admin(?:\?.*)?$/);
  await expect(
    page.getByRole("heading", { name: "Admin overview" }),
  ).toBeVisible();
  expect(applicationErrors).toEqual([]);
});

test("keeps all production readiness levels visible across desktop and mobile", async ({
  page,
}) => {
  const applicationErrors = collectApplicationErrors(page);

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/admin/production-readiness");
  await expect(
    page.getByRole("heading", { name: "Production readiness" }),
  ).toBeVisible();
  const overview = page.getByLabel("Readiness levels");
  await expect(overview).toBeVisible();
  await expect(overview.locator("dt")).toHaveText([
    "Blocked",
    "Critical",
    "Warning",
    "Manual",
    "OK",
  ]);
  const successfulChecks = page.getByText(/Show \d+ successful checks?/);
  await successfulChecks.click();
  await expect(successfulChecks.locator("xpath=ancestor::details")).toHaveAttribute(
    "open",
    "",
  );

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(overview).toBeVisible();
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth - innerWidth),
  ).toBeLessThanOrEqual(2);
  expect(applicationErrors).toEqual([]);
});

test("shows the compact administrator profile and protects the mandatory passkey", async ({
  page,
}) => {
  const applicationErrors = collectApplicationErrors(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/admin/profile?tab=security");
  await expect(page.getByRole("heading", { name: "My profile" })).toBeVisible();
  await page.getByRole("button", { name: "Manage passkeys" }).click();
  await expect(
    page.getByRole("button", { name: "Remove passkey" }),
  ).toBeDisabled();
  await expect(
    page.getByText(
      "Add another passkey before removing the last required one.",
    ),
  ).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("tab", { name: "Profile and preferences" }).click();
  await expect(
    page.getByRole("switch", { name: "Global quota watch" }),
  ).toBeVisible();
  await page.reload();
  await expect(
    page.getByRole("heading", { name: "Identity", exact: true }),
  ).toBeVisible();
  expect((await page.request.get("/api/auth/session")).ok()).toBe(true);
  expect(applicationErrors).toEqual([]);
});

for (const theme of ["light", "dark"] as const) {
  for (const width of [1440, 390]) {
    test(`renders all compact settings in ${theme} at ${width}px`, async ({
      page,
    }, testInfo) => {
      const errors = collectApplicationErrors(page);
      await page.setViewportSize({ width, height: 900 });
      await page.addInitScript(
        (value) => localStorage.setItem("theme", value),
        theme,
      );
      await page.goto("/admin/general-settings");
      const portal = page.getByRole("switch", { name: "Portal feature" });
      await expect(portal).toBeEnabled();
      if (!(await portal.isChecked())) {
        await portal.click();
        await page.getByRole("button", { name: "Save changes" }).click();
        await expect(page.getByRole("status")).toContainText("Settings saved.");
      }
      const routes = [
        ["general-settings", "Available workspaces"],
        ["browser-settings", "Workspace availability"],
        ["manager-settings", "Usage and metrics"],
        ["portal-settings", "Access and creation"],
        ["authentication-settings", "Identity security policy"],
        ["key-rotation", "Previous keys"],
      ];
      for (const [route, section] of routes) {
        await page.goto(`/admin/${route}`);
        await expect(
          page.getByRole("heading", { name: section, exact: true }),
        ).toBeVisible();
        await expect(
          page.locator(".settings-section-compact").first(),
        ).toBeVisible();
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth - innerWidth,
          ),
        ).toBeLessThanOrEqual(2);
        if (width === 390) {
          const undersized = await page
            .locator("main :is(.settings-control, .settings-switch-target, .settings-tristate-option):visible")
            .evaluateAll((controls) => controls.flatMap((control) => {
              const height = control.getBoundingClientRect().height;
              const minimum = control.matches("input:not([type=file]), select, textarea") ? 38 : 44;
              if (height >= minimum) return [];
              const label = control.getAttribute("aria-label") ?? (control.id || control.textContent?.trim());
              return [{ label, height, minimum }];
            }));
          expect(undersized, `Undersized settings controls on ${route}`).toEqual([]);
        }
        await page.screenshot({
          path: testInfo.outputPath(`${route}-${theme}-${width}.png`),
          fullPage: true,
          animations: "disabled",
        });
      }
      for (const kind of ["oidc", "ldap"] as const) {
        await page.goto(`/admin/authentication-settings/${kind}/new`);
        await expect(
          page.getByRole("heading", {
            name: `Add ${kind.toUpperCase()} provider`,
          }),
        ).toBeVisible();
        const providerId = page.getByRole("textbox", {
          name: kind === "ldap" ? "LDAP Provider ID" : "Provider ID",
          exact: true,
        });
        const controlHeight = await providerId.evaluate(
          (element) => element.getBoundingClientRect().height,
        );
        if (width === 1440) expect(controlHeight).toBe(28);
        else expect(controlHeight).toBeGreaterThanOrEqual(38);
        const sidebar = page.locator(
          `aside[data-sidebar-variant="${width === 390 ? "mobile" : "desktop"}"]`,
        );
        if (width === 1440) {
          await expect(
            sidebar.locator('a[href="/admin/authentication-settings"]'),
          ).toHaveAttribute("aria-current", "page");
          await page.getByRole("button", { name: "Collapse sidebar" }).click();
          await expect(
            sidebar.locator('a[href="/admin/authentication-settings"]'),
          ).toHaveAttribute("aria-current", "page");
          await page.getByRole("button", { name: "Expand sidebar" }).click();
        } else {
          await page
            .getByRole("button", { name: "Open navigation", exact: true })
            .click();
          const authenticationLink = sidebar.locator(
            'a[href="/admin/authentication-settings"]',
          );
          await expect(authenticationLink).toBeVisible();
          await expect(authenticationLink).toHaveAttribute("aria-current", "page");
          await page.keyboard.press("Escape");
          await expect(sidebar).toHaveCount(0);
        }
        expect(
          await page.evaluate(
            () => document.documentElement.scrollWidth - innerWidth,
          ),
        ).toBeLessThanOrEqual(2);
        await page.screenshot({
          path: testInfo.outputPath(`${kind}-${theme}-${width}.png`),
          animations: "disabled",
        });
        await providerId.fill("draft-only");
        await page
          .getByRole("button", { name: "Back to authentication" })
          .click();
        await expect(page.getByRole("dialog")).toHaveCount(1);
        await page.getByRole("button", { name: "Discard changes" }).click();
        await expect(page).toHaveURL(/\/admin\/authentication-settings$/);
      }
      expect(errors).toEqual([]);
    });
  }
}

test("keeps branding preview local and applies a custom accent only after a successful save", async ({
  page,
}, testInfo) => {
  await page.goto("/admin/general-settings");
  const picker = page.getByLabel("Primary color picker");
  await expect(picker).toBeVisible();
  const original = await picker.inputValue();
  const rootColor = () =>
    page.evaluate(() =>
      getComputedStyle(document.documentElement).getPropertyValue(
        "--ui-primary-600-rgb",
      ),
    );
  const before = await rootColor();
  await picker.fill("#7c3aed");
  expect(await rootColor()).toBe(before);
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByRole("status")).toContainText("Settings saved.");
  expect(await rootColor()).not.toBe(before);
  await page.screenshot({
    path: testInfo.outputPath("settings-custom-accent.png"),
    fullPage: true,
    animations: "disabled",
  });
  await picker.fill(original);
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByRole("status")).toContainText("Settings saved.");
});

test("renders supervised dashboard totals and partial failures with a real admin session", async ({ page }, testInfo) => {
  const errors = collectApplicationErrors(page);
  for (const kind of ["scope", "storage", "traffic"]) {
    const response = await page.request.get(`/api/admin/stats/dashboard/${kind}`);
    expect(response.status()).toBe(200);
    if (kind !== "scope") {
      const first = await response.json();
      const cached = await (await page.request.get(`/api/admin/stats/dashboard/${kind}`)).json();
      expect(cached.cache.hit).toBe(true);
      expect(cached.cache.expires_at).toBe(first.cache.expires_at);
      expect(cached[kind === "storage" ? "generated_at" : "end"]).toBe(first[kind === "storage" ? "generated_at" : "end"]);
    }
  }
  const collectedAt = new Date(Date.now() - 5 * 60000).toISOString();
  const cache = { hit: true, expires_at: new Date(Date.now() + 25 * 60000).toISOString() };
  let partial = false;
  const endpoints = [
    { endpoint_id: 901, name: "Ceph Production", storage_enabled: true, traffic_enabled: true },
    { endpoint_id: 902, name: "Ceph Archive", storage_enabled: true, traffic_enabled: true },
  ];
  await page.route("**/api/settings/general", async route => {
    const response = await route.fetch();
    await route.fulfill({ json: { ...await response.json(), endpoint_status_enabled: true } });
  });
  await page.route("**/api/admin/health/overview?**", route => route.fulfill({ json: {
    endpoints: [
      { endpoint_id: 901, availability_pct: 100 },
      { endpoint_id: 902, availability_pct: 90 },
      { endpoint_id: 903, availability_pct: 0 },
    ],
  } }));
  await page.route("**/api/admin/stats/dashboard/scope", route => route.fulfill({ json: { endpoints } }));
  await page.route("**/api/admin/stats/dashboard/storage", route => route.fulfill({ json: {
    generated_at: collectedAt, cache,
    storage_totals: { bucket_count: partial ? 7 : 17, object_count: 240, used_bytes: 4096 },
    coverage: { eligible_count: 2, contributing_count: partial ? 1 : 2, complete_count: partial ? 1 : 2,
      issues: partial ? [{ endpoint_id: 902, name: "Ceph Archive", reason: "RGW temporarily unavailable" }] : [] },
    measurements: Object.fromEntries(["bucket_count", "object_count", "used_bytes"].map(key => [key, { contributing_count: partial ? 1 : 2, complete_count: partial ? 1 : 2 }])),
  } }));
  await page.route("**/api/admin/stats/dashboard/traffic", route => route.fulfill({ json: {
    window: "day", end: collectedAt, cache, series: [{ timestamp: collectedAt, ops: 30 }],
    totals: { ops: 30, success_ops: 27, success_rate: .9 },
    coverage: { eligible_count: 2, contributing_count: 2, complete_count: 2, issues: [] },
  } }));
  await page.goto("/admin");
  const card = page.getByRole("region", { name: "Storage & traffic" });
  await expect(card.getByText("Managed & supervised Ceph")).toBeVisible();
  await expect(card.getByRole("status")).toHaveCount(0);
  await expect(card.getByText("17", { exact: true })).toBeVisible();
  await expect(card.getByText("95%", { exact: true })).toBeVisible();
  await expect(page.getByRole("tooltip")).toHaveCount(0);
  await page.getByRole("button", { name: "About storage and traffic metrics" }).focus();
  const details = page.getByRole("tooltip");
  await expect(details.getByRole("row", { name: /Storage 2\/2/ })).toBeVisible();
  await expect(details.getByRole("row", { name: /Traffic 2\/2/ })).toBeVisible();
  await expect(details.getByRole("row", { name: /Availability 2\/2/ })).toBeVisible();
  await expect(details.getByText(/Storage and traffic are cached for up to 30 minutes/)).toBeVisible();
  await expect(details.locator("time")).toHaveCount(2);
  await expect(details.locator("time").first()).toHaveAttribute("datetime", collectedAt);
  await expect(details.locator("time").last()).toHaveAttribute("datetime", collectedAt);
  await page.keyboard.press("Escape");
  await expect(details).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Refresh admin dashboard" })).toHaveAttribute("title", /respect the cache for up to 30 minutes/);
  await page.screenshot({ path: testInfo.outputPath("dashboard-supervised-complete.png") });
  partial = true;
  await page.getByRole("button", { name: "Refresh admin dashboard" }).click();
  await expect(card.getByText("Storage partial", { exact: true })).toBeVisible();
  await expect(card.getByText("7", { exact: true })).toBeVisible();
  await expect(card.getByText("30", { exact: true })).toBeVisible();
  await expect(card.getByText("95%", { exact: true })).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("dashboard-supervised-partial.png") });
  await page.getByRole("button", { name: "About storage and traffic metrics" }).click();
  await expect(details.getByRole("row", { name: /Storage 1\/2/ })).toBeVisible();
  await expect(details.getByText(/Storage: Partial data.*Ceph Archive: RGW temporarily unavailable/)).toBeVisible();
  await expect(details.locator("time").first()).toHaveAttribute("datetime", collectedAt);
  await expect(details.locator("time").last()).toHaveAttribute("datetime", collectedAt);
  await page.screenshot({ path: testInfo.outputPath("dashboard-supervised-partial-details.png") });
  await page.keyboard.press("Escape");
  await page.reload();
  await expect(card.getByText("7", { exact: true })).toBeVisible();
  expect((await page.request.get("/api/auth/session")).ok()).toBe(true);
  expect(errors).toEqual([]);
});
