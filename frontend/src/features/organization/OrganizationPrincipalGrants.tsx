/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useMemo } from "react";
import {
  allocationResourcePath, listOrganizationGroupGrants, listOrganizationMemberGrants, organizationPath,
  type DelegatedOrganization, type NativeResourceKind, type OrganizationMemberGrant,
  type OrganizationResourceGrant, type PrincipalKind,
} from "../../api/organizations";
import { organizationGroupEditorPath } from "../../navigation/workspacePages";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationWorkspace } from "./OrganizationContext";
import OrganizationGrantTable, { type GrantEntry, type GrantPickerSource, type GrantTarget } from "./OrganizationGrantTable";
import useOrganizationRead from "./useOrganizationRead";

type PrincipalGrant = OrganizationResourceGrant & Partial<Pick<OrganizationMemberGrant,
  "granted_via" | "group_id" | "group_name">>;

const resourceKey = (kind: NativeResourceKind, id: number) => `${kind}:${id}`;

type Props = {
  organization: DelegatedOrganization;
  principalKind: PrincipalKind;
  principalId: number;
  allowGrant: boolean;
  onDirtyChange: (dirty: boolean) => void;
};

export default function OrganizationPrincipalGrants({
  organization, principalKind, principalId, allowGrant, onDirtyChange,
}: Props) {
  const { text } = useAdminI18n();
  const { revision } = useOrganizationWorkspace();
  const organizationId = organization.id;
  const load = useCallback((signal: AbortSignal): Promise<PrincipalGrant[]> => (
    principalKind === "user" ? listOrganizationMemberGrants(organizationId, principalId, signal)
      : listOrganizationGroupGrants(organizationId, principalId, signal)
  ), [organizationId, principalKind, principalId]);
  const { data, error, retry } = useOrganizationRead(load, text("Could not load workspace grants."), revision);

  const allocated = useMemo(() => new Map(organization.allocations.flatMap((allocation) =>
    allocation.resources.map((resource): [string, GrantTarget] => [
      resourceKey(resource.kind, resource.id),
      {
        id: resource.id, name: resource.name, detail: allocation.storage_endpoint_name,
        typeLabel: text(resource.kind === "account" ? "RGW account" : "RGW user"),
        resourceKind: resource.kind,
        resourcePath: allocationResourcePath(
          `${organizationPath(organizationId)}/allocations/${allocation.id}`, resource.kind, resource.id,
        ),
        principalKind, principalId, canReceive: allowGrant,
      },
    ]),
  )), [organization.allocations, organizationId, principalKind, principalId, allowGrant, text]);

  const grants = useMemo(() => data?.map((row): GrantEntry => ({
    target: allocated.get(resourceKey(row.resource_kind, row.resource_id)) ?? {
      id: row.resource_id, name: row.resource_name,
      typeLabel: text(row.resource_kind === "account" ? "RGW account" : "RGW user"),
      resourceKind: row.resource_kind, resourcePath: null,
      principalKind, principalId, canReceive: allowGrant,
    },
    access: row,
    viaGroup: row.granted_via === "group" && row.group_id != null ? {
      name: row.group_name ?? "",
      path: organizationGroupEditorPath(organizationId, row.group_id, true),
    } : undefined,
  })) ?? null, [allocated, data, text, principalKind, principalId, allowGrant, organizationId]);

  const sources = useMemo((): GrantPickerSource[] => {
    const direct = new Set(data?.filter((row) => row.granted_via !== "group")
      .map((row) => resourceKey(row.resource_kind, row.resource_id)));
    return (["account", "s3_user"] as const).map((kind) => {
      const options = [...allocated.values()].filter((target) => target.resourceKind === kind);
      let unavailable: string | undefined;
      if (!allowGrant) {
        unavailable = text("Only active UI users can receive delegated workspace access.");
      } else if (!options.length) {
        unavailable = text(kind === "account" ? "No RGW accounts are allocated." : "No RGW users are allocated.");
      } else if (data && options.every(({ id }) => direct.has(resourceKey(kind, id)))) {
        unavailable = text(kind === "account"
          ? "Every allocated RGW account already has a direct grant."
          : "Every allocated RGW user already has a direct grant.");
      }
      return { key: kind, title: text(kind === "account" ? "Add RGW Accounts" : "Add RGW Users"), options, unavailable };
    });
  }, [allocated, allowGrant, data, text]);

  const title = text(principalKind === "user" ? "Received grants" : "Workspace grants");
  return (
    <OrganizationGrantTable title={title} targetLabel={text("Resource")} grants={grants} sources={sources}
      error={error} retry={retry} onDirtyChange={onDirtyChange} />
  );
}
