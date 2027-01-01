import { expect, test, type Page } from "@playwright/test";
import { openDemo } from "./helpers";

// Reads the computed color of every axis tick label, the effective opaque
// background behind it and the WCAG contrast ratio between the two, the way
// Chromium paints the shared charts.
function axisLabelContrasts(page: Page) {
  return page.evaluate(() => {
    function parseColor(value: string): { rgb: [number, number, number]; alpha: number } | null {
      const match = /rgba?\(([^)]+)\)/.exec(value);
      if (!match) return null;
      const parts = match[1].split(/[\s,/]+/).filter(Boolean).map(Number);
      if (parts.length < 3 || parts.some((part) => Number.isNaN(part))) return null;
      return { rgb: [parts[0], parts[1], parts[2]], alpha: parts.length > 3 ? parts[3] : 1 };
    }

    function luminance([red, green, blue]: [number, number, number]): number {
      const channel = (value: number) => {
        const normalized = value / 255;
        return normalized <= 0.04045 ? normalized / 12.92 : ((normalized + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue);
    }

    function effectiveBackground(node: Element): [number, number, number] | null {
      let current: Element | null = node;
      while (current) {
        const background = parseColor(getComputedStyle(current).backgroundColor);
        if (background && background.alpha >= 0.999) return background.rgb;
        current = current.parentElement;
      }
      return null;
    }

    const contrasts: number[] = [];
    for (const tick of document.querySelectorAll(".recharts-cartesian-axis-tick-value")) {
      const fill = parseColor(getComputedStyle(tick).fill);
      const background = effectiveBackground(tick);
      if (!fill || !background) continue;
      const foreground = luminance(fill.rgb);
      const backdrop = luminance(background);
      const [lighter, darker] = foreground >= backdrop ? [foreground, backdrop] : [backdrop, foreground];
      contrasts.push((lighter + 0.05) / (darker + 0.05));
    }
    return contrasts;
  });
}

async function ensureTheme(page: Page, theme: "light" | "dark") {
  const isDark = await page.evaluate(() => document.documentElement.classList.contains("dark"));
  if (isDark === (theme === "dark")) return;
  const toggleName = theme === "dark" ? "Switch to dark theme" : "Switch to light theme";
  await page.getByRole("button", { name: toggleName }).click();
  await expect.poll(() => page.evaluate(() => document.documentElement.classList.contains("dark"))).toBe(theme === "dark");
}

const chartRoutes = [
  "/manager/metrics",
  "/admin/endpoint-status/11",
] as const;

for (const route of chartRoutes) {
  test(`chart axis labels keep 4.5:1 contrast in light and dark themes on ${route}`, async ({ page }) => {
    await openDemo(page, route);

    // The Manager metrics page keeps its charts behind tabs; the Storage tab
    // only shows donuts without axes.
    const tabs = route === "/manager/metrics" ? ["Traffic", "Usage history"] : [null];
    for (const tab of tabs) {
      if (tab) await page.getByRole("tab", { name: tab }).click();
      await expect(page.locator(".recharts-cartesian-axis-tick-value").first()).toBeVisible();

      for (const theme of ["light", "dark"] as const) {
        await ensureTheme(page, theme);
        const contrasts = await axisLabelContrasts(page);
        expect(contrasts.length, `axis labels on ${route}${tab ? ` (${tab})` : ""} in ${theme}`).toBeGreaterThan(0);
        expect(
          Math.min(...contrasts),
          `worst axis label contrast on ${route}${tab ? ` (${tab})` : ""} in ${theme}`,
        ).toBeGreaterThanOrEqual(4.5);
      }
    }
  });
}

test("chart axis labels ignore a custom branding accent", async ({ page }) => {
  await openDemo(page, "/manager/metrics");
  await page.getByRole("tab", { name: "Traffic" }).click();
  await expect(page.locator(".recharts-cartesian-axis-tick-value").first()).toBeVisible();

  // Reproduce the runtime effect of a saved custom accent: applyBranding
  // rewrites the primary scale only, so the muted text tokens feeding the
  // axis labels must not move with it.
  await page.evaluate(() => {
    const root = document.documentElement;
    for (const mode of ["light", "dark"]) {
      for (const shade of [50, 100, 200, 300, 400, 500, 600, 700, 800, 900, 950]) {
        root.style.setProperty(`--ui-primary-${mode}-${shade}-rgb`, "217 70 239");
      }
    }
  });

  const contrasts = await axisLabelContrasts(page);
  expect(contrasts.length).toBeGreaterThan(0);
  expect(Math.min(...contrasts)).toBeGreaterThanOrEqual(4.5);
});