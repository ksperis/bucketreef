import type { S3Account } from "../../api/accounts";
import {
  adminAccountForm,
  adminAccountPayload,
  buildCreateAccountDraft,
  buildImportAccountDraft,
} from "./adminAccountForm";

function makeAccount(overrides: Partial<S3Account> = {}): S3Account {
  return {
    id: 1,
    name: "Account",
    description: null,
    tags: [],
    quota_max_size_bytes: null,
    quota_max_objects: null,
    max_buckets: null,
    max_users: null,
    max_roles: null,
    max_groups: null,
    rgw_account_id: "RGW001",
    rgw_tenant: "",
    email: null,
    used_bytes: null,
    used_objects: null,
    user_links: [],
    group_links: [],
    bucket_count: null,
    rgw_user_count: null,
    rgw_user_uids: null,
    rgw_topic_count: null,
    rgw_topics: null,
    storage_endpoint_id: 10,
    storage_endpoint_name: "Ceph",
    storage_endpoint_url: "https://rgw.example.test",
    storage_endpoint_is_default: true,
    storage_endpoint_capabilities: { admin: true },
    allow_bucket_quota_management: null,
    allow_access_key_metadata: null,
    allow_access_key_expiration: null,
    allow_activity_history: null,
    allow_rgw_usage_metrics: null,
    allow_cost_estimation: null,
    allow_bucket_usage_stats: null,
    allow_bucket_usage_stats_collection: null,
    allow_multisite_endpoint_switching: null,
    allow_manager_browser_data_access_for_all_admins: null,
    ...overrides,
  };
}

describe("adminAccountForm", () => {
  it("writes visible Browser grants and leaves hidden grants out of Manager edits", () => {
    const form = adminAccountForm(makeAccount({
      user_links: [{
        user_id: 7, user_full_name: null, user_email: "qa@example.test", user_avatar: null,
        manager_role: "account_administrator", portal_role: null,
        allow_manager_browser_data_access: false, browser_mode: "personal_iam",
      }],
      group_links: [{
        group_id: 11, group_name: "Browser group", group_description: null, group_avatar: null,
        manager_role: null, portal_role: null, allow_manager_browser_data_access: false,
        browser_mode: "portal",
      }],
    }));

    const visible = adminAccountPayload(form, form, false, false, true);
    expect(visible.user_links?.[0].browser_mode).toBe("personal_iam");
    expect(visible.group_links?.[0].browser_mode).toBe("portal");
    const hidden = adminAccountPayload(form, form, false, false, true, false);
    expect(JSON.parse(JSON.stringify(hidden.user_links))).toEqual([{
      user_id: 7, manager_role: "account_administrator", portal_role: null, allow_manager_browser_data_access: false,
    }]);
    expect(hidden.group_links).toEqual([]);
  });

  it("normalizes create and import drafts before unsaved-change comparisons", () => {
    const form = {
      name: "Account",
      storage_endpoint_id: "10",
      tags: [
        { label: " Team ", color_key: "sky" as const, scope: "standard" as const },
        { label: "env", color_key: "neutral" as const, scope: "standard" as const },
      ],
    };

    expect(buildCreateAccountDraft(form, "10")).toEqual({
      form: {
        name: "Account",
        storage_endpoint_id: "",
        tags: [
          { id: undefined, label: "env", color_key: "neutral", scope: "standard" },
          { id: undefined, label: "Team", color_key: "sky", scope: "standard" },
        ],
      },
    });
    expect(buildImportAccountDraft("account-a", "10", "10")).toEqual({
      importText: "account-a",
      importTenantEndpointId: "",
    });
  });

  it("projects RGW account limits and emits only changed writable limits", () => {
    const baseline = adminAccountForm(makeAccount({
      max_buckets: 10,
      max_users: 20,
      max_roles: 30,
      max_groups: 40,
    }));
    expect(baseline).toEqual(expect.objectContaining({
      max_buckets: "10",
      max_users: "20",
      max_roles: "30",
      max_groups: "40",
    }));

    const draft = { ...baseline, max_buckets: "12", max_roles: "" };
    expect(adminAccountPayload(draft, baseline, false, true, false)).toEqual(expect.objectContaining({
      max_buckets: 12,
      max_roles: null,
    }));
    expect(adminAccountPayload(draft, baseline, false, true, false)).not.toHaveProperty("max_users");
    expect(adminAccountPayload(draft, baseline, false, true, false)).not.toHaveProperty("max_groups");
    expect(adminAccountPayload(draft, baseline, false, false, false)).not.toHaveProperty("max_buckets");
  });

  it("projects and normalizes the local description in update payloads", () => {
    const baseline = adminAccountForm(makeAccount({ description: "Existing context" }));
    expect(baseline.description).toBe("Existing context");

    const changed = { ...baseline, description: "  Updated context  " };
    expect(adminAccountPayload(changed, baseline, false, false, false).description)
      .toBe("Updated context");

    const cleared = { ...baseline, description: "   " };
    expect(adminAccountPayload(cleared, baseline, false, false, false).description).toBeNull();
  });

  it("sends only changed quota dimensions and preserves explicit clears", () => {
    const baseline = adminAccountForm(makeAccount({
      quota_max_size_bytes: 1024 ** 3,
      quota_max_objects: 100,
    }));
    const storageChanged = { ...baseline, quota_max_size_value: "2" };
    expect(adminAccountPayload(storageChanged, baseline, true, false, false))
      .toEqual(expect.objectContaining({ quota_max_size_bytes: 2 * 1024 ** 3 }));
    expect(adminAccountPayload(storageChanged, baseline, true, false, false))
      .not.toHaveProperty("quota_max_objects");

    const objectsCleared = { ...baseline, quota_max_objects: "" };
    expect(adminAccountPayload(objectsCleared, baseline, true, false, false))
      .toEqual(expect.objectContaining({ quota_max_objects: null }));
    expect(adminAccountPayload(objectsCleared, baseline, true, false, false))
      .not.toHaveProperty("quota_max_size_bytes");
  });

});
