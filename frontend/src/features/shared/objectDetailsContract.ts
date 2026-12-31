/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
export type ObjectDetailsTabId =
  | "preview"
  | "details"
  | "versions"
  | "properties"
  | "protection"
  | "archive";

export type StorageSpaceObjectDetailsView =
  | "preview"
  | "history"
  | "sharing"
  | "details";

/**
 * Outcome a file action delegates to the details drawer hosts: the successes
 * that close the drawer and must be announced at list level. Recoverable
 * failures stay with the drawer — inside the confirmation for deletion and
 * restoration, next to the download action for downloads — and are never
 * propagated to the hosts.
 */
export type StorageSpaceObjectActionOutcome = {
  action: "delete" | "restore";
  message: string;
};

export function resolveStorageSpaceObjectDetailsView({
  initialTab,
  intent,
  isDeleted,
}: {
  initialTab?: ObjectDetailsTabId;
  intent?: "create-public-link";
  isDeleted?: boolean;
}): StorageSpaceObjectDetailsView {
  if (isDeleted || initialTab === "versions") return "history";
  if (intent === "create-public-link") return "sharing";
  if (initialTab === "details" || initialTab === "properties") return "details";
  return "preview";
}
