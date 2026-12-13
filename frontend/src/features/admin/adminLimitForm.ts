/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */

/** Build a partial patch for changed nullable numeric RGW limits. */
export function adminNumericLimitChanges<
  K extends string,
  T extends Record<K, string>,
>(
  draft: T,
  baseline: T,
  fields: readonly K[],
): Partial<Record<K, number | null>> {
  const changes: Partial<Record<K, number | null>> = {};
  for (const field of fields) {
    if (draft[field] === baseline[field]) continue;
    changes[field] = draft[field] === "" ? null : Number(draft[field]);
  }
  return changes;
}
