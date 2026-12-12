/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useEffect, useState } from "react";
import type { BucketDetailControllerOptions } from "./bucketDetailControllerOptions";
import { managerBucketDetails } from "../../../api/bucketDetails";
import type { BucketQuotaUpdate } from "../../../api/bucketContracts";
import { updateCephAdminBucketQuota } from "../../../api/cephAdminBucketDetails";
import { extractApiError } from "../../../utils/apiError";
import { QUOTA_SIZE_UNIT_BYTES, type QuotaSizeUnit } from "../../../utils/quotaUnits";

const { updateBucketQuota } = managerBucketDetails;

type BucketQuotaDraft = {
  maxObjects: string;
  maxSize: string;
  unit: QuotaSizeUnit;
};

type UseBucketQuotaControllerOptions = BucketDetailControllerOptions & {
  editable: boolean;
  maxObjects?: number | null;
  maxSizeBytes?: number | null;
  onSaved: () => Promise<void> | void;
};

const emptyDraft: BucketQuotaDraft = {
  maxObjects: "",
  maxSize: "",
  unit: "GiB",
};

function quotaToDraft(
  maxSizeBytes?: number | null,
  maxObjects?: number | null,
): BucketQuotaDraft {
  const sizeInGiB =
    maxSizeBytes != null && maxSizeBytes > 0
      ? maxSizeBytes / QUOTA_SIZE_UNIT_BYTES.GiB
      : null;
  return {
    maxObjects: maxObjects != null && maxObjects > 0 ? String(maxObjects) : "",
    maxSize: sizeInGiB == null ? "" : String(sizeInGiB),
    unit: "GiB",
  };
}

function normalizedDraft(draft: BucketQuotaDraft): BucketQuotaDraft {
  return {
    maxObjects: draft.maxObjects.trim(),
    maxSize: draft.maxSize.trim(),
    unit: draft.unit,
  };
}

function draftsMatch(left: BucketQuotaDraft, right: BucketQuotaDraft): boolean {
  const normalizedLeft = normalizedDraft(left);
  const normalizedRight = normalizedDraft(right);
  return (
    normalizedLeft.maxObjects === normalizedRight.maxObjects &&
    normalizedLeft.maxSize === normalizedRight.maxSize &&
    normalizedLeft.unit === normalizedRight.unit
  );
}

export function useBucketQuotaController({
  contextId,
  bucketName,
  cephAdmin,
  cephAdminTenant,
  editable,
  enabled,
  endpointId,
  maxObjects,
  maxSizeBytes,
  onSaved,
}: UseBucketQuotaControllerOptions) {
  const [draft, setDraft] = useState<BucketQuotaDraft>(emptyDraft);
  const [snapshot, setSnapshot] = useState<BucketQuotaDraft>(emptyDraft);
  const [error, setError] = useState<string | null>(null);
  const [status, setStatus] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const next = enabled
      ? quotaToDraft(maxSizeBytes, maxObjects)
      : emptyDraft;
    setDraft(next);
    setSnapshot(next);
  }, [
    contextId,
    bucketName,
    cephAdmin,
    enabled,
    endpointId,
    maxObjects,
    maxSizeBytes,
  ]);

  useEffect(() => {
    setError(null);
    setStatus(null);
  }, [contextId, bucketName, cephAdmin, cephAdminTenant, enabled, endpointId]);

  const update = (patch: Partial<BucketQuotaDraft>) => {
    setDraft((current) => ({ ...current, ...patch }));
    setError(null);
    setStatus(null);
  };

  const save = async () => {
    if (!bucketName || !enabled || !editable || saving) return;
    if (cephAdmin && !endpointId) return;
    if (draftsMatch(draft, snapshot)) return;

    const normalized = normalizedDraft(draft);
    const parsedSize =
      normalized.maxSize === "" ? null : Number(normalized.maxSize);
    const sizeBytes = parsedSize === null
      ? null
      : Math.trunc(parsedSize * QUOTA_SIZE_UNIT_BYTES[normalized.unit]);
    const parsedObjects =
      normalized.maxObjects === "" ? null : Number(normalized.maxObjects);
    if (
      (parsedSize !== null && (!Number.isInteger(sizeBytes) || parsedSize < 0)) ||
      (parsedObjects !== null &&
        (!Number.isSafeInteger(parsedObjects) || parsedObjects < 0))
    ) {
      setError("Invalid quota values.");
      return;
    }

    const payload: BucketQuotaUpdate = {
      enabled: parsedSize !== null || parsedObjects !== null,
      max_objects: parsedObjects ?? undefined,
      max_size_bytes: sizeBytes ?? undefined,
    };
    setSaving(true);
    setError(null);
    setStatus(null);
    try {
      if (cephAdmin) {
        if (!endpointId) return;
        await updateCephAdminBucketQuota(endpointId, bucketName, payload, cephAdminTenant);
      } else {
        await updateBucketQuota(contextId, bucketName, payload);
      }
      setDraft(normalized);
      setSnapshot(normalized);
      setStatus("Quota updated");
      await onSaved();
    } catch (saveFailure) {
      setError(extractApiError(saveFailure, "Unable to update the quota."));
    } finally {
      setSaving(false);
    }
  };

  return {
    configured: snapshot.maxSize !== "" || snapshot.maxObjects !== "",
    dirty: !draftsMatch(draft, snapshot),
    error,
    maxObjects: draft.maxObjects,
    maxSize: draft.maxSize,
    save,
    saving,
    status,
    unit: draft.unit,
    updateMaxObjects: (value: string) => update({ maxObjects: value }),
    updateMaxSize: (value: string) => update({ maxSize: value }),
    updateUnit: (value: QuotaSizeUnit) => update({ unit: value }),
  };
}
