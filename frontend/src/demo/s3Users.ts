/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import type { S3User } from "../api/s3Users";
import type { StorageStats } from "../api/stats";
import { bucketView, type DemoBucket, type DemoS3User, type DemoState } from "./state";

export type DemoS3UserResource = DemoS3User & {
  storage_endpoint_id: number;
  storage_endpoint_name: string;
  storage_endpoint_url: string;
};

export function demoS3UserResources(state: DemoState): DemoS3UserResource[] {
  return state.s3Users.map(user => {
    const account = state.accounts.find(candidate => candidate.id === user.accountId);
    if (!account) throw new Error(`Demo RGW user ${user.id} references a missing account`);
    return {
      ...user,
      storage_endpoint_id: account.storage_endpoint_id,
      storage_endpoint_name: account.storage_endpoint_name,
      storage_endpoint_url: account.storage_endpoint_url,
    };
  });
}

export function demoS3UserBuckets(state: DemoState, user: Pick<DemoS3User, "id" | "accountId">): DemoBucket[] {
  const accountUsers = state.s3Users
    .filter(candidate => candidate.accountId === user.accountId)
    .sort((left, right) => left.id - right.id);
  const principalIndex = accountUsers.findIndex(candidate => candidate.id === user.id);
  if (principalIndex < 0) return [];
  return state.buckets
    .filter(bucket => bucket.accountId === user.accountId)
    .sort((left, right) => left.name.localeCompare(right.name))
    .filter((_, index) => index % accountUsers.length === principalIndex);
}

export function demoS3UserView(state: DemoState, user: DemoS3User): S3User {
  const resource = demoS3UserResources(state).find(candidate => candidate.id === user.id);
  if (!resource) throw new Error(`Demo RGW user ${user.id} is missing`);
  const {
    accountId: _accountId,
    keys: _keys,
    ...stored
  } = user;
  return {
    ...stored,
    storage_endpoint_id: resource.storage_endpoint_id,
    storage_endpoint_name: resource.storage_endpoint_name,
    storage_endpoint_url: resource.storage_endpoint_url,
    bucket_count: demoS3UserBuckets(state, user).length,
    user_links: state.users.flatMap(candidate => (candidate.s3_user_links ?? [])
      .filter(link => link.s3_user_id === user.id)
      .map(link => ({
        user_id: candidate.id,
        user_email: candidate.email,
        user_full_name: candidate.full_name,
        user_avatar: candidate.avatar,
        allow_manager_browser_data_access: link.allow_manager_browser_data_access,
        manager_access: link.manager_access,
        browser_mode: link.browser_mode,
      }))),
    group_links: state.groups.flatMap(group => group.s3_user_links
      .filter(link => link.s3_user_id === user.id)
      .map(link => ({
        group_id: group.id,
        group_name: group.name,
        group_description: group.description,
        group_avatar: group.avatar,
        allow_manager_browser_data_access: link.allow_manager_browser_data_access,
        manager_access: link.manager_access,
        browser_mode: link.browser_mode,
      }))),
  };
}

export function listDemoS3Users(state: DemoState): S3User[] {
  return state.s3Users.map(user => demoS3UserView(state, user));
}

export function demoS3UserStats(state: DemoState, user: DemoS3User): StorageStats {
  const bucket_usage = demoS3UserBuckets(state, user).map(bucketView);
  const total_bytes = bucket_usage.reduce((total, bucket) => total + (bucket.used_bytes ?? 0), 0);
  const total_objects = bucket_usage.reduce((total, bucket) => total + (bucket.object_count ?? 0), 0);
  const non_empty_buckets = bucket_usage.filter(bucket => (bucket.object_count ?? 0) > 0).length;
  return {
    total_buckets: bucket_usage.length,
    total_bytes,
    total_objects,
    bucket_usage: bucket_usage.map(bucket => ({
      name: bucket.name,
      used_bytes: bucket.used_bytes ?? null,
      object_count: bucket.object_count ?? null,
    })),
    bucket_overview: {
      bucket_count: bucket_usage.length,
      non_empty_buckets,
      empty_buckets: bucket_usage.length - non_empty_buckets,
      avg_bucket_size_bytes: bucket_usage.length ? total_bytes / bucket_usage.length : null,
      avg_objects_per_bucket: bucket_usage.length ? total_objects / bucket_usage.length : null,
    },
  };
}

export function demoAssignedS3UserCount(state: DemoState): number {
  const directlyAssigned = new Set(
    state.users.flatMap(user => (user.s3_user_links ?? []).map(link => link.s3_user_id)),
  );
  return state.s3Users.filter(user => directlyAssigned.has(user.id)).length;
}
