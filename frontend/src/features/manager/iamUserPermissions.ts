/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { IAMUser } from "../../api/managerIamUsers";

export function canManageIamUserPermissions(user: IAMUser): boolean {
  return !user.is_bucketreef_managed || user.management_source === "private_access";
}
