/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */

export function formatLocalDateTime(value?: string | Date | null, locale?: string): string {
  if (!value) return "-";
  const parsed = value instanceof Date ? value : parseBackendDateTime(value);
  if (!parsed) return typeof value === "string" ? value : "-";
  if (Number.isNaN(parsed.getTime())) return typeof value === "string" ? value : "-";
  return parsed.toLocaleString(locale);
}

type BackendElapsedTime = {
  parsed: Date;
  milliseconds: number;
  minutes: number;
  hours: number;
  days: number;
};

type BackendRelativeTime = {
  parsed: Date;
  unit: "now" | "minutes" | "hours" | "days";
  count: number;
};

export function parseBackendDateTime(value?: string | null): Date | null {
  if (!value) return null;
  const hasTimezone = /(?:Z|[+-]\d{2}:\d{2})$/i.test(value);
  const isDateOnly = /^\d{4}-\d{2}-\d{2}$/.test(value);
  const parsed = new Date(hasTimezone || isDateOnly ? value : `${value}Z`);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

export function backendTimestamp(value?: string | null): number {
  return parseBackendDateTime(value)?.getTime() ?? Number.NaN;
}

export function formatMediumDateTime(value: string | null | undefined, locale: string, fallback = "-"): string {
  const parsed = parseBackendDateTime(value);
  return parsed ? new Intl.DateTimeFormat(locale, { dateStyle: "medium", timeStyle: "short" }).format(parsed) : fallback;
}

export function getBackendElapsedTime(
  value?: string | null,
  now = Date.now(),
): BackendElapsedTime | null {
  const parsed = parseBackendDateTime(value);
  if (!parsed) return null;
  const milliseconds = Math.max(0, now - parsed.getTime());
  const minutes = Math.floor(milliseconds / 60_000);
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  return { parsed, milliseconds, minutes, hours, days };
}

export function getBackendRelativeTime(
  value?: string | null,
  now = Date.now(),
): BackendRelativeTime | null {
  const elapsed = getBackendElapsedTime(value, now);
  if (!elapsed) return null;
  const { parsed, minutes, hours, days } = elapsed;
  if (minutes < 1) return { parsed, unit: "now", count: 0 };
  if (minutes < 60) return { parsed, unit: "minutes", count: minutes };
  if (hours < 24) return { parsed, unit: "hours", count: hours };
  return { parsed, unit: "days", count: days };
}

export function formatDateTimeLocalInput(value?: string | Date | null): string {
  if (!value) return "";
  const parsed = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(parsed.getTime())) return "";
  const pad = (part: number) => String(part).padStart(2, "0");
  return `${parsed.getFullYear()}-${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())}T${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

export function dateTimeLocalInputToIsoString(value: string): string {
  if (!value) return "";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "" : parsed.toISOString();
}
