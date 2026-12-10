/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */

type MobileColumn = {
  id: string;
  mobileDetail?: boolean;
  mobileLayout?: "compact";
};

/** Limit the collapsed row to two metadata columns, preferring short summaries. */
export function compactMobileDetailIds<Column extends MobileColumn>(
  columns: readonly Column[],
  isMetadata: (column: Column) => boolean,
): Set<string> {
  const metadata = columns.filter(isMetadata);
  const eligible = metadata.filter((column) => !column.mobileDetail);
  const summary = new Set([
    ...eligible.filter((column) => column.mobileLayout === "compact"),
    ...eligible.filter((column) => column.mobileLayout !== "compact"),
  ].slice(0, 2).map((column) => column.id));
  return new Set(metadata.filter((column) => !summary.has(column.id)).map((column) => column.id));
}
