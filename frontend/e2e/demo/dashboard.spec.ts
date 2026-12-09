import { test, expect } from "@playwright/test";
import { openDemo } from "./helpers";

test("Manager dashboard refresh stays beside the heading on mobile", async ({ page }) => {
  await page.setViewportSize({ width: 411, height: 784 });
  await openDemo(page, "/manager?ctx=101&demoPersona=manager");
  const heading = page.getByRole("heading", { name: "Manager dashboard", exact: true });
  const header = page.getByTestId("manager-dashboard").locator("header").first();
  const refresh = header.getByRole("button", { name: "Refresh manager dashboard" });
  await expect(refresh).toBeEnabled();

  for (const width of [320, 411, 1440]) {
    await page.setViewportSize({ width, height: 900 });
    const bounds = (await header.boundingBox())!;
    const title = (await heading.boundingBox())!;
    const button = (await refresh.boundingBox())!;
    expect(Math.abs(bounds.x + bounds.width - button.x - button.width)).toBeLessThanOrEqual(1);
    expect(button.y).toBeLessThan(title.y + title.height);
    expect(button.y + button.height).toBeGreaterThan(title.y);
    if (width < 640) {
      expect(button.width).toBeGreaterThanOrEqual(44);
      expect(button.height).toBeGreaterThanOrEqual(44);
    }
  }
  await refresh.click();
  await expect(refresh).toBeEnabled();
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});
