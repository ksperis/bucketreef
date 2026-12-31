/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client, { buildApiRequestUrl } from "./client";
import { managerBucketDetails } from "./bucketDetails";
import type {
  BucketCors,
  BucketEncryptionConfiguration,
  BucketLifecycleConfig,
  BucketLoggingConfiguration,
  BucketNotificationConfiguration,
  BucketObjectLockConfiguration,
  BucketPolicy,
  BucketProperties,
  BucketPublicAccessBlock,
  BucketPublicAccessBlockUpdate,
  BucketWebsiteConfiguration,
} from "./bucketContracts";

const {
  deleteBucketCors,
  deleteBucketLifecycle,
  deleteBucketLogging,
  deleteBucketNotifications,
  deleteBucketPolicy,
  getBucketCors,
  getBucketEncryption,
  getBucketLifecycle,
  getBucketLogging,
  getBucketNotifications,
  getBucketPolicy,
  getBucketProperties,
  getBucketPublicAccessBlock,
  getBucketWebsite,
  putBucketCors,
  putBucketLifecycle,
  putBucketLogging,
  putBucketNotifications,
  putBucketPolicy,
  setBucketVersioning,
  updateBucketObjectLock,
  updateBucketPublicAccessBlock,
} = managerBucketDetails;
import type {
  CephAdminBucket,
  PaginatedCephAdminBucketsResponse,
} from "./cephAdminBuckets";
import type { CephAdminListingStreamProgress } from "./cephAdminEntityListing";
import {
  buildBucketListingQuery,
  buildBucketListingRequestBody,
  shouldUsePostBucketListing,
  type BucketListingParams,
} from "./bucketListingTransport";
import {
  streamApiResultWithSse,
  type SseStreamOptions,
} from "./sseApiStream";

export type { CephAdminBucket };

const STORAGE_OPS_BUCKET_REF_SEPARATOR = "::";
export const STORAGE_OPS_SCOPE_ID = 1;

export type StorageOpsBucket = CephAdminBucket & {
  context_id: string;
  context_name: string;
  context_kind: "account" | "connection" | "s3_user";
  endpoint_id?: number | null;
  endpoint_name?: string | null;
  bucket_name?: string | null;
  bucket_identity?: string | null;
};

export type StorageOpsSummary = {
  total_contexts: number;
  total_accounts: number;
  total_s3_users: number;
  total_connections: number;
  total_shared_connections: number;
  total_private_connections: number;
  total_endpoints: number;
};

type StorageOpsBucketListingCacheRefreshResponse = {
  refreshed: boolean;
  contexts: number;
  endpoints: number;
};

export type StorageOpsListingCoverage = {
  contexts_total: number;
  contexts_listed: number;
  contexts_failed: number;
  contexts_unresolved: number;
  contexts_without_stats: number;
  complete: boolean;
};

type PaginatedStorageOpsBucketsResponse = Omit<PaginatedCephAdminBucketsResponse, "items"> & {
  items: StorageOpsBucket[];
  coverage: StorageOpsListingCoverage;
};

type StorageOpsBucketRef = {
  contextId: string;
  bucketName: string;
};

type ListStorageOpsBucketsOptions = {
  signal?: AbortSignal;
};

export function decodeStorageOpsBucketRef(value: string): StorageOpsBucketRef | null {
  const text = String(value ?? "");
  const separatorIndex = text.indexOf(STORAGE_OPS_BUCKET_REF_SEPARATOR);
  if (separatorIndex <= 0) return null;
  const contextId = text.slice(0, separatorIndex).trim();
  const bucketName = text.slice(separatorIndex + STORAGE_OPS_BUCKET_REF_SEPARATOR.length).trim();
  if (!contextId || !bucketName) return null;
  return { contextId, bucketName };
}

export async function fetchStorageOpsSummary(): Promise<StorageOpsSummary> {
  const { data } = await client.get<StorageOpsSummary>("/storage-ops/summary");
  return data;
}

function resolveBucketTarget(bucketRef: string): StorageOpsBucketRef {
  const decoded = decodeStorageOpsBucketRef(bucketRef);
  if (!decoded) {
    throw new Error("Invalid Storage Ops bucket identifier");
  }
  return decoded;
}

export async function listStorageOpsBuckets(
  _scopeId: number,
  params?: BucketListingParams,
  options?: ListStorageOpsBucketsOptions
): Promise<PaginatedStorageOpsBucketsResponse> {
  const usePost = shouldUsePostBucketListing(params);
  const { data } = usePost
    ? await client.post<PaginatedStorageOpsBucketsResponse>(
        "/storage-ops/buckets/query",
        buildBucketListingRequestBody(params),
        {
          signal: options?.signal,
        }
      )
    : await client.get<PaginatedStorageOpsBucketsResponse>("/storage-ops/buckets", {
        params: buildBucketListingQuery(params),
        signal: options?.signal,
      });
  return data;
}

export async function refreshStorageOpsBucketListingCache(
  _scopeId: number
): Promise<StorageOpsBucketListingCacheRefreshResponse> {
  const { data } = await client.post<StorageOpsBucketListingCacheRefreshResponse>("/storage-ops/buckets/cache/refresh");
  return data;
}

export async function streamStorageOpsBuckets(
  _scopeId: number,
  params?: BucketListingParams,
  options?: SseStreamOptions<CephAdminListingStreamProgress>
): Promise<PaginatedStorageOpsBucketsResponse> {
  const query = buildBucketListingQuery(params);
  return streamApiResultWithSse<CephAdminListingStreamProgress, PaginatedStorageOpsBucketsResponse>({
    url: buildApiRequestUrl("/storage-ops/buckets/stream", query),
    options,
    streamFailedLabel: "Advanced search stream failed",
    missingResultMessage: "Advanced search stream ended without a result payload",
  });
}

export async function getStorageOpsBucketProperties(_scopeId: number, bucketRef: string): Promise<BucketProperties> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketProperties(contextId, bucketName);
}

export async function getStorageOpsBucketPublicAccessBlock(
  _scopeId: number,
  bucketRef: string
): Promise<BucketPublicAccessBlock> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketPublicAccessBlock(contextId, bucketName);
}

export async function updateStorageOpsBucketPublicAccessBlock(
  _scopeId: number,
  bucketRef: string,
  payload: BucketPublicAccessBlockUpdate
): Promise<BucketPublicAccessBlock> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return updateBucketPublicAccessBlock(contextId, bucketName, payload);
}

export async function getStorageOpsBucketLifecycle(_scopeId: number, bucketRef: string): Promise<BucketLifecycleConfig> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketLifecycle(contextId, bucketName);
}

export async function putStorageOpsBucketLifecycle(
  _scopeId: number,
  bucketRef: string,
  rules: Record<string, unknown>[]
): Promise<BucketLifecycleConfig> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return putBucketLifecycle(contextId, bucketName, rules);
}

export async function deleteStorageOpsBucketLifecycle(_scopeId: number, bucketRef: string): Promise<void> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  await deleteBucketLifecycle(contextId, bucketName);
}

export async function getStorageOpsBucketCors(_scopeId: number, bucketRef: string): Promise<BucketCors> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketCors(contextId, bucketName);
}

export async function putStorageOpsBucketCors(
  _scopeId: number,
  bucketRef: string,
  rules: Record<string, unknown>[]
): Promise<BucketCors> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return putBucketCors(contextId, bucketName, rules);
}

export async function deleteStorageOpsBucketCors(_scopeId: number, bucketRef: string): Promise<void> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  await deleteBucketCors(contextId, bucketName);
}

export async function getStorageOpsBucketPolicy(_scopeId: number, bucketRef: string): Promise<BucketPolicy> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketPolicy(contextId, bucketName);
}

export async function putStorageOpsBucketPolicy(
  _scopeId: number,
  bucketRef: string,
  policy: Record<string, unknown>
): Promise<BucketPolicy> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return putBucketPolicy(contextId, bucketName, policy);
}

export async function deleteStorageOpsBucketPolicy(_scopeId: number, bucketRef: string): Promise<void> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  await deleteBucketPolicy(contextId, bucketName);
}

export async function getStorageOpsBucketLogging(
  _scopeId: number,
  bucketRef: string
): Promise<BucketLoggingConfiguration> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketLogging(contextId, bucketName);
}

export async function putStorageOpsBucketLogging(
  _scopeId: number,
  bucketRef: string,
  payload: BucketLoggingConfiguration
): Promise<BucketLoggingConfiguration> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return putBucketLogging(contextId, bucketName, payload);
}

export async function deleteStorageOpsBucketLogging(_scopeId: number, bucketRef: string): Promise<void> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  await deleteBucketLogging(contextId, bucketName);
}

export async function getStorageOpsBucketNotifications(
  _scopeId: number,
  bucketRef: string
): Promise<BucketNotificationConfiguration> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketNotifications(contextId, bucketName);
}

export async function putStorageOpsBucketNotifications(
  _scopeId: number,
  bucketRef: string,
  configuration: Record<string, unknown>
): Promise<BucketNotificationConfiguration> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return putBucketNotifications(contextId, bucketName, configuration);
}

export async function deleteStorageOpsBucketNotifications(_scopeId: number, bucketRef: string): Promise<void> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  await deleteBucketNotifications(contextId, bucketName);
}

export async function getStorageOpsBucketWebsite(
  _scopeId: number,
  bucketRef: string
): Promise<BucketWebsiteConfiguration> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketWebsite(contextId, bucketName);
}

export async function getStorageOpsBucketEncryption(
  _scopeId: number,
  bucketRef: string
): Promise<BucketEncryptionConfiguration> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return getBucketEncryption(contextId, bucketName);
}

export async function setStorageOpsBucketVersioning(
  _scopeId: number,
  bucketRef: string,
  enabled: boolean
): Promise<void> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  await setBucketVersioning(contextId, bucketName, enabled);
}

export async function updateStorageOpsBucketObjectLock(
  _scopeId: number,
  bucketRef: string,
  payload: BucketObjectLockConfiguration
): Promise<BucketObjectLockConfiguration> {
  const { contextId, bucketName } = resolveBucketTarget(bucketRef);
  return updateBucketObjectLock(contextId, bucketName, payload);
}
