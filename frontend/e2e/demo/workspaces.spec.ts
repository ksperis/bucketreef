import { test, expect } from "@playwright/test";
import { demoApi, openDemo } from "./helpers";
import demoVersion from "../../demo-data-version.json" with { type: "json" };

test("demo revokes saved Alex Martin Browser grants from version 12 data", async ({ page }) => {
  await openDemo(page, "/admin?demoPersona=admin");
  expect((await demoApi(page, "/admin/users/1", "PATCH", {
    account_links: [{ account_id: 104, manager_role: null, portal_role: null, browser_mode: "personal_iam", allow_manager_browser_data_access: false }],
    s3_user_links: [{ s3_user_id: 10100, manager_access: false, browser_mode: "personal_key", allow_manager_browser_data_access: false }],
    browser_s3_connection_ids: [301],
  })).status).toBe(200);
  expect((await demoApi(page, "/admin/users/2", "PATCH", { full_name: "Saved local manager" })).status).toBe(200);
  expect((await demoApi(page, "/me/workspace-access")).data.browser.available).toBe(true);
  await page.evaluate(() => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open("bucketreef-demo", 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("demo", "readwrite");
      const store = tx.objectStore("demo");
      const read = store.get("state");
      read.onsuccess = () => store.put({ ...read.result, demoDataVersion: 12 }, "state");
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));

  for (let reload = 0; reload < 2; reload++) {
    await page.reload();
    await expect(page.locator("main")).toBeVisible();
    expect((await demoApi(page, "/users/me")).data.full_name).toBe("Alex Martin");
    expect((await demoApi(page, "/me/workspace-access")).data).toMatchObject({
      admin: { available: true }, browser: { available: false, context_count: 0 }, default_workspace: "admin",
    });
    await expect(page.getByRole("button", { name: "Switch workspace", exact: true })).toHaveCount(0);
    expect((await demoApi(page, "/me/execution-contexts?workspace=browser")).data).toEqual([]);
    for (const context of ["104", "s3u-10100", "conn-301"]) {
      expect((await demoApi(page, `/browser/buckets?context_id=${context}`)).status).toBe(403);
    }
    expect((await demoApi(page, "/admin/users/1")).data).toMatchObject({ account_links: [], s3_user_links: [], s3_connection_details: [] });
    expect((await demoApi(page, "/admin/users/2")).data.full_name).toBe("Saved local manager");
  }
});

test("demo removes saved Manager Browser association grants from version 10 data", async ({ page }) => {
  await openDemo(page, "/admin?demoPersona=admin");
  await page.evaluate(() => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open("bucketreef-demo", 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("demo", "readwrite");
      const store = tx.objectStore("demo");
      const read = store.get("state");
      read.onsuccess = () => {
        const envelope = read.result;
        for (const principal of [...envelope.state.users, ...envelope.state.groups]) {
          for (const link of [...principal.account_links, ...principal.s3_user_links]) {
            link.allow_manager_browser_data_access = true;
          }
        }
        for (const account of envelope.state.accounts) {
          for (const link of [...account.user_links, ...account.group_links]) {
            link.allow_manager_browser_data_access = true;
          }
        }
        store.put({ ...envelope, demoDataVersion: 10 }, "state");
      };
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));

  await page.reload();
  await expect(page.locator("main")).toBeVisible();
  const saved = await page.evaluate(() => new Promise<{ version: number; grants: boolean[] }>((resolve, reject) => {
    const request = indexedDB.open("bucketreef-demo", 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("demo", "readonly");
      const read = tx.objectStore("demo").get("state");
      read.onsuccess = () => {
        const state = read.result.state;
        const grants = [
          ...state.users.flatMap((principal: { account_links: { allow_manager_browser_data_access: boolean }[]; s3_user_links: { allow_manager_browser_data_access: boolean }[] }) => [
            ...principal.account_links.map(link => link.allow_manager_browser_data_access),
            ...principal.s3_user_links.map(link => link.allow_manager_browser_data_access),
          ]),
          ...state.groups.flatMap((principal: { account_links: { allow_manager_browser_data_access: boolean }[]; s3_user_links: { allow_manager_browser_data_access: boolean }[] }) => [
            ...principal.account_links.map(link => link.allow_manager_browser_data_access),
            ...principal.s3_user_links.map(link => link.allow_manager_browser_data_access),
          ]),
          ...state.accounts.flatMap((account: { user_links: { allow_manager_browser_data_access: boolean }[]; group_links: { allow_manager_browser_data_access: boolean }[] }) => [
            ...account.user_links.map(link => link.allow_manager_browser_data_access),
            ...account.group_links.map(link => link.allow_manager_browser_data_access),
          ]),
        ];
        resolve({ version: read.result.demoDataVersion, grants });
      };
      read.onerror = () => reject(read.error);
      tx.oncomplete = () => db.close();
    };
  }));

  expect(saved.version).toBe(demoVersion.demoDataVersion);
  expect(saved.grants.length).toBeGreaterThan(0);
  expect(saved.grants.every(granted => granted === false)).toBe(true);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("demo disables the embedded Manager Browser surface and direct route", async ({ page }) => {
  await openDemo(page, "/manager?demoPersona=manager&ctx=104");
  await expect(page.locator('a[href^="/manager/browser"]')).toHaveCount(0);
  expect((await demoApi(page, "/manager/buckets?context_id=104")).status).toBe(200);
  expect((await demoApi(page, "/me/execution-contexts?workspace=browser")).data).toEqual([]);
  expect((await demoApi(page, "/browser/buckets?context_id=104")).status).toBe(403);
  const embeddedStatus = await page.evaluate(async () => (await fetch("/api/browser/buckets?context_id=104", {
    headers: { "X-S3-Workspace": "manager-browser" },
  })).status);
  expect(embeddedStatus).toBe(403);

  await page.goto("/manager/browser?ctx=104");
  await expect(page.getByText(/The Browser feature is disabled/)).toBeVisible();
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("demo migrates implicit RGW User Manager access and preserves Browser-only grants", async ({ page }) => {
  await openDemo(page, "/admin?demoPersona=admin");
  await page.evaluate(() => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open("bucketreef-demo", 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("demo", "readwrite");
      const store = tx.objectStore("demo");
      const read = store.get("state");
      read.onsuccess = () => {
        const envelope = read.result;
        for (const [principals, implicitId, browserOnlyId] of [
          [envelope.state.users, 2, 9],
          [envelope.state.groups, 202, 203],
        ] as const) {
          const implicit = principals.find((principal: { id: number }) => principal.id === implicitId).s3_user_links[0];
          delete implicit.manager_access;
          const browserOnly = principals.find((principal: { id: number }) => principal.id === browserOnlyId).s3_user_links[0];
          Object.assign(browserOnly, { manager_access: false, browser_mode: "shared_key", allow_manager_browser_data_access: false });
        }
        store.put({ ...envelope, demoDataVersion: 8 }, "state");
      };
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));

  for (let reload = 0; reload < 2; reload++) {
    await page.reload();
    await expect(page.locator("main")).toBeVisible();
    for (const path of ["/admin/users/2", "/admin/groups/202"]) {
      expect((await demoApi(page, path)).data.s3_user_links[0]).toMatchObject({ manager_access: true });
    }
    for (const path of ["/admin/users/9", "/admin/groups/203"]) {
      expect((await demoApi(page, path)).data.s3_user_links[0]).toMatchObject({ manager_access: false, browser_mode: "shared_key" });
    }
  }

  const missing = { s3_user_id: 10100, allow_manager_browser_data_access: false };
  for (const path of ["/admin/users/2", "/admin/groups/202"]) {
    expect((await demoApi(page, path, "PATCH", { s3_user_links: [missing] })).status).toBe(422);
  }
  expect((await demoApi(page, "/admin/users/2")).data.s3_user_links[0]).toMatchObject({ manager_access: true });
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("demo migrates explicit shared connection rights without changing saved grants", async ({ page }) => {
  await openDemo(page, "/admin?demoPersona=admin");
  await page.evaluate(() => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open("bucketreef-demo", 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("demo", "readwrite");
      const store = tx.objectStore("demo");
      const read = store.get("state");
      read.onsuccess = () => {
        const envelope = read.result;
        const connection = envelope.state.connections.find((item: { id: number }) => item.id === 301);
        const user = envelope.state.users.find((item: { id: number }) => item.id === 2);
        const group = envelope.state.groups.find((item: { id: number }) => item.id === 202);
        delete connection.user_details[0].manager_access;
        delete connection.user_details[0].browser_access;
        connection.group_details = [{
          id: group.id, name: group.name, avatar: group.avatar,
          manager_access: false, browser_access: true,
        }];
        user.s3_connection_details = [{ id: connection.id, name: connection.name }];
        group.s3_connection_details = [{
          id: connection.id, name: connection.name, manager_access: false, browser_access: true,
        }];
        store.put({ ...envelope, demoDataVersion: 9 }, "state");
      };
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));

  for (let reload = 0; reload < 2; reload++) {
    await page.reload();
    await expect(page.locator("main")).toBeVisible();
    const user = (await demoApi(page, "/admin/users/2")).data;
    const group = (await demoApi(page, "/admin/groups/202")).data;
    expect(user.s3_connection_details).toMatchObject([
      { id: 301, manager_access: true, browser_access: false },
      { id: 302, manager_access: true, browser_access: false },
    ]);
    expect(user.effective_access.s3_connection_details).toContainEqual({ id: 301, name: user.s3_connection_details[0].name });
    expect(group.s3_connection_details).toMatchObject([{ id: 301, manager_access: false, browser_access: true }]);
  }
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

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
    if (profile === "admin") {
      await expect(page.getByRole("link", { name: "Organizations", exact: true })).toHaveCount(0);
    }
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

test("demo upgrades saved profile grants without resetting the scenario", async ({ page }) => {
  await openDemo(page, "/admin?demoPersona=admin");
  for (const id of [1, 5]) {
    expect((await demoApi(page, `/admin/users/${id}`, "PATCH", {
      can_access_ceph_admin: true,
      account_links: [{ account_id: 101, manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false }],
      s3_user_links: [{ s3_user_id: 10100, manager_access: true, allow_manager_browser_data_access: false }],
      group_ids: [202],
    })).status).toBe(200);
  }
  expect((await demoApi(page, "/admin/users/3", "PATCH", {
    s3_user_links: [{ s3_user_id: 10200, manager_access: true, allow_manager_browser_data_access: false }],
    group_ids: [204],
  })).status).toBe(200);
  expect((await demoApi(page, "/admin/users/2", "PATCH", { full_name: "Saved local manager" })).status).toBe(200);
  await page.evaluate(() => new Promise<void>((resolve, reject) => {
    const request = indexedDB.open("bucketreef-demo", 1);
    request.onerror = () => reject(request.error);
    request.onsuccess = () => {
      const db = request.result;
      const tx = db.transaction("demo", "readwrite");
      const store = tx.objectStore("demo");
      const read = store.get("state");
      read.onsuccess = () => store.put({ ...read.result, demoDataVersion: 5 }, "state");
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));

  await page.reload();
  await expect(page.locator("main")).toBeVisible();
  for (const [id, cephAdmin] of [[1, false], [5, true]] as const) {
    expect((await demoApi(page, `/admin/users/${id}`)).data).toMatchObject({
      can_access_ceph_admin: cephAdmin,
      account_links: [], s3_user_links: [], group_details: [],
      effective_access: { can_access_ceph_admin: cephAdmin, account_links: [], s3_user_details: [] },
    });
    expect((await demoApi(page, "/admin/accounts/101")).data.user_links.map((link: { user_id: number }) => link.user_id)).not.toContain(id);
  }
  expect((await demoApi(page, "/admin/users/2")).data.full_name).toBe("Saved local manager");
  expect((await demoApi(page, "/admin/users/3")).data).toMatchObject({
    full_name: "Jordan Martin", s3_user_links: [], group_details: [],
    effective_access: { s3_user_details: [] },
  });
  const adminAccess = (await demoApi(page, "/me/workspace-access")).data;
  expect(adminAccess).toMatchObject({ admin: { available: true }, ceph_admin: { available: false }, manager: { available: false }, portal: { available: false }, browser: { available: false } });
  await expect(page.getByRole("button", { name: "Switch workspace", exact: true })).toHaveCount(0);

  await page.getByLabel("Demo profile", { exact: true }).selectOption("ceph-admin");
  await expect(page).toHaveURL(/\/ceph-admin(?:\?|$)/);
  await expect(page.locator("main")).toBeVisible();
  expect((await demoApi(page, "/me/workspace-access")).data).toMatchObject({ admin: { available: true }, ceph_admin: { available: true }, manager: { available: false }, portal: { available: false }, browser: { available: false }, default_workspace: "ceph-admin" });
  await page.getByRole("button", { name: "Switch workspace", exact: true }).click();
  await expect(page.getByRole("listbox", { name: "Switch workspace" }).getByRole("option")).toHaveCount(2);

  await page.getByLabel("Demo profile", { exact: true }).selectOption("member");
  await expect(page).toHaveURL(/\/portal(?:\?|$)/);
  await expect(page.locator("main")).toBeVisible();
  expect((await demoApi(page, "/users/me")).data.full_name).toBe("Jordan Martin");
  expect((await demoApi(page, "/me/workspace-access")).data).toMatchObject({ manager: { available: false }, portal: { available: true }, browser: { available: true }, default_workspace: "portal" });
  await page.getByRole("button", { name: "Switch workspace", exact: true }).click();
  const memberOptions = page.getByRole("listbox", { name: "Switch workspace" }).getByRole("option");
  await expect(memberOptions).toHaveCount(2);
  await expect(memberOptions.filter({ hasText: "Portal" })).toHaveCount(1);
  await expect(memberOptions.filter({ hasText: "Browser" })).toHaveCount(1);

  await page.getByLabel("Demo profile", { exact: true }).selectOption("admin");
  await expect(page).toHaveURL(/\/admin(?:\?|$)/);
  await expect(page.locator("main")).toBeVisible();
  expect((await demoApi(page, "/admin/users/1", "PATCH", { can_access_ceph_admin: true })).status).toBe(200);
  await page.reload();
  await expect(page.locator("main")).toBeVisible();
  expect((await demoApi(page, "/admin/users/1")).data.can_access_ceph_admin).toBe(true);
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
