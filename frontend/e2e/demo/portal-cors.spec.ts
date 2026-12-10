import { expect, test } from "@playwright/test";
import { demoApi as api, openDemo as open } from "./helpers";

test("Portal storage spaces keep direct local transfers with missing bucket CORS rules", async ({ page }) => {
  const route = "/portal/storage-spaces/space-4?project=101&bucket=helios-backups&demoPersona=member";
  const corsPath = "/browser/buckets/helios-backups/cors";
  const warning = page.getByText("Direct download/upload is not allowed on this bucket.", { exact: true });

  await open(page, route);
  await expect(page.getByText("README.txt", { exact: true }).first()).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.__bucketreefDemo.responses)).toContainEqual({ path: `GET ${corsPath}`, status: 200 });
  await expect(warning).toHaveCount(0);

  // Persist an empty CORS configuration through the Manager before returning to Portal.
  await open(page, "/manager/buckets?ctx=101&demoPersona=manager");
  expect((await api(page, "/manager/buckets/helios-backups/cors?context_id=101", "DELETE")).status).toBe(204);
  await open(page, route);
  await expect(page.getByText("README.txt", { exact: true }).first()).toBeVisible();
  await expect.poll(() => page.evaluate(() => window.__bucketreefDemo.responses)).toContainEqual({ path: `GET ${corsPath}`, status: 200 });
  const origin = new URL(page.url()).origin;
  expect((await api(page, `${corsPath}?context_id=101&origin=${encodeURIComponent(origin)}`)).data).toEqual({ enabled: true, rules: [] });
  await expect(warning).toHaveCount(0);

  await page.locator('input[type="file"]:not([webkitdirectory])').setInputFiles({
    name: "portal-cors.txt", mimeType: "text/plain", buffer: Buffer.from("Direct Portal demo transfer"),
  });
  await expect(page.getByText("portal-cors.txt", { exact: true }).first()).toBeVisible();
  expect(await page.evaluate(() => window.__bucketreefDemo.requests)).toContain("PUT /browser/buckets/helios-backups/local-upload");
  const signed = await api(page, "/browser/buckets/helios-backups/presign?context_id=101", "POST", { key: "portal-cors.txt", operation: "get_object" });
  expect(signed.status).toBe(200);
  expect(await page.evaluate(async url => (await fetch(url)).text(), signed.data.url)).toBe("Direct Portal demo transfer");
  expect(await page.evaluate(() => window.__bucketreefDemo.failures)).toEqual([]);
});
