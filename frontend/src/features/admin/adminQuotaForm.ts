/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { QUOTA_SIZE_UNIT_BYTES, type QuotaSizeUnit } from "../../utils/quotaUnits";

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

export function adminQuotaSizeBytes(value: string, unit: QuotaSizeUnit): number {
  return Math.trunc(Number(value) * QUOTA_SIZE_UNIT_BYTES[unit]);
}
