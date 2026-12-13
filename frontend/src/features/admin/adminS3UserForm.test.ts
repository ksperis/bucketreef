import type { S3User } from "../../api/s3Users";
import {
  adminS3UserForm,
  adminS3UserPayload,
  buildCreateS3UserDraft,
  buildEditS3UserDraft,
  buildImportS3UserDraft,
  emptyAdminS3UserForm,
} from "./adminS3UserForm";

function makeUser(overrides: Partial<S3User> = {}): S3User {
  return {
    id: 1,
    name: "RGW User",
    description: null,
    rgw_user_uid: "rgw-user",
    rgw_tenant: "",
    tags: [],
    email: null,
    created_at: null,
    user_links: [],
    group_links: [],
    quota_max_size_bytes: null,
    quota_max_objects: null,
    max_buckets: null,
    storage_endpoint_id: 10,
    storage_endpoint_name: "Ceph",
    storage_endpoint_url: "https://rgw.example.test",
    bucket_count: 0,
    allow_bucket_quota_management: null,
    allow_access_key_management: null,
    allow_access_key_metadata: null,
    allow_access_key_expiration: null,
    allow_activity_history: null,
    allow_rgw_usage_metrics: null,
    allow_cost_estimation: null,
    allow_bucket_usage_stats: null,
    allow_bucket_usage_stats_collection: null,
    allow_multisite_endpoint_switching: null,
    allow_managed_private_connection_provisioning: null,
    allow_manager_browser_data_access_for_all_admins: null,
    ...overrides,
  };
}

describe("adminS3UserForm", () => {
  it("projects persisted user values into editable form state", () => {
    const form = adminS3UserForm(makeUser({
      email: "user@example.test",
      description: "Analytics ingest user",
      quota_max_size_bytes: 0.5 * 1024 ** 3,
      quota_max_objects: 42,
      allow_access_key_management: true,
      user_links: [{
        user_id: 7,
        user_email: "ui@example.test",
        user_full_name: "UI User",
        user_avatar: null,
        manager_access: true,
        allow_manager_browser_data_access: true,
      }],
    }));

    expect(form).toEqual(expect.objectContaining({
      email: "user@example.test",
      description: "Analytics ingest user",
      quota_max_size_value: "512",
      quota_max_size_unit: "MiB",
      quota_max_objects: "42",
      allow_access_key_management: true,
    }));
    expect(form.user_links).toEqual([
      { user_id: 7, manager_access: true, allow_manager_browser_data_access: true },
    ]);
  });

  it("builds a privilege-aware update payload from canonical association links", () => {
    const form: ReturnType<typeof emptyAdminS3UserForm> = {
      ...emptyAdminS3UserForm(),
      name: "Updated",
      quota_max_size_value: "2",
      quota_max_size_unit: "GiB",
      quota_max_objects: "100",
      allow_bucket_quota_management: true,
      allow_bucket_usage_stats: true,
      allow_bucket_usage_stats_collection: false,
      user_links: [{
        user_id: 7,
        manager_access: true,
        allow_manager_browser_data_access: true,
      }],
    };

    const baseline = emptyAdminS3UserForm();

    expect(adminS3UserPayload(form, baseline, true, true, false)).toEqual({
      name: "Updated",
      description: null,
      email: null,
      tags: [],
      user_links: [{ user_id: 7, manager_access: true, allow_manager_browser_data_access: true }],
      group_links: [],
      allow_bucket_usage_stats: true,
      allow_bucket_usage_stats_collection: false,
      quota_max_size_bytes: 2 * 1024 ** 3,
      quota_max_objects: 100,
    });

    expect(adminS3UserPayload(form, baseline, false, false, true)).toEqual(expect.objectContaining({
      allow_bucket_quota_management: true,
      allow_access_key_management: null,
    }));
    expect(adminS3UserPayload(form, baseline, false, false, true)).not.toHaveProperty("quota_max_size_bytes");
  });

  it("omits unchanged quota dimensions and emits only changed or explicitly cleared values", () => {
    const baseline = adminS3UserForm(makeUser({
      quota_max_size_bytes: 1024 ** 3,
      quota_max_objects: 100,
    }));

    expect(adminS3UserPayload(baseline, baseline, true, false, false))
      .not.toHaveProperty("quota_max_size_bytes");
    expect(adminS3UserPayload(baseline, baseline, true, false, false))
      .not.toHaveProperty("quota_max_objects");

    const storageChanged = { ...baseline, quota_max_size_value: "2" };
    expect(adminS3UserPayload(storageChanged, baseline, true, false, false))
      .toEqual(expect.objectContaining({ quota_max_size_bytes: 2 * 1024 ** 3 }));
    expect(adminS3UserPayload(storageChanged, baseline, true, false, false))
      .not.toHaveProperty("quota_max_objects");

    const objectsChanged = { ...baseline, quota_max_objects: "200" };
    expect(adminS3UserPayload(objectsChanged, baseline, true, false, false))
      .toEqual(expect.objectContaining({ quota_max_objects: 200 }));
    expect(adminS3UserPayload(objectsChanged, baseline, true, false, false))
      .not.toHaveProperty("quota_max_size_bytes");

    const storageCleared = { ...baseline, quota_max_size_value: "" };
    expect(adminS3UserPayload(storageCleared, baseline, true, false, false))
      .toEqual(expect.objectContaining({ quota_max_size_bytes: null }));
    expect(adminS3UserPayload(storageCleared, baseline, true, false, false))
      .not.toHaveProperty("quota_max_objects");

    const objectsCleared = { ...baseline, quota_max_objects: "" };
    expect(adminS3UserPayload(objectsCleared, baseline, true, false, false))
      .toEqual(expect.objectContaining({ quota_max_objects: null }));
    expect(adminS3UserPayload(objectsCleared, baseline, true, false, false))
      .not.toHaveProperty("quota_max_size_bytes");

    expect(adminS3UserPayload(storageChanged, baseline, false, false, false))
      .not.toHaveProperty("quota_max_size_bytes");
  });

  it("uses null to clear an existing email address", () => {
    const form = adminS3UserForm(makeUser({ email: "user@example.test" }));
    form.email = "   ";

    expect(adminS3UserPayload(form, adminS3UserForm(makeUser({ email: "user@example.test" })), false, false, false).email).toBeNull();
  });

  it("normalizes and clears the local description", () => {
    const baseline = adminS3UserForm(makeUser({ description: "Existing context" }));
    const form = { ...baseline, description: "  Updated context  " };

    expect(adminS3UserPayload(form, baseline, false, false, false).description)
      .toBe("Updated context");

    form.description = "   ";
    expect(adminS3UserPayload(form, baseline, false, false, false).description).toBeNull();
  });

  it("emits changed RGW max buckets and clears it with null", () => {
    const baseline = adminS3UserForm(makeUser({ max_buckets: 12 }));
    expect(adminS3UserPayload(baseline, baseline, false, true, false)).not.toHaveProperty("max_buckets");
    const form = { ...baseline, max_buckets: "24" };

    expect(adminS3UserPayload(form, baseline, false, true, false)).toEqual(expect.objectContaining({
      max_buckets: 24,
    }));

    form.max_buckets = "";
    expect(adminS3UserPayload(form, baseline, false, true, false)).toEqual(expect.objectContaining({
      max_buckets: null,
    }));
  });

  it("normalizes drafts before unsaved-change comparisons", () => {
    const form = {
      name: "RGW User",
      storage_endpoint_id: "10",
      tags: [
        { label: " Team ", color_key: "sky" as const, scope: "standard" as const },
        { label: "env", color_key: "neutral" as const, scope: "standard" as const },
      ],
    };

    expect(buildCreateS3UserDraft(form, "10")).toEqual({
      createForm: {
        name: "RGW User",
        storage_endpoint_id: "",
        tags: [
          { id: undefined, label: "env", color_key: "neutral", scope: "standard" },
          { id: undefined, label: "Team", color_key: "sky", scope: "standard" },
        ],
      },
    });
    expect(buildEditS3UserDraft(form).editForm.tags).toEqual([
      { id: undefined, label: "env", color_key: "neutral", scope: "standard" },
      { id: undefined, label: "Team", color_key: "sky", scope: "standard" },
    ]);
    expect(buildImportS3UserDraft("user-a", "10", "10")).toEqual({
      importText: "user-a",
      importEndpointId: "",
    });
  });

});
