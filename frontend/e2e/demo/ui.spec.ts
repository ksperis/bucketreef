import { test, expect } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { demoApi as api, openDemo as open } from "./helpers";

test("Bucket Compare is disabled globally in the demo", async ({ page }) => {
  await open(page, "/manager?demoPersona=manager");
  await expect(page.getByLabel("Demo profile", { exact: true })).toHaveValue("manager");
  await expect(page.getByRole("navigation", { name: "MANAGER navigation" })).toBeVisible();
  await expect(page.locator('a[href^="/manager/bucket-compare"]')).toHaveCount(0);

  await open(page, "/manager/bucket-compare?ctx=101");
  await expect(page.getByText("The Bucket Compare feature is disabled.", { exact: false })).toBeVisible();
  expect((await api(page, "/settings/general")).data.manager_feature_policies.bucket_compare).toBe("disabled");
  expect((await api(page, "/manager/buckets/compare?context_id=101", "POST", {})).status).toBe(403);
  expect((await api(page, "/manager/buckets/compare/action?context_id=101", "POST", {})).status).toBe(403);
  await open(page, "/ceph-admin/buckets?ep=11&demoPersona=ceph-admin");
  await page.getByLabel("Select all filtered buckets").check();
  await page.getByRole("button", { name: /Actions for \d+ selected buckets?/ }).click();
  await expect(page.getByRole("menuitem", { name: "Compare buckets…" })).toHaveCount(0);
  expect((await api(page, "/ceph-admin/endpoints/11/buckets/compare", "POST", {})).status).toBe(403);
});

test("profile settings align short controls and wrap a long workspace select", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await open(page, "/manager/profile");
  await page.getByRole("combobox", { name: "Language", exact: true }).selectOption("fr");
  await page.getByRole("button", { name: "Save preferences" }).click();
  await expect(page.getByRole("combobox", { name: "Langue", exact: true })).toBeEnabled();

  for (const width of [320, 390, 1280]) {
    await page.setViewportSize({ width, height: 844 });
    for (const title of ["Photo de profil", "Afficher les tags des sélecteurs", "Langue", "Thème", "Espace par défaut"]) {
      const heading = page.getByRole("heading", { name: title, exact: true });
      const geometry = await heading.evaluate(element => {
        const row = element.closest(".settings-item-compact")!;
        const control = row.querySelector("button, select, [role=switch]")!.getBoundingClientRect();
        const label = element.getBoundingClientRect();
        const bounds = row.getBoundingClientRect();
        return {
          beside: control.left >= label.right && control.top < label.bottom && control.bottom > label.top,
          fullLineBelow: control.top >= label.bottom && Math.abs(control.width - bounds.width) <= 1,
          endGap: Math.abs(bounds.right - control.right),
          width: control.width,
          height: control.height,
        };
      });
      const context = `${title} at ${width}px`;
      if (title === "Espace par défaut" && width === 320) {
        expect(geometry.fullLineBelow, context).toBe(true);
      } else if (title !== "Espace par défaut" || width === 1280) {
        expect(geometry.beside, context).toBe(true);
      } else {
        expect(geometry.beside || geometry.fullLineBelow, context).toBe(true);
      }
      expect(geometry.endGap, context).toBeLessThanOrEqual(1);
      if (width < 640) {
        expect(geometry.width, context).toBeGreaterThanOrEqual(44);
        expect(geometry.height, context).toBeGreaterThanOrEqual(44);
      }
    }
  }
});

test("Manager policy selectors stay compact and right-aligned on narrow screens", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error") errors.push(message.text());
  });
  await page.setViewportSize({ width: 320, height: 844 });
  await open(page, "/admin/manager-settings?demoPersona=admin");
  await expect(page.getByRole("radiogroup", { name: "RGW traffic and usage metrics" })).toBeVisible();
  const groups = page.locator(".settings-item-compact .settings-tristate-switch");
  expect(await groups.count()).toBeGreaterThan(1);

  for (const width of [320, 390, 768, 1280]) {
    await page.setViewportSize({ width, height: 844 });
    const geometries = await groups.evaluateAll(elements => elements.map(group => {
      const row = group.closest(".settings-item-compact")!;
      const action = group.closest(".settings-item-action")!;
      const label = row.firstElementChild!.getBoundingClientRect();
      const bounds = row.getBoundingClientRect();
      const control = group.getBoundingClientRect();
      return {
        name: group.getAttribute("aria-label"),
        grouped: action.querySelector(".settings-tristate-switch")!.parentElement!.children.length > 1,
        beside: control.left >= label.right - 1 && control.top < label.bottom && control.bottom > label.top,
        endGap: Math.abs(bounds.right - control.right),
        width: control.width,
        height: control.height,
        options: Array.from(group.querySelectorAll("button")).map(button => ({
          width: button.getBoundingClientRect().width,
          height: button.getBoundingClientRect().height,
          faceHeight: button.firstElementChild!.getBoundingClientRect().height,
        })),
      };
    }));
    for (const geometry of geometries) {
      const context = `${geometry.name} at ${width}px`;
      if (!geometry.grouped) expect(geometry.beside, context).toBe(true);
      expect(geometry.endGap, context).toBeLessThanOrEqual(1);
      expect(geometry.width, context).toBeLessThanOrEqual(width < 1024 ? 132 : 94);
      expect(geometry.height, context).toBeLessThanOrEqual(width < 1024 ? 44 : 34);
      for (const option of geometry.options) {
        expect(option.faceHeight, context).toBe(28);
        expect(option.width, context).toBeGreaterThanOrEqual(width < 1024 ? 44 : 28);
        expect(option.height, context).toBeGreaterThanOrEqual(width < 1024 ? 44 : 28);
      }
    }
  }
  expect(errors).toEqual([]);
});

test("Browser only opens in compact view and keeps manual changes on reload", async ({ page }) => {
  await open(page, "/manager?demoPersona=manager");
  await page.evaluate(() => localStorage.setItem("browser:root-ui-state:v3", JSON.stringify({ density: "comfortable" })));
  await page.getByLabel("Demo profile", { exact: true }).selectOption("browser-user");
  await expect(page.getByLabel("Demo profile", { exact: true })).toHaveValue("browser-user");
  const contextBar = page.getByRole("toolbar", { name: "Browser context bar" });
  await expect(contextBar).toHaveAttribute("data-density", "compact");
  await open(page, "/browser?ctx=conn-303&bucket=helios-documents");
  await expect(contextBar).toHaveAttribute("data-density", "compact");
  await contextBar.getByRole("button", { name: "More", exact: true }).click();
  await page.getByRole("menuitemradio", { name: "Comfortable", exact: true }).click();
  await expect(contextBar).toHaveAttribute("data-density", "comfortable");
  await page.reload();
  await expect(contextBar).toHaveAttribute("data-density", "comfortable");
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("Browser only uses configured CORS and direct local transfers", async ({ page }) => {
  await open(page, "/browser?demoPersona=browser-user&ctx=conn-303&bucket=helios-documents");
  await expect.poll(() => page.evaluate(() => window.__bucketreefDemo.responses)).toContainEqual({ path: "GET /browser/buckets/helios-documents/cors", status: 200 });
  const origin = new URL(page.url()).origin;
  expect((await api(page, `/browser/buckets/helios-documents/cors?context_id=conn-303&origin=${encodeURIComponent(origin)}`)).data).toMatchObject({ enabled: true });
  await expect(page.getByText("README.txt", { exact: true }).first()).toBeVisible();
  await expect(page.getByText("Direct download/upload is not allowed on this bucket.", { exact: true })).toHaveCount(0);
  await page.locator('input[type="file"]:not([webkitdirectory])').setInputFiles({
    name: "cors-demo.txt", mimeType: "text/plain", buffer: Buffer.from("Direct demo transfer"),
  });
  await expect(page.getByText("cors-demo.txt", { exact: true }).first()).toBeVisible();
  expect(await page.evaluate(() => window.__bucketreefDemo.requests)).toContain("PUT /browser/buckets/helios-documents/local-upload");
  const signed = await api(page, "/browser/buckets/helios-documents/presign?context_id=conn-303", "POST", { key: "cors-demo.txt", operation: "get_object" });
  expect(signed.status).toBe(200);
  expect(await page.evaluate(async url => (await fetch(url)).text(), signed.data.url)).toBe("Direct demo transfer");
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);

  // Recreate a saved v6 scenario with a custom CORS rule and an uploaded object.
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
        const bucket = envelope.state.buckets.find((item: { name: string }) => item.name === "helios-documents");
        bucket.config.cors = { rules: [{ AllowedOrigins: ["https://other.example"], AllowedMethods: ["GET"] }] };
        store.put({ ...envelope, demoDataVersion: 6 }, "state");
      };
      tx.oncomplete = () => { db.close(); resolve(); };
      tx.onabort = () => { db.close(); reject(tx.error); };
    };
  }));
  await page.reload();
  await expect(page.getByText("cors-demo.txt", { exact: true }).first()).toBeVisible();
  const migrated = await api(page, `/browser/buckets/helios-documents/cors?context_id=conn-303&origin=${encodeURIComponent(origin)}`);
  expect(migrated.data).toMatchObject({ enabled: true, rules: [
    { allowed_origins: ["https://other.example"] }, { allowed_origins: [origin] },
  ] });
});

test("files UI: folder, upload, preview, download and multiple deletion", async ({ page }) => {
  await open(page, "/manager/browser?bucket=helios-documents&ctx=101");
  await page.getByRole("button", { name: "New folder", exact: true }).click();
  await page.getByLabel("Folder name", { exact: true }).fill("ui-review");
  await page.getByRole("dialog", { name: "Create folder" }).getByRole("button", { name: "Create", exact: true }).click();
  await expect(page.getByText("ui-review", { exact: true }).first()).toBeVisible();
  await page.locator('input[type="file"]:not([webkitdirectory])').setInputFiles([
    { name: "ui-demo.txt", mimeType: "text/plain", buffer: Buffer.from("Preview and download from the static demo.") },
    { name: "ui-second.txt", mimeType: "text/plain", buffer: Buffer.from("A second local file.") },
  ]);
  await expect(page.getByText("ui-demo.txt", { exact: true }).first()).toBeVisible();
  await page.getByRole("button", { name: "More actions for ui-demo.txt", exact: true }).click();
  await page.getByRole("button", { name: "Preview", exact: true }).click();
  await expect(page.getByText("Preview and download from the static demo.", { exact: true })).toBeVisible();
  const downloadPromise = page.waitForEvent("download");
  await page.getByRole("complementary", { name: "ui-demo.txt" }).getByRole("button", { name: "Download", exact: true }).click();
  const download = await downloadPromise;
  expect(await readFile((await download.path())!, "utf8")).toBe("Preview and download from the static demo.");
  await page.getByRole("button", { name: "Close details", exact: true }).click();
  await page.getByRole("checkbox", { name: "Select ui-demo.txt", exact: true }).check();
  await page.getByRole("checkbox", { name: "Select ui-second.txt", exact: true }).check();
  await page.getByRole("button", { name: "Delete", exact: true }).first().click();
  await page.getByRole("dialog").getByRole("button", { name: /Delete/, exact: false }).click();
  await expect.poll(async () => (await api(page, "/browser/buckets/helios-documents/objects?context_id=101&query=ui-demo.txt")).data.objects.length).toBe(0);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

test("portal primary listing links keep button contrast in dark mode", async ({ page }) => {
  await open(page, "/portal/shares?demoPersona=project-manager");
  await page.getByRole("button", { name: "Switch to dark theme", exact: true }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);

  const requestMember = page.getByRole("button", { name: "Request member", exact: true });
  const openSpaces = page.getByRole("link", { name: "Open spaces", exact: true }).first();
  await expect(requestMember).toBeVisible();
  await expect(openSpaces).toBeVisible();

  const buttonColor = await requestMember.evaluate((element) => getComputedStyle(element).color);
  const linkColor = await openSpaces.evaluate((element) => getComputedStyle(element).color);
  expect(linkColor).toBe(buttonColor);
  expect(linkColor).toBe("rgb(255, 255, 255)");

  await openSpaces.hover();
  expect(await openSpaces.evaluate((element) => getComputedStyle(element).color)).toBe("rgb(255, 255, 255)");
});

test("sidebar labels keep neutral shell colors in both themes", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await open(page, "/admin");
  await expect(page.locator("html")).not.toHaveClass(/dark/);

  const navigation = page.getByRole("navigation", { name: "ADMIN navigation" });
  const activeLink = navigation.getByRole("link", { name: "Dashboard", exact: true });
  const inactiveLink = navigation.getByRole("link", { name: "UI Users", exact: true });
  const profileLink = page.getByRole("link", { name: "Profile", exact: true });

  const expectNeutralSidebarColors = async () => {
    const expectedColor = await page.locator(".shell-sidebar").first().evaluate(
      (element) => getComputedStyle(element).color,
    );
    for (const link of [activeLink, inactiveLink, profileLink]) {
      await expect(link).toHaveCSS("color", expectedColor);
    }
    await expect(activeLink.locator("span").first()).toHaveCSS("color", expectedColor);

    await inactiveLink.hover();
    await expect(inactiveLink).toHaveCSS("color", expectedColor);
  };

  await expectNeutralSidebarColors();
  await page.getByRole("button", { name: "Switch to dark theme", exact: true }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await expectNeutralSidebarColors();
});

test("demo coverage stays readable in both themes and viewport sizes", async ({ page }, info) => {
  await page.emulateMedia({ colorScheme: "light" });
  await open(page, "/manager");
  for (const theme of ["light", "dark"]) {
    if (theme === "dark") {
      await page.getByRole("button", { name: "Switch to dark theme", exact: true }).click();
      await expect(page.locator("html")).toHaveClass(/dark/);
    }
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 960 });
      await page.getByRole("button", { name: "Coverage & limits", exact: true }).click();
      const dialog = page.getByRole("dialog", { name: "Demo coverage" });
      await expect(dialog).toBeVisible();
      const contrast = await dialog.evaluate(element => {
        const luminance = (color: string) => {
          const channels = color.match(/[\d.]+/g)!.slice(0, 3).map(value => {
            const channel = Number(value) / 255;
            return channel <= 0.04045 ? channel / 12.92 : ((channel + 0.055) / 1.055) ** 2.4;
          });
          return channels[0] * 0.2126 + channels[1] * 0.7152 + channels[2] * 0.0722;
        };
        const background = getComputedStyle(element).backgroundColor;
        return [element, ...element.querySelectorAll("h2, p, th, td, button")].map(node => {
          const style = getComputedStyle(node);
          const foreground = luminance(style.color);
          const surface = luminance(node.matches("th, button") ? style.backgroundColor : background);
          return (Math.max(foreground, surface) + 0.05) / (Math.min(foreground, surface) + 0.05);
        });
      });
      expect(Math.min(...contrast)).toBeGreaterThanOrEqual(4.5);
      await expect(dialog.getByRole("cell", { name: "interactive", exact: true }).first()).toHaveCSS("white-space", "nowrap");
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
      await dialog.getByRole("button", { name: "Close coverage", exact: true }).press("Control+Home");
      await page.screenshot({ path: info.outputPath(`coverage-${theme}-${width}.png`), animations: "disabled" });
      await dialog.getByRole("button", { name: "Close coverage", exact: true }).press("Escape");
      await expect(dialog).toHaveCount(0);
    }
  }
});

test("workspaces UI: profiles, keyboard, mobile and both themes", async ({ page }, info) => {
  test.slow();
  const external: string[] = [];
  page.on("request", request => { const url = request.url(); if (url.startsWith("http") && (!url.startsWith("http://127.0.0.1:4187/") || new URL(url).pathname.startsWith("/api/"))) external.push(url); });
  await page.emulateMedia({ colorScheme: "light" });
  await open(page, "/");
  await expect(page).toHaveURL(/\/manager(?:\?|$)/);
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.getByRole("button", { name: "Coverage & limits", exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("dialog", { name: "Demo coverage" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Demo coverage" })).toHaveCount(0);
  await page.getByRole("button", { name: "Switch to dark theme", exact: true }).click();
  await expect(page.locator("html")).toHaveClass(/dark/);
  await page.screenshot({ path: info.outputPath("manager-desktop-dark.png"), fullPage: true, animations: "disabled" });
  await page.getByRole("button", { name: "Switch to light theme", exact: true }).click();
  await expect(page.locator("html")).not.toHaveClass(/dark/);
  for (const profile of ["admin", "ceph-admin", "member", "browser-user", "manager"]) {
    await page.getByLabel("Demo profile", { exact: true }).selectOption(profile);
    await expect(page.locator("main")).toBeVisible();
    await expect(page.getByLabel("Demo profile", { exact: true })).toHaveValue(profile);
  }
  await page.setViewportSize({ width: 390, height: 844 });
  for (const route of ["/manager", "/admin", "/portal", "/browser", "/ceph-admin"]) {
    await open(page, route);
    await expect(page.getByRole("navigation", { name: "Demo profiles" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBe(true);
    expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
  }
  await page.screenshot({ path: info.outputPath("ceph-mobile-light.png"), fullPage: true, animations: "disabled" });
  await page.getByLabel("Demo profile", { exact: true }).selectOption("member");
  await page.getByLabel("End user identity").selectOption("project-manager");
  await expect(page.getByLabel("End user identity")).toHaveValue("project-manager");
  await page.getByRole("navigation", { name: "Demo profiles" }).getByRole("link", { name: "Browser", exact: true }).click();
  await expect(page).toHaveURL(/\/browser/);
  await page.getByLabel("Demo profile", { exact: true }).selectOption("browser-user");
  await expect(page).toHaveURL(/\/browser/);
  await expect(page.getByLabel("Demo profile", { exact: true })).toHaveValue("browser-user");
  await expect(page.getByLabel("End user identity")).toHaveCount(0);
  await expect(page.getByRole("navigation", { name: "Demo profiles" }).getByRole("link", { name: "Portal", exact: true })).toHaveCount(0);
  await expect(page.getByText(/Helios S3 access/).first()).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("Demo profile", { exact: true })).toHaveValue("browser-user");
  await expect(page.getByLabel("End user identity")).toHaveCount(0);
  await expect(page.getByText(/Helios S3 access/).first()).toBeVisible();
  await page.setViewportSize({ width: 1440, height: 960 });
  await expect(page.getByLabel("Usage summary")).toBeVisible();
  await expect(page.getByText("Demo resource not found", { exact: true })).toHaveCount(0);

  const browserBuckets = await api(page, "/browser/buckets?context_id=conn-303");
  expect(browserBuckets.status).toBe(200);
  expect(browserBuckets.data.items.some((bucket: { name: string }) => bucket.name === "helios-documents")).toBe(true);
  const browserUsage = await api(page, "/browser/usage-summary?context_id=conn-303");
  expect(browserUsage.status).toBe(200);
  expect(browserUsage.data).toMatchObject({ available: true, label: "Helios Retail" });
  const browserObjects = await api(page, "/browser/buckets/helios-documents/objects?context_id=conn-303");
  expect(browserObjects.status).toBe(200);
  expect(browserObjects.data.objects.some((object: { key: string }) => object.key === "README.txt")).toBe(true);
  const presign = await api(page, "/browser/buckets/helios-documents/presign?context_id=conn-303", "POST", {
    operation: "put_object",
    key: "browser-persona-check.txt",
    content_type: "text/plain",
  });
  expect(presign.status).toBe(200);
  expect(new URL(presign.data.url).searchParams.get("context_id")).toBe("conn-303");
  expect(await page.evaluate(async (url) => (await fetch(url, { method: "PUT", body: "browser persona" })).status, presign.data.url)).toBe(204);
  const uploaded = await api(page, "/browser/buckets/helios-documents/objects?context_id=conn-303&query=browser-persona-check.txt");
  expect(uploaded.data.objects.map((object: { key: string }) => object.key)).toContain("browser-persona-check.txt");
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
  expect(external).toEqual([]);
});
