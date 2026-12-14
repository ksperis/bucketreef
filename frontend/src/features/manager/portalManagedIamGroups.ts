/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */

// Membership responses expose group names, and the backend reserves these exact names.
// Keep this presentation helper aligned with PORTAL_MANAGED_IAM_GROUP_NAMES.
// The backend independently enforces all mutation restrictions.
export function isPortalManagedIamGroup(name: string): boolean {
  return name === "bkr-portal-manager" || name === "bkr-portal-user";
}
