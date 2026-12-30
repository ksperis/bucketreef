/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */

export const QUOTA_SIZE_UNITS = ["MiB", "GiB", "TiB"] as const;

export type QuotaSizeUnit = (typeof QUOTA_SIZE_UNITS)[number];

export const QUOTA_SIZE_UNIT_BYTES: Record<QuotaSizeUnit, number> = {
  MiB: 1024 ** 2,
  GiB: 1024 ** 3,
  TiB: 1024 ** 4,
};

const QUOTA_UNIT_EXPONENTS: Record<QuotaSizeUnit, bigint> = {
  MiB: 20n,
  GiB: 30n,
  TiB: 40n,
};

/** Largest byte quantity the backend can store (SQL BIGINT). */
export const MAX_QUOTA_BYTES = 2n ** 63n - 1n;

/**
 * Numeric conversion kept for the surfaces whose API contract still carries
 * plain numbers (RGW quota forms, portal quota requests). The organization
 * allocation contract uses the exact decimal-string helpers below instead.
 */
export function quotaSizeBytes(value: string, unit: QuotaSizeUnit): number {
  return Math.trunc(Number(value) * QUOTA_SIZE_UNIT_BYTES[unit]);
}

/**
 * Exact decimal byte string — the canonical API form — for a user-entered
 * quantity. Returns null when the input is not a plain decimal, the result is
 * not positive, or it exceeds the SQL BIGINT bound the backend stores.
 */
export function quotaValueToBytes(value: string, unit: QuotaSizeUnit): string | null {
  const match = /^([0-9]*)(?:\.([0-9]*))?$/.exec(value.trim());
  if (!match || (!match[1] && !match[2])) return null;
  const whole = BigInt(match[1] || "0");
  const fraction = match[2] ?? "";
  const exponent = QUOTA_UNIT_EXPONENTS[unit];
  const scale = 10n ** BigInt(fraction.length);
  const scaled = ((whole * scale + BigInt(fraction || "0")) << exponent) / scale;
  return scaled > 0n && scaled <= MAX_QUOTA_BYTES ? scaled.toString() : null;
}

/** Exact ordering of two decimal byte strings (canonical API form). */
export function compareQuotaBytes(left: string, right: string): number {
  const a = BigInt(left);
  const b = BigInt(right);
  return a < b ? -1 : a > b ? 1 : 0;
}

/** Exact sum of decimal byte strings (canonical API form). */
export function sumQuotaBytes(values: Iterable<string>): string {
  let total = 0n;
  for (const value of values) total += BigInt(value);
  return total.toString();
}

/**
 * Exact finite decimal expansion of a byte quantity expressed in `unit`.
 * Binary units divide powers of ten evenly, so the expansion always terminates
 * and feeding it back through `quotaValueToBytes` reproduces the original byte
 * count exactly. Quota inputs seed with this value to avoid display rounding.
 */
export function quotaBytesToUnitValue(bytes: string, unit: QuotaSizeUnit): string {
  const exponent = QUOTA_UNIT_EXPONENTS[unit];
  const value = BigInt(bytes);
  const whole = value >> exponent;
  const remainder = value & ((1n << exponent) - 1n);
  if (remainder === 0n) return whole.toString();
  const fraction = (remainder * 5n ** exponent).toString()
    .padStart(Number(exponent), "0")
    .replace(/0+$/, "");
  return `${whole}.${fraction}`;
}

export function isQuotaSizeUnit(value: unknown): value is QuotaSizeUnit {
  return QUOTA_SIZE_UNITS.some(unit => unit === value);
}