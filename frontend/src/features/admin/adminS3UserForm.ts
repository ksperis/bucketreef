/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type {
  S3User,
  S3UserGroupLinkInput,
  S3UserUserLinkInput,
  UpdateS3UserPayload,
} from "../../api/s3Users";
import type { QuotaSizeUnit } from "../../utils/quotaUnits";
import { canonicalizeUiTags, normalizeUiTags, type UiTagDefinition } from "../../utils/uiTags";
import { buildAdminQuotaSizeEditorValue } from "./adminQuotaForm";
import { editableRgwUserLinks } from "./adminRgwUserAccessAssociationModel";

export function emptyAdminS3UserForm() {
  return {
    name: "",
    description: "",
    email: "",
    tags: [] as UiTagDefinition[],
    user_links: [] as S3UserUserLinkInput[],
    group_links: [] as S3UserGroupLinkInput[],
    quota_max_size_gb: "",
    quota_max_size_unit: "GiB" as QuotaSizeUnit,
    quota_max_objects: "",
    max_buckets: "",
    allow_bucket_quota_management: null as boolean | null,
    allow_access_key_management: null as boolean | null,
    allow_access_key_metadata: null as boolean | null,
    allow_access_key_expiration: null as boolean | null,
    allow_activity_history: null as boolean | null,
    allow_rgw_usage_metrics: null as boolean | null,
    allow_cost_estimation: null as boolean | null,
    allow_bucket_usage_stats: null as boolean | null,
    allow_bucket_usage_stats_collection: null as boolean | null,
    allow_multisite_endpoint_switching: null as boolean | null,
    allow_manager_browser_data_access_for_all_admins: null as boolean | null,
    allow_managed_private_connection_provisioning: null as boolean | null,
  };
}

type AdminS3UserForm = ReturnType<typeof emptyAdminS3UserForm>;

function buildS3UserFormDraft<T extends { tags: UiTagDefinition[] }>(form: T) {
  return {
    ...form,
    tags: canonicalizeUiTags(form.tags),
  };
}

export function buildCreateS3UserDraft<
  T extends { tags: UiTagDefinition[]; storage_endpoint_id: string },
>(form: T, defaultEndpointId: string) {
  return {
    createForm: {
      ...buildS3UserFormDraft(form),
      storage_endpoint_id:
        form.storage_endpoint_id === defaultEndpointId ? "" : form.storage_endpoint_id,
    },
  };
}

export function buildImportS3UserDraft(
  importText: string,
  importEndpointId: string,
  defaultEndpointId: string,
) {
  return {
    importText,
    importEndpointId: importEndpointId === defaultEndpointId ? "" : importEndpointId,
  };
}

export function buildEditS3UserDraft<T extends { tags: UiTagDefinition[] }>(form: T) {
  return { editForm: buildS3UserFormDraft(form) };
}

export function adminS3UserForm(user: S3User): AdminS3UserForm {
  const quota = buildAdminQuotaSizeEditorValue(user.quota_max_size_gb);
  return {
    name: user.name,
    description: user.description ?? "",
    email: user.email ?? "",
    tags: normalizeUiTags(user.tags),
    user_links: user.user_links.map<S3UserUserLinkInput>((link) => ({
      user_id: link.user_id,
      allow_manager_browser_data_access: link.allow_manager_browser_data_access,
      manager_access: link.manager_access,
      browser_mode: link.browser_mode,
    })),
    group_links: user.group_links.map<S3UserGroupLinkInput>((link) => ({
      group_id: link.group_id,
      allow_manager_browser_data_access: link.allow_manager_browser_data_access,
      manager_access: link.manager_access,
      browser_mode: link.browser_mode,
    })),
    quota_max_size_gb: quota.value,
    quota_max_size_unit: quota.unit,
    quota_max_objects: user.quota_max_objects == null ? "" : String(user.quota_max_objects),
    max_buckets: user.max_buckets == null ? "" : String(user.max_buckets),
    allow_bucket_quota_management: user.allow_bucket_quota_management,
    allow_access_key_management: user.allow_access_key_management,
    allow_access_key_metadata: user.allow_access_key_metadata,
    allow_access_key_expiration: user.allow_access_key_expiration,
    allow_activity_history: user.allow_activity_history,
    allow_rgw_usage_metrics: user.allow_rgw_usage_metrics,
    allow_cost_estimation: user.allow_cost_estimation,
    allow_bucket_usage_stats: user.allow_bucket_usage_stats,
    allow_bucket_usage_stats_collection: user.allow_bucket_usage_stats_collection,
    allow_multisite_endpoint_switching: user.allow_multisite_endpoint_switching,
    allow_manager_browser_data_access_for_all_admins: user.allow_manager_browser_data_access_for_all_admins,
    allow_managed_private_connection_provisioning: user.allow_managed_private_connection_provisioning,
  };
}

export function adminS3UserPayload(
  form: AdminS3UserForm,
  baseline: AdminS3UserForm,
  allowQuotaUpdates: boolean,
  allowLimitUpdates: boolean,
  canManageManagerFeatures: boolean,
  browserVisible = true,
): UpdateS3UserPayload {
  return {
    name: form.name || undefined,
    description: form.description.trim() || null,
    email: form.email.trim() || null,
    tags: normalizeUiTags(form.tags),
    user_links: editableRgwUserLinks(form.user_links, browserVisible).map((link) => ({ ...link })),
    group_links: editableRgwUserLinks(form.group_links, browserVisible).map((link) => ({ ...link })),
    allow_bucket_usage_stats: form.allow_bucket_usage_stats,
    allow_bucket_usage_stats_collection: form.allow_bucket_usage_stats_collection,
    ...(canManageManagerFeatures ? {
      allow_bucket_quota_management: form.allow_bucket_quota_management,
      allow_access_key_management: form.allow_access_key_management,
      allow_access_key_metadata: form.allow_access_key_metadata,
      allow_access_key_expiration: form.allow_access_key_expiration,
      allow_activity_history: form.allow_activity_history,
      allow_rgw_usage_metrics: form.allow_rgw_usage_metrics,
      allow_cost_estimation: form.allow_cost_estimation,
      allow_multisite_endpoint_switching: form.allow_multisite_endpoint_switching,
      allow_manager_browser_data_access_for_all_admins: form.allow_manager_browser_data_access_for_all_admins,
      allow_managed_private_connection_provisioning: form.allow_managed_private_connection_provisioning,
    } : {}),
    ...(allowQuotaUpdates ? {
      quota_max_size_gb: form.quota_max_size_gb !== "" ? Number(form.quota_max_size_gb) : null,
      quota_max_size_unit: form.quota_max_size_gb !== "" ? form.quota_max_size_unit : null,
      quota_max_objects: form.quota_max_objects !== "" ? Number(form.quota_max_objects) : null,
    } : {}),
    ...(allowLimitUpdates && form.max_buckets !== baseline.max_buckets ? {
      max_buckets: form.max_buckets !== "" ? Number(form.max_buckets) : null,
    } : {}),
  };
}
