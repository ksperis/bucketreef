/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
export function formatBytes(value?: number | string | null, locale?: string): string {
  if (value === undefined || value === null) return "-";
  // Decimal byte strings (the exact API form) become a display number here;
  // any approximation stays at this display boundary.
  const bytes = typeof value === "string" ? Number(value) : value;
  if (!Number.isFinite(bytes)) return "-";
  if (bytes === 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB", "PB"];
  let size = bytes;
  let idx = 0;
  while (size >= 1024 && idx < units.length - 1) {
    size /= 1024;
    idx += 1;
  }
  const decimals = size >= 10 || idx === 0 ? 0 : 1;
  const formatted = locale
    ? size.toLocaleString(locale, { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
    : size.toFixed(decimals);
  return `${formatted} ${units[idx]}`;
}

export function formatBytesAxis(value: number): string {
  if (!Number.isFinite(value) || value === 0) return "0";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = value;
  let idx = 0;
  while (size >= 1024 && idx < units.length - 1) {
    size /= 1024;
    idx += 1;
  }
  const decimals = size >= 10 ? 0 : 1;
  return `${size.toFixed(decimals)} ${units[idx]}`;
}

export function formatNumber(value?: number | null, locale?: string): string {
  if (value === undefined || value === null) return "-";
  return value.toLocaleString(locale);
}

export function formatCompactNumber(value?: number | null): string {
  if (value === undefined || value === null) return "-";
  const absValue = Math.abs(value);
  if (absValue < 1000) {
    return value.toLocaleString();
  }
  if (absValue < 1_000_000) {
    return `${(value / 1000).toFixed(value % 1000 === 0 ? 0 : 1)}k`;
  }
  if (absValue < 1_000_000_000) {
    return `${(value / 1_000_000).toFixed(value % 1_000_000 === 0 ? 0 : 1)}M`;
  }
  return `${(value / 1_000_000_000).toFixed(value % 1_000_000_000 === 0 ? 0 : 1)}B`;
}

export function formatSpacedCompactNumber(value?: number | null): string {
  return formatCompactNumber(value).replace(/([kMB])$/, (_match, unit: string) => ` ${unit.toUpperCase()}`);
}

export function formatPercentage(value?: number | null): string {
  if (value === undefined || value === null || Number.isNaN(value)) return "-";
  return `${value.toFixed(value >= 10 ? 0 : 1)}%`;
}

export function formatCheckMode(mode?: string | null): string {
  return (mode || "http").toUpperCase();
}

export function formatLatency(value?: number | null): string {
  if (value == null) return "-";
  return `${value} ms`;
}
