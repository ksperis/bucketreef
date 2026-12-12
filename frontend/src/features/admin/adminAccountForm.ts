/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { quotaSizeBytes } from "../../utils/quotaUnits";
import type {
  S3Account,
  AccountUserLink,
  AccountGroupLink,
  updateS3Account,
} from "../../api/accounts";
import { canonicalizeUiTags, normalizeUiTags, type UiTagDefinition } from "../../utils/uiTags";
import { buildAdminQuotaSizeEditorValue } from "./adminQuotaForm";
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
    allow_bucket_quota_management: account.allow_bucket_quota_management,
    allow_access_key_metadata: account.allow_access_key_metadata,
    allow_access_key_expiration: account.allow_access_key_expiration,
    allow_activity_history: account.allow_activity_history,
    allow_rgw_usage_metrics: account.allow_rgw_usage_metrics,
    allow_cost_estimation: account.allow_cost_estimation,
    allow_bucket_usage_stats: account.allow_bucket_usage_stats,
    allow_bucket_usage_stats_collection: account.allow_bucket_usage_stats_collection,
    allow_multisite_endpoint_switching: account.allow_multisite_endpoint_switching,
    allow_manager_browser_data_access_for_all_admins: account.allow_manager_browser_data_access_for_all_admins,
    user_links: account.user_links.map<AccountUserLink>(link => ({ ...link })),
    group_links: account.group_links.map<AccountGroupLink>(link => ({ ...link })),
  };
}

export type AdminAccountForm = ReturnType<typeof adminAccountForm>;

export function accountQuotaChanged(draft: AdminAccountForm, baseline: AdminAccountForm) {
  return draft.quota_max_size_value !== baseline.quota_max_size_value
    || draft.quota_max_size_unit !== baseline.quota_max_size_unit
    || draft.quota_max_objects !== baseline.quota_max_objects;
}

function accountLimitsChanged(draft: AdminAccountForm, baseline: AdminAccountForm) {
  return ADMIN_ACCOUNT_LIMIT_FIELDS.some(([field]) => draft[field] !== baseline[field]);
}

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
    allow_bucket_usage_stats: draft.allow_bucket_usage_stats,
    allow_bucket_usage_stats_collection: draft.allow_bucket_usage_stats_collection,
    ...(canManageManagerFeatures ? {
      allow_bucket_quota_management: draft.allow_bucket_quota_management,
      allow_access_key_metadata: draft.allow_access_key_metadata,
      allow_access_key_expiration: draft.allow_access_key_expiration,
      allow_activity_history: draft.allow_activity_history,
      allow_rgw_usage_metrics: draft.allow_rgw_usage_metrics,
      allow_cost_estimation: draft.allow_cost_estimation,
      allow_multisite_endpoint_switching: draft.allow_multisite_endpoint_switching,
      allow_manager_browser_data_access_for_all_admins: draft.allow_manager_browser_data_access_for_all_admins,
    } : {}),
    ...(allowQuotaUpdates && accountQuotaChanged(draft, baseline) ? {
      quota_max_size_bytes: draft.quota_max_size_value !== "" ? quotaSizeBytes(draft.quota_max_size_value, draft.quota_max_size_unit) : null,
      quota_max_objects: draft.quota_max_objects !== "" ? Number(draft.quota_max_objects) : null,
    } : {}),
    ...(allowLimitUpdates && accountLimitsChanged(draft, baseline) ? Object.fromEntries(
      ADMIN_ACCOUNT_LIMIT_FIELDS
        .filter(([field]) => draft[field] !== baseline[field])
        .map(([field]) => [field, draft[field] !== "" ? Number(draft[field]) : null]),
    ) : {}),
  };
}
