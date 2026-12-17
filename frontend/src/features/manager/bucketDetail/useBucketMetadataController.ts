/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useCallback, useEffect, useRef, useState } from "react";
import type { BucketDetailControllerOptions } from "./bucketDetailControllerOptions";
import { useBucketDetailsApi } from "../../shared/useBucketDetailsApi";
import type { Bucket } from "../../../api/bucketContracts";
import { listCephAdminBuckets } from "../../../api/cephAdminBuckets";
import { getCephAdminBucketMetadata } from "../../../api/cephAdminBucketDetails";
import { extractApiError } from "../../../utils/apiError";

type UseBucketMetadataControllerOptions = BucketDetailControllerOptions & {
  withStats: boolean;
};

export function useBucketMetadataController({
  contextId,
  bucketName,
  cephAdmin,
  cephAdminTenant,
  enabled,
  endpointId,
  withStats,
}: UseBucketMetadataControllerOptions) {
  const bucketDetailsApi = useBucketDetailsApi();
  const [bucket, setBucket] = useState<Bucket | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const requestIdRef = useRef(0);

  useEffect(() => {
    requestIdRef.current += 1;
    setBucket(null);
    setError(null);
    setLoading(false);
  }, [contextId, bucketName, cephAdmin, cephAdminTenant, enabled, endpointId, withStats]);

  const refresh = useCallback(async () => {
    const requestId = ++requestIdRef.current;
    if (!bucketName || !enabled || (cephAdmin && !endpointId)) {
      setBucket(null);
      setError(null);
      setLoading(false);
      return;
    }

    setLoading(true);
    setError(null);
    try {
      let nextBucket: Bucket | null;
      if (cephAdmin) {
        if (!endpointId) return;
        const [response, metadata] = await Promise.all([
          listCephAdminBuckets(endpointId, {
            page: 1,
            page_size: 50,
            filter: bucketName,
            with_stats: withStats,
            include: withStats ? ["owner_quota", "owner_quota_usage"] : undefined,
          }),
          getCephAdminBucketMetadata(endpointId, bucketName, cephAdminTenant).catch(() => null),
        ]);
        const found =
          response.items.find(
            (candidate) =>
              candidate.name === bucketName &&
              (candidate.tenant || null) === (cephAdminTenant || null),
          ) ?? null;
        nextBucket = found
          ? {
              ...found,
              ...(metadata?.creation_date ? { creation_date: metadata.creation_date } : {}),
              used_bytes: found.used_bytes ?? undefined,
              object_count: found.object_count ?? undefined,
            }
          : metadata?.creation_date
            ? { name: bucketName, tenant: cephAdminTenant, creation_date: metadata.creation_date }
            : null;
      } else {
        nextBucket = await bucketDetailsApi.getBucketStats(contextId, bucketName, {
          with_stats: withStats,
        });
      }
      if (requestId !== requestIdRef.current) return;
      setBucket(nextBucket);
    } catch (loadFailure) {
      if (requestId !== requestIdRef.current) return;
      setError(
        extractApiError(loadFailure, "Unable to load bucket details."),
      );
    } finally {
      if (requestId === requestIdRef.current) {
        setLoading(false);
      }
    }
  }, [bucketDetailsApi, contextId, bucketName, cephAdmin, cephAdminTenant, enabled, endpointId, withStats]);

  return {
    bucket,
    error,
    loading,
    refresh,
  };
}
