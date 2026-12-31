/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useMemo } from "react";
import {
  listDelegatedOrganizationGroups, listDelegatedOrganizationMembers, listOrganizationResourceGrants,
  type NativeResourceKind, type PrincipalKind,
} from "../../api/organizations";
import { useAdminI18n } from "../admin/adminI18n";
import { useOrganizationWorkspace } from "./OrganizationContext";
import OrganizationGrantTable, { type GrantPickerSource, type GrantTarget } from "./OrganizationGrantTable";
import useOrganizationRead from "./useOrganizationRead";

type Props = {
  kind: NativeResourceKind;
  path: string;
  organizationId: number;
  disabled: boolean;
  onDirtyChange: (dirty: boolean) => void;
};

export default function OrganizationResourceGrants({ kind, path, organizationId, disabled, onDirtyChange }: Props) {
  const { text } = useAdminI18n();
  const { revision } = useOrganizationWorkspace();
  const load = useCallback((signal: AbortSignal) => listOrganizationResourceGrants(path, signal), [path]);
  const { data, error, retry } = useOrganizationRead(load, text("Could not load workspace grants."), revision);
  const target = useCallback((principalKind: PrincipalKind, id: number, name: string, canReceive: boolean): GrantTarget => ({
    id, name, canReceive, principalKind, principalId: id,
    typeLabel: text(principalKind === "user" ? "UI User" : "UI Group"), resourceKind: kind, resourcePath: path,
  }), [kind, path, text]);
  const grants = useMemo(() => data?.map((row) => ({
    target: target(row.principal_kind, row.principal_id, row.principal_name, row.can_receive_grants),
    access: row,
  })) ?? null, [data, target]);

  const sources = useMemo((): GrantPickerSource[] => [
    {
      key: "user", title: text("Add UI users"),
      load: async (query) => {
        const page = await listDelegatedOrganizationMembers(organizationId, query);
        return { ...page, items: page.items.map((row) => target("user", row.id, row.name, row.can_receive_grants)) };
      },
    },
    {
      key: "group", title: text("Add UI groups"),
      load: async (query) => {
        const page = await listDelegatedOrganizationGroups(organizationId, query);
        return { ...page, items: page.items.map((row) => target("group", row.id, row.name, true)) };
      },
    },
  ], [organizationId, target, text]);

  const title = text("Workspace grants");
  return (
    <OrganizationGrantTable title={title} targetLabel={text("Principal")} grants={grants} sources={sources}
      disabled={disabled} error={error} retry={retry} onDirtyChange={onDirtyChange} />
  );
}
