/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { describe, expect, it } from "vitest";

import {
  BUCKET_FEATURE_DETAIL_COLUMNS,
  BUCKET_FEATURE_LABELS,
  BUCKET_METRIC_NUMERIC_RULES,
  BUCKET_METRIC_SECTIONS,
  BUCKET_METRIC_STATE_FIELDS,
  BUCKET_METRIC_SUMMARY_DEFINITIONS,
  bucketMetricColumnsForOwnerInclude,
  bucketMetricControlSections,
  bucketMetricStateFieldsForScope,
  bucketMetricStatsColumns,
} from "./bucketOpsFilterRegistry";

describe("bucketOpsFilterRegistry", () => {
  it("declares every feature once in display order", () => {
    expect(Object.keys(BUCKET_FEATURE_LABELS)).toEqual([
      "versioning",
      "object_lock",
      "block_public_access",
      "lifecycle_rules",
      "static_website",
      "bucket_policy",
      "cors",
      "access_logging",
      "notifications",
      "server_side_encryption",
    ]);
  });

  it("declares each metric state field exactly once", () => {
    expect(new Set(BUCKET_METRIC_STATE_FIELDS).size).toBe(BUCKET_METRIC_STATE_FIELDS.length);
    expect(BUCKET_METRIC_STATE_FIELDS).toHaveLength(24);
  });

  it("emits one gte/lte API rule pair per dimension in canonical order", () => {
    expect(BUCKET_METRIC_NUMERIC_RULES).toHaveLength(24);
    expect(BUCKET_METRIC_NUMERIC_RULES[0]).toEqual({
      stateField: "minUsedBytes",
      apiField: "used_bytes",
      op: "gte",
      requiresStats: true,
    });
    expect(BUCKET_METRIC_NUMERIC_RULES[1]).toEqual({
      stateField: "maxUsedBytes",
      apiField: "used_bytes",
      op: "lte",
      requiresStats: true,
    });
    const ownerQuotaRules = BUCKET_METRIC_NUMERIC_RULES.filter(
      (rule) => rule.apiField.startsWith("owner_quota_max"),
    );
    expect(ownerQuotaRules.every((rule) => rule.requiresStats === false)).toBe(true);
  });

  it("keeps the scope groupings used by stats and owner-metadata projections", () => {
    expect(bucketMetricStateFieldsForScope("bucket")).toEqual([
      "minUsedBytes",
      "maxUsedBytes",
      "minObjects",
      "maxObjects",
      "minQuotaBytes",
      "maxQuotaBytes",
      "minQuotaObjects",
      "maxQuotaObjects",
      "minQuotaUsageSizePercent",
      "maxQuotaUsageSizePercent",
      "minQuotaUsageObjectPercent",
      "maxQuotaUsageObjectPercent",
    ]);
    expect(bucketMetricStateFieldsForScope("owner_usage")).toEqual([
      "minOwnerUsedBytes",
      "maxOwnerUsedBytes",
      "minOwnerObjects",
      "maxOwnerObjects",
      "minOwnerQuotaUsageSizePercent",
      "maxOwnerQuotaUsageSizePercent",
      "minOwnerQuotaUsageObjectPercent",
      "maxOwnerQuotaUsageObjectPercent",
    ]);
    expect(bucketMetricStateFieldsForScope("owner_quota")).toEqual([
      "minOwnerQuotaBytes",
      "maxOwnerQuotaBytes",
      "minOwnerQuotaObjects",
      "maxOwnerQuotaObjects",
    ]);
  });

  it("derives summary labels with the operator and percent format", () => {
    expect(BUCKET_METRIC_SUMMARY_DEFINITIONS).toHaveLength(24);
    expect(BUCKET_METRIC_SUMMARY_DEFINITIONS[0]).toEqual({
      id: "minUsedBytes",
      label: "Used bytes >=",
      requiresStats: true,
    });
    const percentFields = BUCKET_METRIC_SUMMARY_DEFINITIONS.filter(
      (definition) => definition.format === "percent",
    );
    expect(percentFields.map(({ id }) => id)).toEqual([
      "minQuotaUsageSizePercent",
      "maxQuotaUsageSizePercent",
      "minQuotaUsageObjectPercent",
      "maxQuotaUsageObjectPercent",
      "minOwnerQuotaUsageSizePercent",
      "maxOwnerQuotaUsageSizePercent",
      "minOwnerQuotaUsageObjectPercent",
      "maxOwnerQuotaUsageObjectPercent",
    ]);
    expect(
      BUCKET_METRIC_SUMMARY_DEFINITIONS.filter(
        (definition) => !definition.requiresStats,
      ).map(({ id }) => id),
    ).toEqual([
      "minOwnerQuotaBytes",
      "maxOwnerQuotaBytes",
      "minOwnerQuotaObjects",
      "maxOwnerQuotaObjects",
    ]);
  });

  it("renders the drawer sections in control order with owner quota before owner usage", () => {
    expect(bucketMetricControlSections().map((section) => section.id)).toEqual([
      "usage",
      "quota",
      "quota_usage",
      "owner_quota",
      "owner_usage",
      "owner_usage_percent",
    ]);
    expect(BUCKET_METRIC_SECTIONS.map((section) => section.id)).toEqual([
      "usage",
      "quota",
      "quota_usage",
      "owner_usage",
      "owner_usage_percent",
      "owner_quota",
    ]);
  });

  it("maps owner enrichment includes and stats columns to the declared dimensions", () => {
    expect(bucketMetricColumnsForOwnerInclude("owner_quota")).toEqual([
      "owner_quota_usage_size_percent",
      "owner_quota_usage_object_percent",
      "owner_quota_max_size_bytes",
      "owner_quota_max_objects",
    ]);
    expect(bucketMetricColumnsForOwnerInclude("owner_quota_usage")).toEqual([
      "owner_used_bytes",
      "owner_object_count",
      "owner_quota_usage_size_percent",
      "owner_quota_usage_object_percent",
    ]);
    expect(bucketMetricStatsColumns()).toEqual([
      "used_bytes",
      "object_count",
      "quota_max_size_bytes",
      "quota_max_objects",
      "quota_usage_size_percent",
      "quota_usage_object_percent",
      "owner_used_bytes",
      "owner_object_count",
      "owner_quota_usage_size_percent",
      "owner_quota_usage_object_percent",
    ]);
  });

  it("declares feature detail columns with unique ids and include tokens", () => {
    expect(BUCKET_FEATURE_DETAIL_COLUMNS).toHaveLength(24);
    expect(
      new Set(BUCKET_FEATURE_DETAIL_COLUMNS.map((column) => column.id)).size,
    ).toBe(24);
    expect(
      new Set(BUCKET_FEATURE_DETAIL_COLUMNS.map((column) => column.include)).size,
    ).toBe(24);
  });
});