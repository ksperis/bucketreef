/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { quotaSizeBytes, QUOTA_SIZE_UNIT_BYTES, type QuotaSizeUnit } from "../../utils/quotaUnits";

type AdminQuotaFormValues = {
  quota_max_size_value: string;
  quota_max_size_unit: QuotaSizeUnit;
  quota_max_objects: string;
};

type AdminQuotaChanges = {
  quota_max_size_bytes?: number | null;
  quota_max_objects?: number | null;
};

/** Build a partial RGW quota patch, preserving every unchanged dimension. */
export function adminQuotaChanges(
  draft: AdminQuotaFormValues,
  baseline: AdminQuotaFormValues,
): AdminQuotaChanges {
  const changes: AdminQuotaChanges = {};
  const storageValueChanged = draft.quota_max_size_value !== baseline.quota_max_size_value;
  const storageUnitChanged = draft.quota_max_size_value !== ""
    && draft.quota_max_size_unit !== baseline.quota_max_size_unit;

  if (storageValueChanged || storageUnitChanged) {
    changes.quota_max_size_bytes = draft.quota_max_size_value !== ""
      ? quotaSizeBytes(draft.quota_max_size_value, draft.quota_max_size_unit)
      : null;
  }
  if (draft.quota_max_objects !== baseline.quota_max_objects) {
    changes.quota_max_objects = draft.quota_max_objects !== ""
      ? Number(draft.quota_max_objects)
      : null;
  }
  return changes;
}

export function adminQuotaChanged(
  draft: AdminQuotaFormValues,
  baseline: AdminQuotaFormValues,
): boolean {
  const changes = adminQuotaChanges(draft, baseline);
  return "quota_max_size_bytes" in changes || "quota_max_objects" in changes;
}

type AdminQuotaSizeEditorValue = {
  value: string;
  unit: QuotaSizeUnit;
};

export function buildAdminQuotaSizeEditorValue(
  quotaBytes?: number | null,
): AdminQuotaSizeEditorValue {
  if (quotaBytes == null) {
    return { value: "", unit: "GiB" };
  }
  if (quotaBytes > 0 && quotaBytes < QUOTA_SIZE_UNIT_BYTES.GiB && quotaBytes % QUOTA_SIZE_UNIT_BYTES.MiB === 0) {
    return { value: String(quotaBytes / QUOTA_SIZE_UNIT_BYTES.MiB), unit: "MiB" };
  }
  return { value: String(quotaBytes / QUOTA_SIZE_UNIT_BYTES.GiB), unit: "GiB" };
}
