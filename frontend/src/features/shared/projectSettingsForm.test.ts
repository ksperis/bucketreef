import { describe, expect, it } from "vitest";
import {
  buildProjectSettingsUpdate,
  emptyForm,
  mergeProjectOverrides,
  ProjectSettingsConflict,
} from "./projectSettingsForm";

describe("project override merge", () => {
  it("preserves unrelated flags and defaults changed on the server", () => {
    const baseline = { ...emptyForm, versionHistoryRetentionDays: "90" };
    expect(
      mergeProjectOverrides(
        baseline,
        { ...baseline, costEstimation: "disabled" },
        {
          allow_portal_named_bucket_create: true,
          bucket_defaults: { versioning: true },
        },
      ),
    ).toEqual({
      cost_estimation_enabled: false,
      allow_portal_named_bucket_create: true,
      bucket_defaults: { versioning: true },
    });
  });
  it("treats null as inheritance and removes only overridden values edited in the draft", () => {
    const baseline = { ...emptyForm, costEstimation: "enabled" as const };
    expect(
      mergeProjectOverrides(baseline, emptyForm, {
        cost_estimation_enabled: true,
        allow_private_storage_space_create: null,
      }),
    ).toEqual({ allow_private_storage_space_create: null });
  });
  it("does not overwrite a numeric override changed by another administrator", () => {
    const baseline = {
      ...emptyForm,
      versionHistoryRetentionOverride: true,
      versionHistoryRetentionDays: "90",
    };
    expect(() =>
      mergeProjectOverrides(
        baseline,
        { ...baseline, versionHistoryRetentionDays: "30" },
        { bucket_defaults: { noncurrent_version_expiration_days: 60 } },
      ),
    ).toThrow(ProjectSettingsConflict);
  });

  it("merges the Portal-user external sharing override independently", () => {
    const baseline = { ...emptyForm, externalSharing: "inherit" as const };
    expect(
      mergeProjectOverrides(
        baseline,
        { ...baseline, externalSharing: "enabled" },
        { allow_portal_user_access_key_create: false },
      ),
    ).toEqual({
      allow_portal_user_access_key_create: false,
      allow_portal_user_external_sharing: true,
    });
  });
});

describe("project settings update payload", () => {
  const latest = {
    project_override: {
      allow_portal_named_bucket_create: true,
    },
    delegated_to_portal_managers: true,
    portal_collaborator_role_management_delegated: false,
    portal_collaborator_addition_delegated: true,
  } as Parameters<typeof buildProjectSettingsUpdate>[0]["latest"];

  it("keeps Portal saves limited to the canonical replacement override", () => {
    const draft = {
      ...emptyForm,
      costEstimation: "disabled" as const,
    };

    expect(
      buildProjectSettingsUpdate({
        baseline: emptyForm,
        draft,
        latest,
        admin: false,
      }),
    ).toEqual({
      override: {
        cost_estimation_enabled: false,
        allow_portal_named_bucket_create: true,
      },
    });
  });

  it("adds merged delegation controls for Admin saves", () => {
    const baseline = {
      ...emptyForm,
      delegatedToPortalManagers: true,
      collaboratorAdditionDelegated: true,
    };
    const draft = {
      ...baseline,
      collaboratorRoleManagementDelegated: true,
      collaboratorAdditionDelegated: false,
    };

    expect(
      buildProjectSettingsUpdate({
        baseline,
        draft,
        latest,
        admin: true,
      }),
    ).toEqual({
      override: {
        allow_portal_named_bucket_create: true,
      },
      delegated_to_portal_managers: true,
      portal_collaborator_role_management_delegated: true,
      portal_collaborator_addition_delegated: false,
    });
  });
});
