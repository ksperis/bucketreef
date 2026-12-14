/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client from "./client";
import type { S3ExecutionContextSelector } from "./accountParams";
import { buildS3ContextRequestConfig } from "./accountParams";
import type {
  AccessKeyMetadata,
  AccessKeyMetadataInput,
} from "./accessKeyContracts";

export type ManagerCephAccessKey = AccessKeyMetadata & {
  access_key_id: string;
  status: string | null;
  created_at: string | null;
  is_ui_managed: boolean;
  is_active: boolean;
  is_private_access_managed: boolean;
  managed_connection_id: number | null;
  management_source?: string | null;
  management_owner?: string | null;
};

export type ManagerCephGeneratedAccessKey = AccessKeyMetadata & {
  access_key_id: string;
  secret_access_key: string;
  created_at: string | null;
};

export async function listManagerCephAccessKeys(contextId?: S3ExecutionContextSelector): Promise<ManagerCephAccessKey[]> {
  const { data } = await client.get<ManagerCephAccessKey[]>(
    "/manager/ceph/keys",
    buildS3ContextRequestConfig(contextId),
  );
  return data;
}

export async function createManagerCephAccessKey(
  contextId?: S3ExecutionContextSelector,
  metadata?: AccessKeyMetadataInput,
): Promise<ManagerCephGeneratedAccessKey> {
  const { data } = await client.post<ManagerCephGeneratedAccessKey>(
    "/manager/ceph/keys",
    metadata ?? {},
    buildS3ContextRequestConfig(contextId)
  );
  return data;
}

export async function updateManagerCephAccessKeyMetadata(
  contextId: S3ExecutionContextSelector,
  accessKeyId: string,
  metadata: AccessKeyMetadataInput,
): Promise<AccessKeyMetadata> {
  const { data } = await client.patch<AccessKeyMetadata>(
    `/manager/ceph/keys/${encodeURIComponent(accessKeyId)}/metadata`,
    metadata,
    buildS3ContextRequestConfig(contextId),
  );
  return data;
}

export async function updateManagerCephAccessKeyStatus(
  contextId: S3ExecutionContextSelector,
  accessKeyId: string,
  active: boolean
): Promise<ManagerCephAccessKey> {
  const { data } = await client.put<ManagerCephAccessKey>(
    `/manager/ceph/keys/${encodeURIComponent(accessKeyId)}/status`,
    { active },
    buildS3ContextRequestConfig(contextId)
  );
  return data;
}

export async function deleteManagerCephAccessKey(contextId: S3ExecutionContextSelector, accessKeyId: string): Promise<void> {
  await client.delete(
    `/manager/ceph/keys/${encodeURIComponent(accessKeyId)}`,
    buildS3ContextRequestConfig(contextId),
  );
}
