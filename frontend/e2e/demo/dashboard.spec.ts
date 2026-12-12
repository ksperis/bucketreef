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
    await expect.poll(() => header.evaluate((element) => {
      const title = element.querySelector("h1");
      const button = element.querySelector("button");
      if (!(title instanceof HTMLElement) || !(button instanceof HTMLElement)) return null;
      const bounds = element.getBoundingClientRect();
      const titleBounds = title.getBoundingClientRect();
      const buttonBounds = button.getBoundingClientRect();
      return {
        rightAligned: Math.abs(bounds.right - buttonBounds.right) <= 1,
        overlapsTitle: buttonBounds.top < titleBounds.bottom && buttonBounds.bottom > titleBounds.top,
        mobileTouchTarget: window.innerWidth >= 640 || (buttonBounds.width >= 44 && buttonBounds.height >= 44),
      };
    }), { message: `Manager dashboard header geometry at ${width}px` }).toEqual({
      rightAligned: true,
      overlapsTitle: true,
      mobileTouchTarget: true,
    });
  }
  await refresh.click();
  await expect(refresh).toBeEnabled();
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});
