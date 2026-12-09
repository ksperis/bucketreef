import type { BucketCorsStatus } from "../api/browserContracts";
import { isRecord, isStringArray } from "../utils/record";

export function demoBrowserCorsRule(origin = location.origin) {
  return {
    AllowedOrigins: [origin],
    AllowedMethods: ["GET", "PUT", "POST", "DELETE", "HEAD"],
    AllowedHeaders: ["Content-Type", "x-amz-*"],
    ExposeHeaders: ["ETag", "x-amz-request-id", "x-amz-id-2"],
    MaxAgeSeconds: 3000,
  };
}

function rawCorsRules(configuration: unknown): Record<string, unknown>[] {
  return isRecord(configuration) && Array.isArray(configuration.rules)
    ? configuration.rules.filter(isRecord)
    : [];
}

function strings(value: unknown): string[] {
  return isStringArray(value) ? value : [];
}

export function demoBrowserCorsStatus(configuration: unknown, origin?: string | null): BucketCorsStatus {
  const rules = rawCorsRules(configuration).map(rule => ({
    allowed_origins: strings(rule.AllowedOrigins),
    allowed_methods: strings(rule.AllowedMethods),
    allowed_headers: strings(rule.AllowedHeaders),
    expose_headers: strings(rule.ExposeHeaders),
    max_age_seconds: typeof rule.MaxAgeSeconds === "number" ? rule.MaxAgeSeconds : null,
  }));
  const enabled = origin ? rules.some(rule => {
    const methods = rule.allowed_methods.map(method => method.toUpperCase());
    const allowsContentType = rule.allowed_headers.some(header => {
      const value = header.toLowerCase();
      return value === "content-type" || (value.endsWith("*") && "content-type".startsWith(value.slice(0, -1)));
    });
    return (rule.allowed_origins.includes(origin) || rule.allowed_origins.includes("*"))
      && ["GET", "PUT", "POST", "HEAD"].every(method => methods.includes(method))
      && allowsContentType
      && rule.expose_headers.some(header => ["etag", "*"].includes(header.trim().toLowerCase()));
  }) : rules.length > 0;
  return { enabled, rules };
}

export function enableDemoBrowserCors(configuration: unknown, origin = location.origin) {
  const rules = rawCorsRules(configuration);
  return { rules: demoBrowserCorsStatus(configuration, origin).enabled ? rules : [...rules, demoBrowserCorsRule(origin)] };
}
