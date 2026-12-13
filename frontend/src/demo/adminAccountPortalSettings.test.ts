import { describe, expect, it } from "vitest";

import { currentUser, type DemoRequest } from "./http";
import { readModels } from "./readModels";
import { createSeed } from "./state";

function request(state: ReturnType<typeof createSeed>, path: string): DemoRequest {
  const url = new URL(`https://demo.test/api${path}`);
  return {
    state,
    url,
    path: url.pathname.slice(4),
    method: "GET",
    body: {},
    request: new Request(url),
    persona: "admin",
    user: currentUser(state, "admin"),
  };
}

describe("demo Admin account Portal settings", () => {
  it("returns feature states required by the shared project settings editor", async () => {
    const state = createSeed();
    const account = state.accounts[0];
    const response = readModels(request(state, `/admin/accounts/${account.id}/portal-settings`));

    expect(response?.status).toBe(200);
    const payload = await response!.json();

    expect(payload.feature_states).toMatchObject({
      cost_estimation_enabled: {
        enabled: false,
        source: "platform",
        blocked_reason: "activation_required",
      },
      allow_private_storage_space_create: {
        enabled: true,
        source: "platform",
        blocked_reason: null,
      },
      allow_portal_named_bucket_create: {
        enabled: true,
        source: "platform",
        blocked_reason: null,
      },
      allow_portal_user_access_key_create: {
        enabled: true,
        source: "platform",
        blocked_reason: null,
      },
      allow_portal_user_external_sharing: {
        enabled: false,
        source: "platform",
        blocked_reason: "activation_required",
      },
      server_access_logging_enabled: {
        enabled: true,
        source: "platform",
        blocked_reason: null,
      },
      storage_space_version_cleanup_enabled: {
        enabled: false,
        source: "platform",
        blocked_reason: "activation_required",
      },
    });
  });
});
