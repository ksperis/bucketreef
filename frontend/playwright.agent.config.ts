import { defineConfig } from "@playwright/test";
import { resolve } from "node:path";

import {
  E2E_ADMIN_STORAGE_STATE_PATH,
  E2E_FRONTEND_BASE_URL,
  E2E_STORAGE_STATE_PATH,
} from "./e2e/helpers/config";

const invitationLab = Boolean(process.env.E2E_MAILPIT_HTTP_ORIGIN);
const privateArtifacts = { trace: "off", screenshot: "off", video: "off" } as const;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 120_000,
  retries: 0,
  reporter: [["list"]],
  ...(process.env.E2E_RUNTIME_DIR ? { outputDir: resolve(process.env.E2E_RUNTIME_DIR, "playwright-results") } : {}),
  use: {
    baseURL: E2E_FRONTEND_BASE_URL,
    viewport: { width: 1728, height: 972 },
    locale: "en-US",
    timezoneId: "UTC",
    colorScheme: "dark",
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
  },
  projects: invitationLab ? [
    { name: "setup", testMatch: "setup/**/*.setup.ts", use: privateArtifacts },
    {
      name: "agent-invitations",
      dependencies: ["setup"],
      testMatch: "agent-ui/invitations.spec.ts",
      use: { browserName: "chromium", storageState: E2E_ADMIN_STORAGE_STATE_PATH, ...privateArtifacts },
    },
  ] : [
    {
      name: "agent-openstack",
      dependencies: ["setup"],
      testMatch: "agent-ui/openstack.spec.ts",
      use: { browserName: "chromium", storageState: E2E_ADMIN_STORAGE_STATE_PATH, video: "off" },
    },
    {
      name: "setup",
      testMatch: "setup/**/*.setup.ts",
    },
    {
      name: "agent-admin",
      dependencies: ["setup"],
      testMatch: "agent-ui/admin.spec.ts",
      use: {
        browserName: "chromium",
        storageState: E2E_ADMIN_STORAGE_STATE_PATH,
      },
    },
    {
      name: "agent-browser",
      dependencies: ["setup"],
      testMatch: "agent-ui/browser.spec.ts",
      use: {
        browserName: "chromium",
        storageState: E2E_STORAGE_STATE_PATH,
      },
    },
  ],
});
