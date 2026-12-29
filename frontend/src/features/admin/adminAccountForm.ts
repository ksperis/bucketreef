/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type {
  S3Account,
  AccountUserLink,
  AccountGroupLink,
  updateS3Account,
} from "../../api/accounts";
import { canonicalizeUiTags, normalizeUiTags, type UiTagDefinition } from "../../utils/uiTags";
import { accountFeatureDraft, nativeFeatureOverridePayload } from "../../api/featureOverrides";
import { adminQuotaChanges, buildAdminQuotaSizeEditorValue } from "./adminQuotaForm";
import { adminNumericLimitChanges } from "./adminLimitForm";
import { editableAccountLinks } from "./adminAccountAssociationModel";

export const ADMIN_ACCOUNT_LIMIT_FIELDS = [
  ["max_buckets", "Max buckets"],
  ["max_users", "Max users"],
  ["max_roles", "Max roles"],
  ["max_groups", "Max groups"],
] as const;

export function buildCreateAccountDraft<
  T extends { tags: UiTagDefinition[]; storage_endpoint_id: string },
>(form: T, defaultEndpointId: string) {
  return {
    form: {
      ...form,
      tags: canonicalizeUiTags(form.tags),
      storage_endpoint_id:
        form.storage_endpoint_id === defaultEndpointId ? "" : form.storage_endpoint_id,
    },
  };
}

export function buildImportAccountDraft(
  importText: string,
  importTenantEndpointId: string,
  defaultEndpointId: string,
) {
  return {
    importText,
    importTenantEndpointId:
      importTenantEndpointId === defaultEndpointId ? "" : importTenantEndpointId,
  };
}

export function adminAccountForm(account: S3Account) {
  const quota = buildAdminQuotaSizeEditorValue(account.quota_max_size_bytes);
  return {
    description: account.description ?? "",
    tags: normalizeUiTags(account.tags),
    quota_max_size_value: quota.value,
    quota_max_size_unit: quota.unit,
    quota_max_objects: account.quota_max_objects == null ? "" : String(account.quota_max_objects),
    max_buckets: account.max_buckets == null ? "" : String(account.max_buckets),
    max_users: account.max_users == null ? "" : String(account.max_users),
    max_roles: account.max_roles == null ? "" : String(account.max_roles),
    max_groups: account.max_groups == null ? "" : String(account.max_groups),
    feature_overrides: accountFeatureDraft(account.feature_overrides),
    user_links: account.user_links.map<AccountUserLink>(link => ({ ...link })),
    group_links: account.group_links.map<AccountGroupLink>(link => ({ ...link })),
  };
}

export type AdminAccountForm = ReturnType<typeof adminAccountForm>;

/** Quota fields are one RGW operation: omit unchanged quotas, retain explicit clears. */
export function adminAccountPayload(
  draft: AdminAccountForm,
  baseline: AdminAccountForm,
  allowQuotaUpdates: boolean,
  allowLimitUpdates: boolean,
  canManageManagerFeatures: boolean,
  browserVisible = true,
): Parameters<typeof updateS3Account>[1] {
  return {
    description: draft.description.trim() || null,
    tags: normalizeUiTags(draft.tags),
    user_links: editableAccountLinks(draft.user_links, browserVisible).map(({
      user_id,
      manager_role,
      portal_role,
      allow_manager_browser_data_access,
      browser_mode,
    }) => ({
      user_id,
      manager_role,
      portal_role,
      allow_manager_browser_data_access,
      browser_mode,
    })),
    group_links: editableAccountLinks(draft.group_links, browserVisible).map(({
      group_id,
      manager_role,
      portal_role,
      allow_manager_browser_data_access,
      browser_mode,
    }) => ({
      group_id,
      manager_role,
      portal_role,
      allow_manager_browser_data_access,
      browser_mode,
    })),
    feature_overrides: nativeFeatureOverridePayload(draft.feature_overrides, canManageManagerFeatures),
    ...(allowQuotaUpdates ? adminQuotaChanges(draft, baseline) : {}),
    ...(allowLimitUpdates ? adminNumericLimitChanges(
      draft,
      baseline,
      ADMIN_ACCOUNT_LIMIT_FIELDS.map(([field]) => field),
    ) : {}),
  };
}
