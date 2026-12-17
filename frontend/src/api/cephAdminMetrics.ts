/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client from "./client";
import type { BucketUsagePoint, ManagerTrafficStats, TrafficWindow } from "./stats";

export type CephAdminEntityMetrics = {
  total_bytes: number | null;
  total_objects: number | null;
  bucket_count: number;
  bucket_usage: BucketUsagePoint[];
  generated_at: string;
};

export type CephAdminClusterOwnerUsagePoint = {
  owner: string;
  used_bytes: number | null;
  object_count: number | null;
  bucket_count: number;
};

export type CephAdminClusterStorageTotals = {
  used_bytes: number | null;
  object_count: number | null;
  bucket_count: number;
  owners_with_usage: number;
};

export type CephAdminClusterStorageMetrics = {
  total_buckets: number;
  bucket_usage: BucketUsagePoint[];
  owner_usage: CephAdminClusterOwnerUsagePoint[];
  storage_totals: CephAdminClusterStorageTotals;
  generated_at: string;
};

export type CephAdminClusterTrafficMetrics = ManagerTrafficStats;

export async function getCephAdminAccountMetrics(
  endpointId: number,
  accountId: string,
  summary = false,
): Promise<CephAdminEntityMetrics> {
  const { data } = await client.get<CephAdminEntityMetrics>(
    `/ceph-admin/endpoints/${endpointId}/accounts/${encodeURIComponent(accountId)}/metrics`,
    summary ? { params: { summary: true } } : undefined,
  );
  return data;
}

export async function getCephAdminUserMetrics(
  endpointId: number,
  uid: string,
  tenant?: string | null,
  expectedAccountId?: string,
): Promise<CephAdminEntityMetrics> {
  const params = new URLSearchParams();
  if (tenant) params.set("tenant", tenant);
  if (expectedAccountId !== undefined) params.set("expected_account_id", expectedAccountId);
  const { data } = await client.get<CephAdminEntityMetrics>(
    `/ceph-admin/endpoints/${endpointId}/users/${encodeURIComponent(uid)}/metrics`,
    { params },
  );
  return data;
}

export async function fetchCephAdminClusterStorage(
  endpointId: number,
): Promise<CephAdminClusterStorageMetrics> {
  const { data } = await client.get<CephAdminClusterStorageMetrics>(
    `/ceph-admin/endpoints/${endpointId}/metrics/storage`,
  );
  return data;
}

export async function fetchCephAdminClusterTraffic(
  endpointId: number,
  window: TrafficWindow = "week",
  bucket?: string,
): Promise<CephAdminClusterTrafficMetrics> {
  const { data } = await client.get<CephAdminClusterTrafficMetrics>(
    `/ceph-admin/endpoints/${endpointId}/metrics/traffic`,
    { params: { window, bucket: bucket || undefined } },
  );
  return data;
}
