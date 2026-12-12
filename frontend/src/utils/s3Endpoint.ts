/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */

export function normalizeS3Endpoint(value?: string | null): string {
  return (value ?? "").trim().replace(/\/+$/, "");
}

export function isSameS3Endpoint(source?: string | null, target?: string | null): boolean {
  const sourceEndpoint = normalizeS3Endpoint(source);
  return Boolean(sourceEndpoint && sourceEndpoint === normalizeS3Endpoint(target));
}
