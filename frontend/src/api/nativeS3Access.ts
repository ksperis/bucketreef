/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import client from "./client";

export type NativeS3Access = {
  id: number | null;
  resource_kind: "account" | "s3_user";
  resource_id: number;
  resource_name: string;
  mode: "personal_iam" | "personal_key";
  state: string;
  self_service: boolean;
  browser_available: boolean;
};

export async function listNativeS3Access(signal?: AbortSignal): Promise<NativeS3Access[]> {
  return (await client.get<NativeS3Access[]>("/connections/managed-access", { signal })).data;
}

export async function removeNativeS3SelfService(id: number): Promise<void> {
  await client.delete(`/connections/managed-access/${id}/self-service`);
}
