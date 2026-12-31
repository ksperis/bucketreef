/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 *
 * Single registry for the bucket listing filter surface shared by the Ceph
 * Admin and Storage Ops workbenches. Every metric dimension is declared once
 * with its API field and operators, whether it is a criterion evaluated
 * before pagination (bucket stats), the owner enrichment includes it needs,
 * the column it fills, its drawer control labels and its summary label.
 * Feature detail columns declare their capability gate and listing include
 * token once. The backend mirrors these contracts in
 * app/models/bucket_filter.py, app/models/bucket_filter_contract.py,
 * app/services/bucket_listing_shared.py and
 * app/services/bucket_listing_enrichment.py; backend parity tests police the
 * alignment.
 */
import type {
  BucketFeatureKey,
  BucketNumericFilterField,
} from "./bucketFilterContract";

/** Ordered feature catalog: state filters, columns, chips and labels. */
export const BUCKET_FEATURE_LABELS = {
  versioning: "Versioning",
  object_lock: "Object Lock",
  block_public_access: "Block public access",
  lifecycle_rules: "Lifecycle rules",
  static_website: "Static website",
  bucket_policy: "Bucket policy",
  cors: "CORS",
  access_logging: "Access logging",
  notifications: "Notifications",
  server_side_encryption: "Server-side encryption",
} as const satisfies Record<BucketFeatureKey, string>;

type BucketFeatureDetailColumnId =
  | "object_lock_mode"
  | "object_lock_retention_days"
  | "object_lock_retention_years"
  | "bpa_block_public_acls"
  | "bpa_ignore_public_acls"
  | "bpa_block_public_policy"
  | "bpa_restrict_public_buckets"
  | "cors_allowed_methods"
  | "cors_allowed_origins"
  | "logging_target_bucket"
  | "logging_target_prefix"
  | "website_index_document"
  | "website_error_document"
  | "website_redirect_host"
  | "website_routing_rule_count"
  | "policy_statement_count"
  | "policy_has_conditions"
  | "lifecycle_expiration_days"
  | "lifecycle_noncurrent_expiration_days"
  | "lifecycle_transition_days"
  | "lifecycle_abort_multipart_days"
  | "notification_topic_names"
  | "sse_algorithms"
  | "sse_kms_key_ids";

type BucketFeatureDetailColumn = {
  id: BucketFeatureDetailColumnId;
  label: string;
  feature: BucketFeatureKey;
  include: string;
};

/**
 * Columns whose details are loaded for the visible page only, through the
 * matching listing `include` token; `feature` gates them by capability.
 */
export const BUCKET_FEATURE_DETAIL_COLUMNS: readonly BucketFeatureDetailColumn[] = [
  { id: "object_lock_mode", label: "Object Lock mode", feature: "object_lock", include: "object_lock_mode" },
  { id: "object_lock_retention_days", label: "Object Lock retention days", feature: "object_lock", include: "object_lock_retention_days" },
  { id: "object_lock_retention_years", label: "Object Lock retention years", feature: "object_lock", include: "object_lock_retention_years" },
  { id: "bpa_block_public_acls", label: "BPA block public ACLs", feature: "block_public_access", include: "bpa_block_public_acls" },
  { id: "bpa_ignore_public_acls", label: "BPA ignore public ACLs", feature: "block_public_access", include: "bpa_ignore_public_acls" },
  { id: "bpa_block_public_policy", label: "BPA block public policy", feature: "block_public_access", include: "bpa_block_public_policy" },
  { id: "bpa_restrict_public_buckets", label: "BPA restrict public buckets", feature: "block_public_access", include: "bpa_restrict_public_buckets" },
  { id: "lifecycle_expiration_days", label: "Lifecycle expiration days", feature: "lifecycle_rules", include: "lifecycle_expiration_days" },
  { id: "lifecycle_noncurrent_expiration_days", label: "Lifecycle noncurrent expiration days", feature: "lifecycle_rules", include: "lifecycle_noncurrent_expiration_days" },
  { id: "lifecycle_transition_days", label: "Lifecycle transition days", feature: "lifecycle_rules", include: "lifecycle_transition_days" },
  { id: "lifecycle_abort_multipart_days", label: "Lifecycle abort multipart days", feature: "lifecycle_rules", include: "lifecycle_abort_multipart_days" },
  { id: "cors_allowed_methods", label: "CORS allowed methods", feature: "cors", include: "cors_allowed_methods" },
  { id: "cors_allowed_origins", label: "CORS allowed origins", feature: "cors", include: "cors_allowed_origins" },
  { id: "website_index_document", label: "Website index document", feature: "static_website", include: "website_index_document" },
  { id: "website_error_document", label: "Website error document", feature: "static_website", include: "website_error_document" },
  { id: "website_redirect_host", label: "Website redirect host", feature: "static_website", include: "website_redirect_host" },
  { id: "website_routing_rule_count", label: "Website routing rules", feature: "static_website", include: "website_routing_rule_count" },
  { id: "policy_statement_count", label: "Policy statements", feature: "bucket_policy", include: "policy_statement_count" },
  { id: "policy_has_conditions", label: "Policy has conditions", feature: "bucket_policy", include: "policy_has_conditions" },
  { id: "logging_target_bucket", label: "Logging target bucket", feature: "access_logging", include: "logging_target_bucket" },
  { id: "logging_target_prefix", label: "Logging target prefix", feature: "access_logging", include: "logging_target_prefix" },
  { id: "notification_topic_names", label: "Notification topic names", feature: "notifications", include: "notification_topic_names" },
  { id: "sse_algorithms", label: "SSE algorithms", feature: "server_side_encryption", include: "sse_algorithms" },
  { id: "sse_kms_key_ids", label: "SSE KMS key IDs", feature: "server_side_encryption", include: "sse_kms_key_ids" },
];

export type BucketMetricStateField =
  | "minUsedBytes"
  | "maxUsedBytes"
  | "minObjects"
  | "maxObjects"
  | "minQuotaBytes"
  | "maxQuotaBytes"
  | "minQuotaObjects"
  | "maxQuotaObjects"
  | "minQuotaUsageSizePercent"
  | "maxQuotaUsageSizePercent"
  | "minQuotaUsageObjectPercent"
  | "maxQuotaUsageObjectPercent"
  | "minOwnerUsedBytes"
  | "maxOwnerUsedBytes"
  | "minOwnerObjects"
  | "maxOwnerObjects"
  | "minOwnerQuotaBytes"
  | "maxOwnerQuotaBytes"
  | "minOwnerQuotaObjects"
  | "maxOwnerQuotaObjects"
  | "minOwnerQuotaUsageSizePercent"
  | "maxOwnerQuotaUsageSizePercent"
  | "minOwnerQuotaUsageObjectPercent"
  | "maxOwnerQuotaUsageObjectPercent";

type BucketMetricColumnId =
  | "used_bytes"
  | "object_count"
  | "quota_max_size_bytes"
  | "quota_max_objects"
  | "quota_usage_size_percent"
  | "quota_usage_object_percent"
  | "owner_used_bytes"
  | "owner_object_count"
  | "owner_quota_max_size_bytes"
  | "owner_quota_max_objects"
  | "owner_quota_usage_size_percent"
  | "owner_quota_usage_object_percent";

type BucketMetricScope = "bucket" | "owner_usage" | "owner_quota";

type BucketMetricOwnerInclude = "owner_quota" | "owner_quota_usage";

type BucketMetricFilterRow = {
  label: string;
  minField: BucketMetricStateField;
  maxField: BucketMetricStateField;
  apiField: BucketNumericFilterField;
  summaryLabel: string;
  percent: boolean;
  ownerIncludes: readonly BucketMetricOwnerInclude[];
  column: BucketMetricColumnId;
};

type BucketMetricFilterSection = {
  id: string;
  title: string;
  scope: BucketMetricScope;
  /** Criteria of this section are evaluated before pagination and need bucket stats. */
  requiresStats: boolean;
  rows: readonly BucketMetricFilterRow[];
};

/**
 * Canonical declaration order drives the serialized API rules and the active
 * filter summary order; the drawer renders `BUCKET_METRIC_CONTROL_ORDER`.
 */
export const BUCKET_METRIC_SECTIONS: readonly BucketMetricFilterSection[] = [
  {
    id: "usage",
    title: "Usage",
    scope: "bucket",
    requiresStats: true,
    rows: [
      { label: "Bytes", minField: "minUsedBytes", maxField: "maxUsedBytes", apiField: "used_bytes", summaryLabel: "Used bytes", percent: false, ownerIncludes: [], column: "used_bytes" },
      { label: "Objects", minField: "minObjects", maxField: "maxObjects", apiField: "object_count", summaryLabel: "Objects", percent: false, ownerIncludes: [], column: "object_count" },
    ],
  },
  {
    id: "quota",
    title: "Quota",
    scope: "bucket",
    requiresStats: true,
    rows: [
      { label: "Bytes", minField: "minQuotaBytes", maxField: "maxQuotaBytes", apiField: "quota_max_size_bytes", summaryLabel: "Quota bytes", percent: false, ownerIncludes: [], column: "quota_max_size_bytes" },
      { label: "Objects", minField: "minQuotaObjects", maxField: "maxQuotaObjects", apiField: "quota_max_objects", summaryLabel: "Quota objects", percent: false, ownerIncludes: [], column: "quota_max_objects" },
    ],
  },
  {
    id: "quota_usage",
    title: "Quota usage %",
    scope: "bucket",
    requiresStats: true,
    rows: [
      { label: "Size %", minField: "minQuotaUsageSizePercent", maxField: "maxQuotaUsageSizePercent", apiField: "quota_usage_size_percent", summaryLabel: "Quota usage size %", percent: true, ownerIncludes: [], column: "quota_usage_size_percent" },
      { label: "Objects %", minField: "minQuotaUsageObjectPercent", maxField: "maxQuotaUsageObjectPercent", apiField: "quota_usage_object_percent", summaryLabel: "Quota usage objects %", percent: true, ownerIncludes: [], column: "quota_usage_object_percent" },
    ],
  },
  {
    id: "owner_usage",
    title: "Owner usage",
    scope: "owner_usage",
    requiresStats: true,
    rows: [
      { label: "Bytes", minField: "minOwnerUsedBytes", maxField: "maxOwnerUsedBytes", apiField: "owner_used_bytes", summaryLabel: "Owner used bytes", percent: false, ownerIncludes: ["owner_quota_usage"], column: "owner_used_bytes" },
      { label: "Objects", minField: "minOwnerObjects", maxField: "maxOwnerObjects", apiField: "owner_object_count", summaryLabel: "Owner objects", percent: false, ownerIncludes: ["owner_quota_usage"], column: "owner_object_count" },
    ],
  },
  {
    id: "owner_usage_percent",
    title: "Owner usage %",
    scope: "owner_usage",
    requiresStats: true,
    rows: [
      { label: "Size %", minField: "minOwnerQuotaUsageSizePercent", maxField: "maxOwnerQuotaUsageSizePercent", apiField: "owner_quota_usage_size_percent", summaryLabel: "Owner quota usage size %", percent: true, ownerIncludes: ["owner_quota", "owner_quota_usage"], column: "owner_quota_usage_size_percent" },
      { label: "Objects %", minField: "minOwnerQuotaUsageObjectPercent", maxField: "maxOwnerQuotaUsageObjectPercent", apiField: "owner_quota_usage_object_percent", summaryLabel: "Owner quota usage objects %", percent: true, ownerIncludes: ["owner_quota", "owner_quota_usage"], column: "owner_quota_usage_object_percent" },
    ],
  },
  {
    id: "owner_quota",
    title: "Owner quota",
    scope: "owner_quota",
    requiresStats: false,
    rows: [
      { label: "Bytes", minField: "minOwnerQuotaBytes", maxField: "maxOwnerQuotaBytes", apiField: "owner_quota_max_size_bytes", summaryLabel: "Owner quota bytes", percent: false, ownerIncludes: ["owner_quota"], column: "owner_quota_max_size_bytes" },
      { label: "Objects", minField: "minOwnerQuotaObjects", maxField: "maxOwnerQuotaObjects", apiField: "owner_quota_max_objects", summaryLabel: "Owner quota objects", percent: false, ownerIncludes: ["owner_quota"], column: "owner_quota_max_objects" },
    ],
  },
];

/** Drawer display order; independent from the canonical rule order. */
const BUCKET_METRIC_CONTROL_ORDER: readonly string[] = [
  "usage",
  "quota",
  "quota_usage",
  "owner_quota",
  "owner_usage",
  "owner_usage_percent",
];

export const bucketMetricControlSections = (): readonly BucketMetricFilterSection[] =>
  BUCKET_METRIC_CONTROL_ORDER.map((id) => {
    const section = BUCKET_METRIC_SECTIONS.find((candidate) => candidate.id === id);
    if (!section) throw new Error(`Unknown bucket metric section '${id}'.`);
    return section;
  });

type BucketMetricNumericRule = {
  stateField: BucketMetricStateField;
  apiField: BucketNumericFilterField;
  op: "gte" | "lte";
  requiresStats: boolean;
};

/** API rules in canonical order: one `gte`/`lte` rule per bound. */
export const BUCKET_METRIC_NUMERIC_RULES: readonly BucketMetricNumericRule[] =
  BUCKET_METRIC_SECTIONS.flatMap((section) =>
    section.rows.flatMap((row) => [
      { stateField: row.minField, apiField: row.apiField, op: "gte" as const, requiresStats: section.requiresStats },
      { stateField: row.maxField, apiField: row.apiField, op: "lte" as const, requiresStats: section.requiresStats },
    ]),
  );

export const BUCKET_METRIC_STATE_FIELDS: readonly BucketMetricStateField[] =
  BUCKET_METRIC_SECTIONS.flatMap((section) =>
    section.rows.flatMap((row) => [row.minField, row.maxField]),
  );

export const bucketMetricStateFieldsForScope = (
  scope: BucketMetricScope,
): readonly BucketMetricStateField[] =>
  BUCKET_METRIC_SECTIONS.filter((section) => section.scope === scope).flatMap(
    (section) => section.rows.flatMap((row) => [row.minField, row.maxField]),
  );

type BucketMetricSummaryDefinition = {
  id: BucketMetricStateField;
  label: string;
  format?: "percent";
  requiresStats: boolean;
};

/** Active filter summary labels in canonical order. */
export const BUCKET_METRIC_SUMMARY_DEFINITIONS: readonly BucketMetricSummaryDefinition[] =
  BUCKET_METRIC_SECTIONS.flatMap((section) =>
    section.rows.flatMap((row) => [
      {
        id: row.minField,
        label: `${row.summaryLabel} >=`,
        ...(row.percent ? { format: "percent" as const } : {}),
        requiresStats: section.requiresStats,
      },
      {
        id: row.maxField,
        label: `${row.summaryLabel} <=`,
        ...(row.percent ? { format: "percent" as const } : {}),
        requiresStats: section.requiresStats,
      },
    ]),
  );

/** Columns filled by the dimensions served by one owner enrichment include. */
export const bucketMetricColumnsForOwnerInclude = (
  include: BucketMetricOwnerInclude,
): readonly BucketMetricColumnId[] =>
  BUCKET_METRIC_SECTIONS.flatMap((section) => section.rows)
    .filter((row) => row.ownerIncludes.includes(include))
    .map((row) => row.column);

/** Columns whose values come from bucket stats (criteria or display). */
export const bucketMetricStatsColumns = (): readonly BucketMetricColumnId[] =>
  BUCKET_METRIC_SECTIONS.filter((section) => section.requiresStats).flatMap(
    (section) => section.rows.map((row) => row.column),
  );