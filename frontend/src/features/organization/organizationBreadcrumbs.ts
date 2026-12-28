/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback } from "react";
import type { PageBreadcrumb } from "../../components/PageHeader";
import {
  buildWorkspaceBreadcrumbs,
  buildWorkspacePageBreadcrumbs,
  organizationPageContract,
  type OrganizationPageId,
} from "../../navigation/workspacePages";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationWorkspace } from "./OrganizationContext";

export function useOrganizationPageBreadcrumbs() {
  const { text } = useAdminI18n();
  const { organizationId } = useOrganizationWorkspace();
  return useCallback(
    (page: OrganizationPageId, ...trailingBreadcrumbs: PageBreadcrumb[]) =>
      organizationId === null
        ? buildWorkspaceBreadcrumbs("organization")
        : buildWorkspacePageBreadcrumbs(
            "organization",
            organizationPageContract(organizationId, page),
            ...trailingBreadcrumbs,
          ).map((breadcrumb, index) =>
            index < 2 ? { ...breadcrumb, label: text(breadcrumb.label) } : breadcrumb,
          ),
    [organizationId, text],
  );
}