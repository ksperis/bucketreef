/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
export type NativeS3Access = {
  id: number | null;
  resource_kind: "account" | "s3_user";
  resource_id: number;
  resource_name: string;
  mode: "personal_iam" | "personal_key";
  state: string;
  browser_available: boolean;
};
