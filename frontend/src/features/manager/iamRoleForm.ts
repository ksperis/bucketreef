/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */

import { isRecord } from "../../utils/record";

export const EMPTY_ASSUME_ROLE_DOCUMENT = "";
export const DEFAULT_ROLE_PATH = "/";

/** Validate the JSON object shape. The storage provider validates IAM semantics. */
export function parseIamRolePolicy(text: string):
  | { document: Record<string, unknown>; error: undefined }
  | { document: undefined; error: string } {
  if (!text.trim()) return { document: undefined, error: "Assume role policy is required." };
  try {
    const document: unknown = JSON.parse(text);
    return isRecord(document)
      ? { document, error: undefined }
      : { document: undefined, error: "Policy must be a JSON object." };
  } catch {
    return { document: undefined, error: "Assume role policy must be valid JSON." };
  }
}
