/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useState } from "react";
import { Link } from "react-router-dom";
import {
  allocationResourcePath, listOrganizationGroupGrants, listOrganizationMemberGrants, organizationPath,
  setOrganizationResourceGrant,
  type DelegatedOrganization, type NativeResourceKind, type OrganizationMemberGrant,
  type OrganizationResourceGrant, type PrincipalKind,
} from "../../api/organizations";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiSelect from "../../components/ui/UiSelect";
import { uiMutedTextClass } from "../../components/ui/styles";
import { WorkflowSection } from "../../components/WorkflowPage";
import { organizationGroupEditorPath } from "../../navigation/workspacePages";
import { useAdminI18n } from "../admin/adminI18n";
import { BROWSER_ACCESS_LABELS } from "../shared/browserAccessLabels";
import { useOrganizationWorkspace } from "./OrganizationContext";
import OrganizationGrantFields from "./OrganizationGrantFields";
import useOrganizationRead from "./useOrganizationRead";

type PrincipalGrant = OrganizationResourceGrant & Partial<Pick<OrganizationMemberGrant,
  "granted_via" | "group_id" | "group_name">>;

const resourceKey = (kind: NativeResourceKind, id: number) => `${kind}:${id}`;

type Props = {
  organization: DelegatedOrganization;
  principalKind: PrincipalKind;
  principalId: number;
  allowGrant: boolean;
};

export default function OrganizationPrincipalGrants({ organization, principalKind, principalId, allowGrant }: Props) {
  const { text, locale } = useAdminI18n();
  const { revision, busy, perform } = useOrganizationWorkspace();
  const [selection, setSelection] = useState("");
  const [mutationError, setMutationError] = useState<string | null>(null);
  const organizationId = organization.id;
  const load = useCallback((signal: AbortSignal): Promise<PrincipalGrant[]> => (
    principalKind === "user" ? listOrganizationMemberGrants(organizationId, principalId, signal)
      : listOrganizationGroupGrants(organizationId, principalId, signal)
  ), [organizationId, principalKind, principalId]);
  const { data: grants, error, retry } = useOrganizationRead(load, text("Could not load workspace grants."), revision);
  if (error) return <UiInlineMessage tone="error" role="alert">{error}{" "}
    <UiButton variant="secondary" onClick={retry}>{text("Retry")}</UiButton>
  </UiInlineMessage>;
  if (!grants) return <p role="status">{text("Loading…")}</p>;

  const resources = organization.allocations.flatMap((allocation) => allocation.resources.map((resource) => ({
    resource, allocation,
  })));
  const allocated = new Map(resources.map(({ resource, allocation }) => [
    resourceKey(resource.kind, resource.id), { resource, allocation },
  ]));
  const direct = new Map(grants.filter((grant) => grant.granted_via !== "group").map((grant) => [
    resourceKey(grant.resource_kind, grant.resource_id), grant,
  ]));
  const selected = allocated.get(selection);
  const existing = direct.get(selection);
  const available = resources.filter(({ resource }) => !direct.has(resourceKey(resource.kind, resource.id)));
  const select = (key: string) => {
    setSelection(key);
    setMutationError(null);
  };
  const resourceType = (kind: NativeResourceKind) => text(kind === "account" ? "RGW account" : "RGW user");

  return (
    <WorkflowSection title={text(principalKind === "user" ? "Received grants" : "Workspace grants")}>
      {grants.length === 0 && <p>{text("No workspace grants")}</p>}
      {grants.length > 0 && <ul className="space-y-2">
        {grants.map((grant) => {
          const key = resourceKey(grant.resource_kind, grant.resource_id);
          const target = allocated.get(key);
          const inherited = grant.granted_via === "group";
          const labels = [
            grant.manager_role && text("Account administrator"),
            grant.manager_access && !grant.manager_role && text("Manager"),
            grant.portal_role && text(grant.portal_role === "portal_manager" ? "Portal manager" : "Portal user"),
            grant.browser_mode && BROWSER_ACCESS_LABELS[grant.browser_mode][locale],
          ].filter(Boolean);
          return (
            <li key={`${key}:${grant.group_id ?? "direct"}`} className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <strong>{grant.resource_name}</strong> · {resourceType(grant.resource_kind)}
                {target && ` · ${target.allocation.storage_endpoint_name}`}
                <p className={uiMutedTextClass}>
                  {labels.join(" · ")}
                  {labels.length > 0 && " · "}
                  {inherited && grant.group_id != null
                    ? <Link className="underline" to={organizationGroupEditorPath(organizationId, grant.group_id, true)}>
                        {text("Via {group}", { group: grant.group_name ?? "" })}
                      </Link>
                    : text("Direct")}
                  {grant.provider_managed && ` · ${text("The provider manages this workspace grant.")}`}
                </p>
              </div>
              {!inherited && !grant.provider_managed && target && (
                <UiButton variant="secondary" size="sm" disabled={busy} onClick={() => select(key)}
                  aria-label={text("Edit grant for {resource}", { resource: grant.resource_name })}>
                  {text("Edit")}
                </UiButton>
              )}
            </li>
          );
        })}
      </ul>}
      {available.length > 0 && allowGrant && (
        <UiSelect label={text("Add workspace grant")} value={existing ? "" : selection}
          disabled={busy} onChange={(event) => select(event.target.value)}>
          <option value="">{text("Select a resource")}</option>
          {available.map(({ resource, allocation }) => (
            <option key={resourceKey(resource.kind, resource.id)} value={resourceKey(resource.kind, resource.id)}>
              {resource.name} · {resourceType(resource.kind)} · {allocation.storage_endpoint_name}
            </option>
          ))}
        </UiSelect>
      )}
      {mutationError && <UiInlineMessage tone="error" role="alert">{mutationError}</UiInlineMessage>}
      {selected && !existing?.provider_managed && (existing || allowGrant) && (
        <WorkflowSection title={selected.resource.name}>
          <OrganizationGrantFields
            key={`${selection}:${JSON.stringify(existing ?? null)}`}
            kind={selected.resource.kind} label={selected.resource.name} existing={existing} disabled={busy} allowGrant={allowGrant}
            save={(payload) => {
              setMutationError(null);
              void perform(async () => {
                const path = allocationResourcePath(
                  `${organizationPath(organizationId)}/allocations/${selected.allocation.id}`,
                  selected.resource.kind, selected.resource.id,
                );
                await setOrganizationResourceGrant(path, principalKind, principalId, payload);
                setSelection("");
              }, setMutationError);
            }}
          />
        </WorkflowSection>
      )}
    </WorkflowSection>
  );
}
