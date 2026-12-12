import { expect, type Page } from "@playwright/test";
export async function openDemo(page: Page, path: string) {
  await page.goto(path);
  await expect(page.locator("main")).toBeVisible();
}
export async function demoApi(page: Page, path: string, method = "GET", body?: unknown) {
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
    const text = await response.text();
    return { status: response.status, data: text ? JSON.parse(text) : null };
  }, { path, method, body });
}
