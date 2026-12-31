/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import client, { buildApiRequestUrl, LONG_RUNNING_REQUEST_TIMEOUT_MS } from "./client";
import { readBlobBounded } from "./boundedBlobRead";
import {
  buildS3AccountRequestConfig,
  type S3AccountSelector,
  withS3AccountParam,
} from "./accountParams";
import { filenameFromContentDisposition } from "./contentDisposition";
import { lastNonEmptyPathSegment } from "../utils/pathSegments";
import {
  buildJsonPostRequestInit,
  streamApiResultWithSse,
  type SseStreamOptions,
} from "./sseApiStream";
import type { UserAvatarDescriptor } from "./users";
import type {
  StorageSpaceIconDescriptor,
  StorageSpaceIconPreset,
  StorageSpaceIconSource,
} from "./storageSpaceIcons";

export const PORTAL_STORAGE_SPACE_ROLES = ["Viewer", "Editor", "Owner", "Manager"] as const;
export const PORTAL_STORAGE_SPACE_STATUSES = ["Active", "Attention", "Archived"] as const;
export const PORTAL_STORAGE_SPACE_SORTS = [
  "name",
  "-name",
  "created_at",
  "-created_at",
  "used_bytes",
  "-used_bytes",
  "object_count",
  "-object_count",
  "role",
  "-role",
  "status",
  "-status",
] as const;

export type PortalStorageSpaceRole = (typeof PORTAL_STORAGE_SPACE_ROLES)[number];
export type PortalStorageSpaceStatus = (typeof PORTAL_STORAGE_SPACE_STATUSES)[number];
export type PortalStorageSpaceSort = (typeof PORTAL_STORAGE_SPACE_SORTS)[number];
export type PortalStorageSpaceGrantRole = "Viewer" | "Editor";
export type PortalStorageSpaceVisibility = "private" | "shared";
export type PortalStorageSpaceShareScope = "restricted" | "account";
export type PortalStorageSpaceAccountMemberRole = "Viewer" | "Editor";

export type PortalStorageSpaceCollaboratorPreview = {
  user_id: number;
  email: string;
  display_name: string | null;
  role: PortalStorageSpaceRole;
  avatar: UserAvatarDescriptor;
};

export type PortalStorageSpaceSummary = {
  id: string;
  name: string;
  role: PortalStorageSpaceRole;
  can_browse: boolean;
  can_delete: boolean;
  can_take_ownership: boolean;
  status: PortalStorageSpaceStatus;
  description: string | null;
  owner_label: string | null;
  collaborators: PortalStorageSpaceCollaboratorPreview[];
  collaborator_count: number;
  visibility: PortalStorageSpaceVisibility;
  share_scope: PortalStorageSpaceShareScope;
  account_member_role: PortalStorageSpaceAccountMemberRole | null;
  project_key: string | null;
  dataset_label: string | null;
  region: string | null;
  created_at: string | null;
  used_bytes: number | null;
  object_count: number | null;
  quota_max_size_bytes: number | null;
  internal_bucket_name: string | null;
  archived_at: string | null;
  name_editable: boolean;
  icon: StorageSpaceIconDescriptor;
};

export type PortalStorageSpaceInitialShare = {
  user_id: number;
  role: PortalStorageSpaceGrantRole;
};

export type PortalStorageSpaceCreate = {
  name: string;
  naming_mode: "generic_uuid" | "named_bucket";
  description?: string | null;
  visibility: PortalStorageSpaceVisibility;
  share_scope: PortalStorageSpaceShareScope;
  account_member_role: PortalStorageSpaceAccountMemberRole | null;
  initial_shares: PortalStorageSpaceInitialShare[];
  project_key?: string | null;
  dataset_label?: string | null;
};

type PortalStorageSpaceImport = {
  bucket_name: string;
  description?: string | null;
  visibility: PortalStorageSpaceVisibility;
  share_scope: PortalStorageSpaceShareScope;
  account_member_role: PortalStorageSpaceAccountMemberRole | null;
  initial_shares: PortalStorageSpaceInitialShare[];
  project_key?: string | null;
  dataset_label?: string | null;
};

type PortalStorageSpaceUpdate = {
  name?: string;
  description?: string | null;
  share_scope?: PortalStorageSpaceShareScope;
  account_member_role?: PortalStorageSpaceAccountMemberRole | null;
  project_key?: string | null;
  dataset_label?: string | null;
  archived?: boolean;
};

export type PortalStorageObjectDetail = {
  key: string;
  name: string;
  size: number | null;
  last_modified: string | null;
  content_type: string | null;
  storage_class: string | null;
  encryption: string | null;
  preview_type: "text" | "image" | "unavailable";
  preview_text: string | null;
  preview_unavailable_reason: string | null;
};

type PortalStorageObjectDownload = {
  blob: Blob;
  filename: string;
};

export type PortalStorageSpaceVersioningStatus = "Enabled" | "Suspended" | "Disabled";

export type PortalStorageSpaceSettings = {
  versioning_enabled: boolean;
  versioning_status: PortalStorageSpaceVersioningStatus;
  lifecycle_enabled: boolean;
  version_history_retention_days: number;
  can_update: boolean;
};

type PortalStorageSpaceSettingsUpdate = Pick<
  PortalStorageSpaceSettings,
  "versioning_enabled" | "lifecycle_enabled" | "version_history_retention_days"
>;

export type PortalStorageObjectVersion = {
  key: string;
  version_id: string;
  is_latest: boolean;
  is_delete_marker: boolean;
  last_modified: string | null;
  size: number | null;
};

export type PortalStorageObjectVersionsResponse = {
  key: string;
  versioning_status: PortalStorageSpaceVersioningStatus;
  can_restore: boolean;
  versions: PortalStorageObjectVersion[];
  is_truncated: boolean;
  next_key_marker: string | null;
  next_version_id_marker: string | null;
};

type PortalStorageObjectRestoreResponse = {
  key: string;
  restored_from_version_id: string;
  message: string;
};

export type PortalDeletedPrefixRestoreFailure = {
  key: string;
  detail: string;
};

export type PortalDeletedPrefixRestoreProgress = {
  request_id: string | null;
  stage: "prepare" | "list" | "restore" | "completed";
  storage_space_id: string;
  storage_space_name: string;
  prefix: string;
  scanned_versions: number;
  scanned_delete_markers: number;
  restore_candidates: number;
  restored_objects: number;
  failed_objects: number;
  total_candidates_final: boolean;
  message: string | null;
};

export type PortalDeletedPrefixRestoreResult = {
  status: "completed" | "partial" | "canceled";
  storage_space_id: string;
  storage_space_name: string;
  prefix: string;
  scanned_versions: number;
  scanned_delete_markers: number;
  restore_candidates: number;
  restored_objects: number;
  failed_objects: number;
  failures: PortalDeletedPrefixRestoreFailure[];
  failures_truncated: boolean;
  started_at: string;
  finished_at: string;
};

type PortalDeletedPrefixRestoreStreamOptions = SseStreamOptions<PortalDeletedPrefixRestoreProgress>;

export type PortalStorageSpaceVersionCleanupProgress = {
  request_id: string | null;
  stage: "prepare" | "list" | "delete" | "completed";
  storage_space_id: string;
  storage_space_name: string;
  scanned_versions: number;
  scanned_delete_markers: number;
  delete_candidates: number;
  deleted_versions: number;
  deleted_delete_markers: number;
  bytes_freed: number;
  total_candidates_final: boolean;
  message: string | null;
};

export type PortalStorageSpaceVersionCleanupResult = {
  status: "completed" | "failed" | "canceled";
  storage_space_id: string;
  storage_space_name: string;
  scanned_versions: number;
  scanned_delete_markers: number;
  deleted_versions: number;
  deleted_delete_markers: number;
  bytes_freed: number;
  started_at: string;
  finished_at: string;
};

type PortalStorageSpaceVersionCleanupStreamOptions = SseStreamOptions<PortalStorageSpaceVersionCleanupProgress>;

export async function listPortalStorageSpaces(
  accountId: S3AccountSelector,
  options?: {
    search?: string;
    role?: PortalStorageSpaceRole;
    status?: PortalStorageSpaceStatus;
    sort?: PortalStorageSpaceSort;
    includeArchived?: boolean;
  }
): Promise<PortalStorageSpaceSummary[]> {
  const baseParams: Record<string, string | boolean> = {};
  if (options?.search) {
    baseParams.search = options.search;
  }
  if (options?.role) {
    baseParams.role = options.role;
  }
  if (options?.status) {
    baseParams.status = options.status;
  }
  if (options?.sort) {
    baseParams.sort = options.sort;
  }
  if (options?.includeArchived) {
    baseParams.include_archived = true;
  }
  const { data } = await client.get<PortalStorageSpaceSummary[]>(
    "/portal/storage-spaces",
    buildS3AccountRequestConfig(accountId, baseParams),
  );
  return data;
}

export async function createPortalStorageSpace(
  accountId: S3AccountSelector,
  payload: PortalStorageSpaceCreate
): Promise<PortalStorageSpaceSummary> {
  const { data } = await client.post<PortalStorageSpaceSummary>(
    "/portal/storage-spaces",
    payload,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function importPortalStorageSpace(
  accountId: S3AccountSelector,
  payload: PortalStorageSpaceImport
): Promise<PortalStorageSpaceSummary> {
  const { data } = await client.post<PortalStorageSpaceSummary>(
    "/portal/storage-spaces/import",
    payload,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function updatePortalStorageSpace(
  accountId: S3AccountSelector,
  spaceId: string,
  payload: PortalStorageSpaceUpdate
): Promise<PortalStorageSpaceSummary> {
  const { data } = await client.patch<PortalStorageSpaceSummary>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}`,
    payload,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function fetchPortalStorageSpaceSettings(
  accountId: S3AccountSelector,
  spaceId: string
): Promise<PortalStorageSpaceSettings> {
  const { data } = await client.get<PortalStorageSpaceSettings>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/settings`,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function updatePortalStorageSpaceSettings(
  accountId: S3AccountSelector,
  spaceId: string,
  payload: PortalStorageSpaceSettingsUpdate
): Promise<PortalStorageSpaceSettings> {
  const { data } = await client.put<PortalStorageSpaceSettings>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/settings`,
    payload,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function updatePortalStorageSpaceIcon(
  accountId: S3AccountSelector,
  spaceId: string,
  payload: { source: StorageSpaceIconSource; preset?: StorageSpaceIconPreset | null }
): Promise<StorageSpaceIconDescriptor> {
  const { data } = await client.put<StorageSpaceIconDescriptor>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/icon`,
    payload,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function uploadPortalStorageSpaceIcon(
  accountId: S3AccountSelector,
  spaceId: string,
  file: File
): Promise<StorageSpaceIconDescriptor> {
  const formData = new FormData();
  formData.append("file", file);
  const { data } = await client.put<StorageSpaceIconDescriptor>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/icon/image`,
    formData,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function takePortalStorageSpaceOwnership(
  accountId: S3AccountSelector,
  spaceId: string
): Promise<PortalStorageSpaceSummary> {
  const { data } = await client.post<PortalStorageSpaceSummary>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/take-ownership`,
    undefined,
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export async function deletePortalStorageSpace(
  accountId: S3AccountSelector,
  spaceId: string
): Promise<void> {
  await client.delete(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}`,
    buildS3AccountRequestConfig(accountId),
  );
}

export async function fetchPortalStorageSpaceObjectDetail(
  accountId: S3AccountSelector,
  spaceId: string,
  key: string,
  versionId?: string | null,
  signal?: AbortSignal,
): Promise<PortalStorageObjectDetail> {
  const { data } = await client.get<PortalStorageObjectDetail>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/objects/detail`,
    {
      ...buildS3AccountRequestConfig(accountId, {
        key,
        ...(versionId != null ? { version_id: versionId } : {}),
      }),
      ...(signal ? { signal } : {}),
    },
  );
  return data;
}

export async function fetchPortalStorageSpaceObjectVersions(
  accountId: S3AccountSelector,
  spaceId: string,
  key: string,
  markers?: {
    keyMarker?: string | null;
    versionIdMarker?: string | null;
  }
): Promise<PortalStorageObjectVersionsResponse> {
  const { data } = await client.get<PortalStorageObjectVersionsResponse>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/objects/versions`,
    buildS3AccountRequestConfig(accountId, {
      key,
      ...(markers?.keyMarker ? { key_marker: markers.keyMarker } : {}),
      ...(markers?.versionIdMarker
        ? { version_id_marker: markers.versionIdMarker }
        : {}),
    }),
  );
  return data;
}

export async function restorePortalStorageSpaceObject(
  accountId: S3AccountSelector,
  spaceId: string,
  key: string,
  versionId?: string | null
): Promise<PortalStorageObjectRestoreResponse> {
  const { data } = await client.post<PortalStorageObjectRestoreResponse>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/objects/restore`,
    {
      key,
      ...(versionId ? { version_id: versionId } : {}),
    },
    buildS3AccountRequestConfig(accountId),
  );
  return data;
}

export function streamPortalDeletedPrefixRestore(
  accountId: S3AccountSelector,
  spaceId: string,
  prefix: string,
  options?: PortalDeletedPrefixRestoreStreamOptions
): Promise<PortalDeletedPrefixRestoreResult> {
  const queryParams = withS3AccountParam(undefined, accountId) ?? {};
  return streamApiResultWithSse<
    PortalDeletedPrefixRestoreProgress,
    PortalDeletedPrefixRestoreResult
  >({
    url: buildApiRequestUrl(
      `/portal/storage-spaces/${encodeURIComponent(spaceId)}/trash/restore-prefix/stream`,
      queryParams,
    ),
    options,
    requestInit: buildJsonPostRequestInit({ prefix }),
    streamFailedLabel: "Deleted folder restoration stream failed",
    missingResultMessage:
      "Deleted folder restoration stream ended without a result payload",
  });
}

export async function deletePortalStorageSpaceObject(
  accountId: S3AccountSelector,
  spaceId: string,
  key: string
): Promise<void> {
  await client.delete(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/objects`,
    buildS3AccountRequestConfig(accountId, { key }),
  );
}

export function portalStorageSpaceVersionCleanupConfirmationPhrase(spaceName: string): string {
  return `CLEAN HISTORY ${spaceName.toUpperCase()}`;
}

export function streamPortalStorageSpaceVersionCleanup(
  accountId: S3AccountSelector,
  spaceId: string,
  payload: { confirmation: string },
  options?: PortalStorageSpaceVersionCleanupStreamOptions
): Promise<PortalStorageSpaceVersionCleanupResult> {
  const queryParams = withS3AccountParam(undefined, accountId) ?? {};
  return streamApiResultWithSse<
    PortalStorageSpaceVersionCleanupProgress,
    PortalStorageSpaceVersionCleanupResult
  >({
    url: buildApiRequestUrl(
      `/portal/storage-spaces/${encodeURIComponent(spaceId)}/versions/cleanup/stream`,
      queryParams,
    ),
    options,
    requestInit: buildJsonPostRequestInit(payload),
    streamFailedLabel: "Storage Space history cleanup stream failed",
    missingResultMessage: "Storage Space history cleanup stream ended without a result payload",
  });
}

export async function downloadPortalStorageSpaceObject(
  accountId: S3AccountSelector,
  spaceId: string,
  key: string,
  signal?: AbortSignal,
  versionId?: string | null,
): Promise<PortalStorageObjectDownload> {
  const response = await client.get<Blob>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/objects/download`,
    {
      ...buildS3AccountRequestConfig(accountId, {
        key,
        ...(versionId != null ? { version_id: versionId } : {}),
      }),
      responseType: "blob",
      ...(signal ? { signal } : {}),
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
    }
  );
  const fallback = lastNonEmptyPathSegment(key, "download");
  const filename = filenameFromContentDisposition(response.headers?.["content-disposition"], fallback);
  return { blob: response.data, filename };
}

/**
 * Downloads a bounded prefix of a Portal storage space object for previews.
 * The request keeps the Portal download contract but never buffers more than
 * `maxBytes + 1` bytes, so a stale or oversized object cannot drag the whole
 * payload into the browser.
 */
export async function downloadPortalStorageSpaceObjectBounded(
  accountId: S3AccountSelector,
  spaceId: string,
  key: string,
  maxBytes: number,
  signal?: AbortSignal,
): Promise<Blob> {
  const { data } = await client.get<Response>(
    `/portal/storage-spaces/${encodeURIComponent(spaceId)}/objects/download`,
    {
      ...buildS3AccountRequestConfig(accountId, { key }),
      responseType: "response",
      ...(signal ? { signal } : {}),
      timeout: LONG_RUNNING_REQUEST_TIMEOUT_MS,
    }
  );
  return readBlobBounded(data, maxBytes);
}
