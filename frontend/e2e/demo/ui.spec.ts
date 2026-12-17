import { test, expect, type Locator } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { demoApi as api, openDemo as open } from "./helpers";

async function expectTouchTargets(controls: Locator) {
  const targets = await controls.evaluateAll(elements => elements.map(element => {
    const { width, height } = element.getBoundingClientRect();
    return { label: element.getAttribute("aria-label") || element.textContent?.trim(), width, height };
  }).filter(target => target.width > 0 && target.height > 0));
  expect(targets.length).toBeGreaterThan(0);
  for (const target of targets) {
    expect(target.width, `${target.label} width`).toBeGreaterThanOrEqual(44);
    expect(target.height, `${target.label} height`).toBeGreaterThanOrEqual(44);
  }
}

const compactInventoryRoutes = [
  { route: "/manager/buckets?ctx=103", action: "menu", header: true },
  { route: "/manager/users?ctx=103", action: "menu", header: true },
  { route: "/manager/groups?ctx=101", action: "menu" },
  { route: "/manager/roles?ctx=101", action: "menu" },
  { route: "/manager/iam/policies?ctx=101", action: "none" },
  { route: "/admin/users", action: "menu", header: true },
  { route: "/admin/groups", action: "menu" },
  { route: "/admin/s3-accounts", action: "menu" },
  { route: "/portal/storage-spaces", action: "link" },
  { route: "/portal/shares?demoPersona=project-manager", action: "menu" },
  { route: "/ceph-admin/accounts?ep=11", action: "menu" },
  { route: "/ceph-admin/users?ep=11", action: "menu" },
  { route: "/ceph-admin/buckets?ep=11", action: "menu" },
] as const;

for (const inventory of compactInventoryRoutes) {
  test(`compact mobile inventory: ${inventory.route}`, async ({ page }) => {
    await open(page, inventory.route);
    const table = page.locator("main table.compact-mobile-list").first();
    const row = table.locator("tbody tr:has(td[data-mobile-primary=true])").first();
    await expect(row).toBeVisible();
    const actionCell = row.locator("td[data-mobile-actions=true]");
    for (const width of [320, 390, 430, 768, 1440]) {
      await page.setViewportSize({ width, height: 900 });
      const context = `${inventory.route} at ${width}px`;
      if (width < 768) {
        await expect(table.locator("thead"), context).toBeHidden();
        const collapsedRows = await table.locator("tbody tr:has(td[data-mobile-primary=true])").evaluateAll(rows =>
          rows.map(row => Array.from(row.querySelectorAll("td[data-label]")).filter(cell => getComputedStyle(cell).display !== "none").length),
        );
        expect(Math.max(...collapsedRows), context).toBeLessThanOrEqual(2);
        if (inventory.action === "menu") {
          const trigger = actionCell.getByRole("button");
          await expect(trigger, context).toHaveCount(1);
          await expect(trigger, context).toHaveAttribute("aria-haspopup", "dialog");
          await trigger.click();
          const sheet = page.getByRole("dialog", { name: (await trigger.getAttribute("aria-label"))! });
          await expect(sheet, context).toHaveClass(/modal-dialog-bottom-sheet/);
          await expect(sheet, context).toBeVisible();
          await expectTouchTargets(sheet.getByRole("button"));
          const bounds = await sheet.boundingBox();
          expect(bounds, context).not.toBeNull();
          expect(bounds!.x, context).toBeGreaterThanOrEqual(0);
          expect(bounds!.x + bounds!.width, context).toBeLessThanOrEqual(width + 1);
          expect(bounds!.y + bounds!.height, context).toBeCloseTo(900, 0);
          await expect(sheet.getByRole("button", { name: "Close", exact: true })).toBeFocused();
          await page.keyboard.press("Escape");
          await expect(sheet, context).toBeHidden();
          await expect(trigger, context).toBeFocused();
        } else if (inventory.action === "link") {
          const actionLink = actionCell.getByRole("link");
          await expect(actionLink, context).toHaveCount(1);
          await expect(row.locator("td[data-label=Sharing]"), context).toBeVisible();
          await expect(row.locator("td[data-label=Size]"), context).toBeVisible();
          await expect.poll(
            () => actionLink.evaluate(element => element.getBoundingClientRect().height),
            { message: `${context} action touch target` },
          ).toBeGreaterThanOrEqual(44);
        }
        const geometry = await row.evaluate(element => {
          const bounds = element.getBoundingClientRect();
          const action = element.querySelector<HTMLElement>("td[data-mobile-actions=true] button, td[data-mobile-actions=true] a[href]");
          const control = action?.getBoundingClientRect();
          const primary = element.querySelector<HTMLElement>("td[data-mobile-primary=true]")!.getBoundingClientRect();
          const style = getComputedStyle(element);
          return {
            height: bounds.height,
            radius: style.borderRadius,
            action: control && { width: control.width, height: control.height, rightGap: bounds.right - control.right, primaryRight: primary.right, left: control.left },
            overflow: document.documentElement.scrollWidth - window.innerWidth,
          };
        });
        expect(geometry.height, context).toBeGreaterThanOrEqual(56);
        if (width >= 390 && width <= 430) {
          const heightLimits: Record<string, number> = {
            "/admin/groups": 100,
            "/admin/s3-accounts": 66,
            "/portal/storage-spaces": 92,
            "/portal/shares?demoPersona=project-manager": 110,
            "/ceph-admin/buckets?ep=11": 100,
          };
          const limit = heightLimits[inventory.route];
          if (limit) expect(geometry.height, context).toBeLessThanOrEqual(limit);
        }
        expect(geometry.radius, context).toBe("0px");
        expect(geometry.overflow, context).toBeLessThanOrEqual(1);
        const separators = await table.locator("tbody tr:has(td[data-mobile-primary=true])").evaluateAll(rows =>
          rows.map(row => getComputedStyle(row).borderBottomWidth),
        );
        expect(separators.every(width => width === "1px"), context).toBe(true);
        if (geometry.action) {
          expect(geometry.action.width, context).toBeGreaterThanOrEqual(44);
          expect(geometry.action.height, context).toBeGreaterThanOrEqual(44);
          expect(geometry.action.rightGap, context).toBeGreaterThanOrEqual(0);
          expect(geometry.action.rightGap, context).toBeLessThanOrEqual(12);
          expect(geometry.action.primaryRight, context).toBeLessThanOrEqual(geometry.action.left + 1);
        }
        if ("header" in inventory && inventory.header) {
          const headerAction = page.locator("main .ui-page-header-actions .ui-list-action-primary").first();
          await expect(headerAction).toBeVisible();
          expect(await headerAction.evaluate(element => element.getBoundingClientRect().height), context).toBe(36);
          const fields = await page.locator("main .ui-list-toolbar input:not([type=checkbox]):not([type=radio]), main .ui-list-toolbar select, main .ui-list-mobile-sort select").evaluateAll(elements => elements.filter(element => element.getBoundingClientRect().height > 0).map(element => ({
            height: element.getBoundingClientRect().height,
            touch: element.classList.contains("ui-list-search"),
          })));
          expect(fields.length, context).toBeGreaterThan(0);
          for (const field of fields) expect(field.height, context).toBe(44);
        }
      } else {
        await expect(table.locator("thead"), context).toBeVisible();
        const group = actionCell.locator(".ui-list-actions");
        if (await group.count()) {
          await expect(group, context).toHaveCSS("justify-content", "flex-end");
          if (inventory.action === "menu" && ["users", "groups", "roles", "buckets", "s3-accounts"].some(name => inventory.route.startsWith(`/manager/${name}`) || inventory.route === `/admin/${name}`)) {
            expect(await group.locator(".ui-list-action").count(), context).toBeGreaterThan(1);
          }
        }
        if ("header" in inventory && inventory.header) {
          const headerAction = page.locator("main .ui-page-header-actions .ui-list-action-primary").first();
          expect(await headerAction.evaluate(element => parseFloat(getComputedStyle(element).minHeight)), context).toBe(28);
        }
      }
    }
  });
}

test("mobile inventory options keep search and filters compact", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 900 });
  await open(page, "/portal/storage-spaces");
  const toolbar = page.locator("main .ui-list-toolbar[data-list-variant]").first();
  const search = toolbar.locator(".ui-list-toolbar-search");
  const trigger = toolbar.locator(".ui-list-options-trigger");
  const count = toolbar.locator(".ui-list-toolbar-count");
  const sheet = page.getByRole("dialog", { name: "Filters & sort" });
  for (const width of [320, 390, 430]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(trigger).toBeVisible();
    await expect(search).toBeVisible();
    await expect(toolbar.locator(".ui-list-toolbar-filters, .ui-list-mobile-sort")).toHaveCount(0);
    await expect(async () => {
      const [searchBox, buttonBox, countBox] = await Promise.all([search.boundingBox(), trigger.boundingBox(), count.boundingBox()]);
      expect(searchBox).not.toBeNull();
      expect(buttonBox).not.toBeNull();
      expect(countBox).not.toBeNull();
      expect(buttonBox!.width).toBe(44);
      expect(buttonBox!.height).toBeGreaterThanOrEqual(44);
      expect(Math.abs(searchBox!.y - buttonBox!.y)).toBeLessThanOrEqual(2);
      expect(searchBox!.x + searchBox!.width).toBeLessThanOrEqual(buttonBox!.x);
      expect(countBox!.y).toBeGreaterThanOrEqual(buttonBox!.y + buttonBox!.height);
      expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(1);
    }).toPass({ timeout: 5000 });
  }
  await trigger.click();
  await expect(sheet).toBeVisible();
  await expectTouchTargets(sheet.locator(".ui-list-action, .modal-close"));
  await expect(sheet.getByLabel("Status", { exact: true })).toHaveCount(1);
  await sheet.getByLabel("My role").selectOption("Manager");
  await expect(trigger.locator(".ui-list-options-badge")).toHaveText("1");
  await page.keyboard.press("Escape");
  await expect(sheet).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await trigger.click();
  await expect(sheet.getByLabel("My role")).toHaveValue("Manager");
  await sheet.getByRole("button", { name: "Reset filters" }).click();
  await expect(sheet.getByLabel("My role")).toHaveValue("all");
  await expect(trigger.locator(".ui-list-options-badge")).toHaveCount(0);
  for (const width of [768, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await expect(sheet).toHaveCount(0);
    await expect(trigger).toHaveCount(0);
    await expect(toolbar.getByLabel("Status", { exact: true })).toBeVisible();
    await expect(toolbar.getByLabel("My role")).toBeVisible();
  }
  expect(await page.evaluate(() => document.body.style.overflow)).not.toBe("hidden");
});

test("mobile inventory options preserve column preferences and advanced filter handoff", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await open(page, "/manager/buckets?ctx=103");
  const trigger = page.locator("main .ui-list-options-trigger").first();
  await trigger.click();
  const options = page.locator(".ui-list-mobile-options [role=dialog]");
  await expect(options).toBeVisible();
  await expect(options.getByText("Visible columns", { exact: true })).toBeVisible();
  await expectTouchTargets(options.locator(".ui-list-action, .modal-close"));
  const column = options.getByRole("checkbox").first();
  const initial = await column.isChecked();
  await column.setChecked(!initial);
  await page.keyboard.press("Escape");
  await expect(options).toHaveCount(0);
  await trigger.click();
  await expect(options.getByRole("checkbox").first()).toBeChecked({ checked: !initial });
  await options.getByRole("checkbox").first().setChecked(initial);
  await page.keyboard.press("Escape");
  await open(page, "/ceph-admin/accounts?ep=11");
  await page.locator("main .ui-list-options-trigger").first().click();
  await expectTouchTargets(options.locator(".ui-list-action, .modal-close"));
  await options.getByRole("button", { name: /Advanced filter/i }).click();
  await expect(options).toHaveCount(0);
  const drawer = page.getByRole("dialog", { name: "Advanced filter" });
  await expect(drawer).toBeVisible();
  await expectTouchTargets(drawer.locator(".ui-list-action"));
  await expectTouchTargets(drawer.locator(".ui-icon-button"));
  await expectTouchTargets(drawer.locator(".ui-segmented-control > button"));
  await page.keyboard.press("Escape");
  await expect(drawer).toHaveCount(0);
  expect(await page.evaluate(() => document.body.style.overflow)).not.toBe("hidden");
});

test("search-only mobile inventory has no options trigger", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 900 });
  await open(page, "/portal/shares?demoPersona=project-manager");
  const toolbar = page.locator("main .ui-list-toolbar[data-list-variant]").first();
  await expect(toolbar.locator(".ui-list-toolbar-search")).toBeVisible();
  await expect(toolbar.locator(".ui-list-options-trigger")).toHaveCount(0);
  await expect(toolbar.getByRole("searchbox")).toHaveCSS("min-height", "38px");
});

test("mobile inventory options keep sort fields labeled and on the same row", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await open(page, "/manager/users?ctx=103");
  await page.getByRole("button", { name: "Filters & sort", exact: true }).click();
  const options = page.getByRole("dialog", { name: "Filters & sort" });
  const field = options.getByRole("combobox", { name: "Sort by" });
  const direction = options.getByRole("combobox", { name: "Direction" });
  await expect(options.getByText("Direction", { exact: true })).toBeVisible();
  const [fieldBox, directionBox] = await Promise.all([field.boundingBox(), direction.boundingBox()]);
  expect(fieldBox!.y).toBeCloseTo(directionBox!.y);
  expect(fieldBox!.x + fieldBox!.width).toBeLessThan(directionBox!.x);
  await direction.selectOption("desc");
  await expect(page.locator("main table tbody tr").first()).toContainText("media-editor");
});

test("mobile storage space rows wrap the full description at 320px", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 844 });
  await open(page, "/portal/storage-spaces");
  const description = page.getByText("Shared working files and project deliverables.", { exact: true }).first();
  await expect(description).toBeVisible();
  await expect(description).toHaveCSS("white-space", "normal");
  expect(await description.evaluate(element => element.scrollWidth)).toBeLessThanOrEqual(
    await description.evaluate(element => element.clientWidth),
  );
});

test("mobile bucket details retain owner lookup, tag editing and desktop columns", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await open(page, "/ceph-admin/buckets?ep=11");
  const table = page.locator("main table.compact-mobile-list").first();
  const row = table.locator("tbody tr:has(td[data-mobile-primary=true])").first();
  const details = row.locator("td[data-mobile-detail=true]");
  const trigger = row.locator("td[data-mobile-actions=true] button");
  const selection = row.locator("td[data-mobile-select=true] label");
  const tagInput = row.getByRole("textbox", { name: /Add UI tags to/ });
  const owner = row.getByRole("button", { name: "Resolve owner name" });
  await expect(row.locator("td[data-label=Used]")).toBeVisible();
  await expect(row.locator("td[data-label=Objects]")).toBeVisible();
  expect(await row.locator("td[data-label]:visible").count()).toBe(2);
  await expect(details.first()).toBeHidden();
  expect(await selection.evaluate(element => element.getBoundingClientRect().width)).toBeGreaterThanOrEqual(44);
  await trigger.click();
  await page.getByRole("dialog").getByRole("button", { name: "Show details" }).click();
  expect(await row.locator("td[data-label]:visible").count()).toBeGreaterThan(2);
  await expect(tagInput).toBeVisible();
  await expect(tagInput).toHaveCSS("opacity", "1");
  expect(await tagInput.evaluate(element => element.getBoundingClientRect().height)).toBeGreaterThanOrEqual(44);
  await expect(owner).toBeVisible();
  await owner.focus();
  await expect(page.getByText(/^UID:/).first()).toBeVisible();
  await trigger.click();
  await page.getByRole("dialog").getByRole("button", { name: "Hide details" }).click();
  await expect(details.first()).toBeHidden();
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(tagInput).toBeVisible();
  await expect(owner).toBeVisible();
  await trigger.click();
  await expect(page.getByRole("menuitem", { name: "Show details" })).toHaveCount(0);
});

test("compact mobile inventory menu preserves actions, details and focus", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await open(page, "/admin/users");
  const row = page.locator("main table.compact-mobile-list tbody tr:has(td[data-mobile-primary=true])").first();
  const trigger = row.getByRole("button", { name: "More actions" });
  const details = row.locator("td[data-mobile-detail=true]");
  await expect(details.first()).toBeHidden();
  await trigger.click();
  const menu = page.getByRole("dialog", { name: "More actions" });
  await expect(menu).toHaveClass(/modal-dialog-bottom-sheet/);
  await expect(menu.getByRole("button", { name: "Edit", exact: true })).toBeVisible();
  await expect(menu.getByRole("button", { name: "Review access", exact: true })).toBeVisible();
  await expect(menu.getByRole("button", { name: /Delete/ })).toBeVisible();
  await expectTouchTargets(menu.getByRole("button"));
  await menu.getByRole("button", { name: "Show details" }).click();
  await expect(details.first()).toBeVisible();
  await expect(trigger).toBeFocused();
  await trigger.click();
  await menu.getByRole("button", { name: "Hide details" }).click();
  await expect(details.first()).toBeHidden();
  await trigger.click();
  await page.keyboard.press("Escape");
  await expect(menu).toBeHidden();
  await expect(trigger).toBeFocused();
  await trigger.click();
  await menu.getByRole("button", { name: "Review access" }).click();
  await expect(page).toHaveURL(/access-audit/);
});

test("mobile Ceph Admin More opens the configuration drawer and restores row focus", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  for (const route of ["/ceph-admin/accounts?ep=11", "/ceph-admin/users?ep=11"]) {
    await open(page, route);
    const trigger = page.locator("main table.compact-mobile-list td[data-mobile-actions=true] button").first();
    await trigger.click();
    const more = page.getByRole("dialog", { name: "More actions" });
    await more.getByRole("button", { name: "Configure", exact: true }).click();
    const close = page.getByRole("button", { name: "Close details" });
    await expect(close).toBeVisible();
    await expect(more).toBeHidden();
    await expect(trigger).toHaveAttribute("aria-current", "true");
    await close.click();
    await expect(close).toBeHidden();
    await expect(trigger).toBeFocused();
    await trigger.click();
    await more.getByRole("button", { name: "Owner buckets", exact: true }).click();
    await expect(page).toHaveURL(/\/ceph-admin\/buckets\?.*owner=/);
  }
});

test("mobile Manager More retains navigation and cancellable delete confirmation", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await open(page, "/manager/groups?ctx=101");
  const trigger = page.locator("main table.compact-mobile-list td[data-mobile-actions=true] button").first();
  const more = page.getByRole("dialog", { name: "More actions" });
  await trigger.click();
  await more.getByRole("button", { name: "Delete", exact: true }).click();
  const confirmation = page.getByRole("dialog", { name: "Delete IAM group?" });
  await expect(confirmation).toBeVisible();
  await expect(more).toBeHidden();
  await confirmation.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(confirmation).toBeHidden();
  await expect(trigger).toBeFocused();
  await trigger.click();
  await more.getByRole("button", { name: "Edit", exact: true }).click();
  await expect(page).toHaveURL(/\/manager\/groups\/[^/?]+/);
});

test("compact inventory row clicks open the same default workflow at mobile and desktop widths", async ({ page }) => {
  for (const width of [390, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    await open(page, "/manager/groups?ctx=101");
    const identity = page.locator("main table.compact-mobile-list td[data-mobile-primary]").first();
    await identity.click();
    await expect(page).toHaveURL(/\/manager\/groups\/[^/?]+/);

    await open(page, "/ceph-admin/accounts?ep=11");
    const account = page.locator("main table.compact-mobile-list td[data-mobile-primary]").first();
    const accountId = (await account.innerText()).trim();
    await account.click();
    const accountDrawer = page.getByRole(width === 390 ? "dialog" : "complementary").filter({
      has: page.getByRole("tab", { name: "Overview" }),
    });
    await expect(accountDrawer).toBeVisible();
    await expect(accountDrawer.getByText(accountId, { exact: true })).toBeVisible();
    await expect(accountDrawer.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
    await accountDrawer.getByRole("tab", { name: "Configuration" }).click();
    await expect(accountDrawer.getByRole("form", { name: "RGW account configuration" })).toBeVisible();

    await open(page, "/ceph-admin/buckets?ep=11");
    const bucket = page.locator("main table.compact-mobile-list tbody tr:has(td[data-mobile-primary=true])").first();
    const selection = bucket.locator("td[data-mobile-select=true] input");
    await selection.check();
    await expect(selection).toBeChecked();
    await expect(page.getByText("Bucket settings", { exact: true })).toBeHidden();
    await bucket.locator("td[data-label=Used]").click();
    await expect(page.getByText("Bucket settings", { exact: true })).toBeVisible();
  }
});

test("Ceph Admin account and user overviews show compact identity and scoped quota cards", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", message => {
    if (message.type() === "error") errors.push(message.text());
  });
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    for (const entity of ["accounts", "users"]) {
      await open(page, `/ceph-admin/${entity}?ep=11`);
      await page.locator("main table.compact-mobile-list td[data-mobile-primary]").first().click();
      const drawer = page.getByRole(width === 390 ? "dialog" : "complementary").filter({ has: page.getByRole("tab", { name: "Overview" }) });
      const panel = drawer.getByRole("tabpanel");
      const identity = drawer.getByRole("heading", { level: 2 });
      const buckets = panel.getByText("Buckets", { exact: true });
      const quota = panel.getByText("Storage quota", { exact: true });
      await expect(identity).toBeVisible();
      await expect(buckets).toBeVisible();
      await expect(quota).toBeVisible();
      const bounds = (await identity.boundingBox())!;
      expect(bounds.y + bounds.height).toBeLessThan((await buckets.boundingBox())!.y);
      expect(bounds.y + bounds.height).toBeLessThan((await quota.boundingBox())!.y);
      if (width === 390) {
        expect((await buckets.boundingBox())!.y).toBeLessThan((await quota.boundingBox())!.y);
      } else {
        expect((await buckets.boundingBox())!.y).toBe((await quota.boundingBox())!.y);
      }
      await expect(panel.getByText("Email", { exact: true })).toHaveCount(0);
      await expect(panel.getByText("Usage data unavailable", { exact: true })).toHaveCount(0);
      await expect(panel.getByRole("meter")).toHaveCount(2);
      await expect(panel.getByText("6 buckets", { exact: true })).toBeVisible();
      if (entity === "users") await expect(panel.getByText("Account usage", { exact: true })).toBeVisible();
    }
  }
  expect(errors).toEqual([]);
});

test("compact inventory row clicks respect unavailable default actions", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await open(page, "/admin/users?demoPersona=ceph-admin");
  const identity = page.locator("main table.compact-mobile-list td[data-mobile-primary]").filter({ hasText: "alex.martin@example.com" });
  await expect(page.getByRole("combobox", { name: "Demo profile" })).toHaveValue("ceph-admin");
  await expect(page).toHaveURL(/\/admin\/users$/);
  await expect(identity.locator("..")).not.toHaveAttribute("data-mobile-default-action", "true");
  await identity.click();
  await expect(page).toHaveURL(/\/admin\/users$/);
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await identity.locator("..").getByRole("button", { name: "More actions" }).click();
  await expect(page.getByRole("dialog", { name: "More actions" }).getByRole("button", { name: "Edit", exact: true })).toHaveAttribute("aria-disabled", "true");
});

test("mobile selection, form and drawer buttons retain compact touch targets", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 900 });
  await open(page, "/ceph-admin/buckets?ep=11");
  const selection = page.locator("main table.compact-mobile-list tbody tr:has(td[data-mobile-primary=true])").first().locator("td[data-mobile-select=true] input");
  await selection.check();
  const selectionBar = page.locator(".ui-list-selection-bar");
  await expect(selectionBar).toBeVisible();
  await expectTouchTargets(selectionBar.locator(".ui-list-action"));
  await page.locator("main .ui-list-options-trigger").first().click();
  await page.getByRole("button", { name: /Advanced filter/i }).click();
  const drawer = page.getByRole("dialog", { name: "Advanced filter" });
  await expect(drawer).toBeVisible();
  await expectTouchTargets(drawer.locator(".ui-button-base"));
  await expectTouchTargets(drawer.locator(".ui-icon-button"));
  await page.setViewportSize({ width: 1440, height: 900 });
  const action = drawer.getByRole("button", { name: "Apply filters", exact: true });
  await expect(action).toBeVisible();
  expect(await action.evaluate(element => element.getBoundingClientRect().height)).toBe(32);
  await page.keyboard.press("Escape");
  await page.setViewportSize({ width: 390, height: 900 });
  await open(page, "/manager/buckets?ctx=101");
  await page.getByRole("button", { name: "Create bucket", exact: true }).click();
  const form = page.getByRole("form", { name: "Create bucket" });
  await expect(form).toBeVisible();
  await expectTouchTargets(form.locator(".settings-button"));
  await expectTouchTargets(page.getByRole("button", { name: "Back to buckets" }));
});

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
  const bucketSelections = page.getByRole("checkbox", { name: /^Select bucket / });
  await bucketSelections.nth(0).check();
  await bucketSelections.nth(1).check();
  await page.getByRole("button", { name: "Actions for 2 selected buckets" }).click();
  await expect(page.getByRole("menuitem", { name: "Compare buckets…" })).toHaveCount(0);
  expect((await api(page, "/ceph-admin/endpoints/11/buckets/compare", "POST", {})).status).toBe(403);
});

test("profile inventory excludes native Browser access and retains owned private connections", async ({ page }) => {
  await open(page, "/admin?demoPersona=admin");
  expect((await api(page, "/admin/users/2", "PATCH", {
    can_create_manual_private_connections: false,
    account_links: [{
      account_id: 101, manager_role: "account_administrator", portal_role: null,
      allow_manager_browser_data_access: false, browser_mode: "personal_iam",
    }],
  })).status).toBe(200);
  expect((await api(page, "/admin/users/6", "PATCH", {
    can_create_manual_private_connections: false,
  })).status).toBe(200);

  await open(page, "/manager/profile?tab=connections&demoPersona=manager");
  const managed = await api(page, "/connections/managed-access");
  expect(managed.status).toBe(200);
  expect(managed.data).toEqual(expect.arrayContaining([
    expect.objectContaining({ resource_kind: "account", resource_id: 101, mode: "personal_iam" }),
  ]));
  await expect(page.getByRole("tab", { name: "Profile and preferences" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tab", { name: "Private S3 connections" })).toHaveCount(0);
  await expect(page.getByRole("tab", { name: "S3 access", exact: true })).toHaveCount(0);
  await expect(page).toHaveURL(/tab=profile/);

  await open(page, "/browser/profile?tab=connections&demoPersona=browser-user");
  await expect(page.getByRole("tab", { name: "Private S3 connections" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("Helios S3 access", { exact: true })).toBeVisible();
  await expect(page.getByRole("tab", { name: "S3 access", exact: true })).toHaveCount(0);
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
        const controlElement = row.querySelector("button, select, [role=switch]")!;
        const control = controlElement.getBoundingClientRect();
        const label = element.getBoundingClientRect();
        const bounds = row.getBoundingClientRect();
        return {
          beside: control.left >= label.right && control.top < label.bottom && control.bottom > label.top,
          fullLineBelow: control.top >= label.bottom && Math.abs(control.width - bounds.width) <= 1,
          endGap: Math.abs(bounds.right - control.right),
          width: control.width,
          height: control.height,
          select: controlElement.matches("select"),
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
        if (geometry.select) expect(geometry.height, context).toBe(38);
        else expect(geometry.height, context).toBeGreaterThanOrEqual(44);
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
  await open(page, "/browser?demoPersona=browser-user&ctx=conn-303&bucket=helios-documents");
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
  await expect.poll(async () => (await api(page, "/browser/buckets/helios-documents/objects?context_id=conn-303&query=ui-demo.txt")).data.objects.length).toBe(0);
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});

for (const theme of ["light", "dark"] as const) {
  test(`account access privilege colors in ${theme} mode`, async ({ page }, info) => {
    await page.emulateMedia({ colorScheme: "light" });
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, "/admin/s3-accounts");
    // Include a legacy root grant in the isolated demo, where shared identity is disabled.
    const account = await api(page, "/admin/accounts/101");
    expect(account.status).toBe(200);
    const links = account.data.user_links.map((link: { user_id: number; browser_mode: string | null }) =>
      link.user_id === 2 ? { ...link, browser_mode: "account_root" } : link,
    );
    expect((await api(page, "/admin/accounts/101", "PATCH", { user_links: links })).status).toBe(200);
    await page.reload();
    if (theme === "dark") {
      await page.getByRole("button", { name: "Switch to dark theme", exact: true }).click();
      await expect(page.locator("html")).toHaveClass(/dark/);
    } else {
      await expect(page.locator("html")).not.toHaveClass(/dark/);
    }
    await page.getByRole("row").filter({ hasText: "Helios Retail" }).getByRole("button", { name: "Edit", exact: true }).click();
    await page.getByRole("tab", { name: "User access" }).click();
    const panel = page.getByRole("tabpanel", { name: "User access" });

    const manager = panel.getByRole("combobox", { name: "Manager role for sam.martin@example.com", exact: true });
    const neutral = panel.getByRole("combobox", { name: "Portal role for sam.martin@example.com", exact: true });
    const root = panel.getByRole("combobox", { name: "Browser access · sam.martin@example.com", exact: true });
    const portalUser = panel.getByRole("combobox", { name: "Portal role for jordan.martin@example.com", exact: true });
    const portalManager = panel.getByRole("combobox", { name: "Portal role for morgan.martin@example.com", exact: true });
    const portalBrowser = panel.getByRole("combobox", { name: "Browser access · jordan.martin@example.com", exact: true });
    const noManager = panel.getByRole("combobox", { name: "Manager role for jordan.martin@example.com", exact: true });
    const colors = theme === "dark" ? {
      standard: ["rgb(224, 242, 254)", "rgba(8, 47, 73, 0.6)"],
      privileged: ["rgb(254, 243, 199)", "rgba(69, 26, 3, 0.6)"],
      root: ["rgb(254, 226, 226)", "rgba(69, 10, 10, 0.6)"],
    } : {
      standard: ["rgb(12, 74, 110)", "rgb(240, 249, 255)"],
      privileged: ["rgb(120, 53, 15)", "rgb(255, 251, 235)"],
      root: ["rgb(127, 29, 29)", "rgb(254, 242, 242)"],
    };
    const expectColors = async (control: Locator, [foreground, background]: string[]) => {
      await expect(control).toHaveCSS("color", foreground);
      await expect(control).toHaveCSS("background-color", background);
    };
    await expect(manager).toHaveValue("account_administrator");
    await expect(portalManager).toHaveValue("portal_manager");
    await expect(portalUser).toHaveValue("portal_user");
    await expect(portalBrowser).toHaveValue("portal");
    await expect(root).toHaveValue("account_root");
    await expectColors(manager, colors.privileged);
    await expectColors(portalManager, colors.privileged);
    await expectColors(portalUser, colors.standard);
    await expectColors(portalBrowser, colors.standard);
    await expectColors(root, colors.root);
    const neutralColors = await neutral.evaluate(element => {
      const style = getComputedStyle(element);
      return [style.color, style.backgroundColor];
    });
    await expectColors(noManager, neutralColors);
    await panel.screenshot({ path: info.outputPath(`account-access-${theme}.png`), animations: "disabled" });
    await root.selectOption("");
    await expectColors(root, neutralColors);
    await root.selectOption("personal_iam");
    await expectColors(root, colors.standard);
    await root.focus();
    await expect(root).toBeFocused();

    // Removing the final workspace grant must mark the whole association as invalid.
    await portalUser.selectOption("");
    await portalBrowser.selectOption("");
    const requiredMessage = panel.getByText("Choose at least one role for this association.");
    await expect(requiredMessage).toBeVisible();
    const dangerBorder = theme === "dark" ? "rgb(251, 113, 133)" : "rgb(225, 29, 72)";
    for (const control of [noManager, portalUser, portalBrowser]) {
      await expect(control).toHaveAttribute("aria-invalid", "true");
      await expect(control).toHaveCSS("border-top-color", dangerBorder);
    }
    await panel.screenshot({ path: info.outputPath(`account-access-invalid-${theme}.png`), animations: "disabled" });
    await portalBrowser.selectOption("personal_iam");
    await expect(requiredMessage).toHaveCount(0);
    for (const control of [noManager, portalUser, portalBrowser]) {
      await expect(control).not.toHaveAttribute("aria-invalid", "true");
      await expect(control).not.toHaveCSS("border-top-color", dangerBorder);
    }
  });
}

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
