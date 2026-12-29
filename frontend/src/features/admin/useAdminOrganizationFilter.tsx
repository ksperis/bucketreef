/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { listOrganizations, type OrganizationSummary } from "../../api/organizations";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import UiSelect from "../../components/ui/UiSelect";
import { useAdminI18n } from "./adminI18n";

/** Organization filter prepared for an Admin list toolbar and active-filters summary. */
export type AdminOrganizationListFilter = {
  /** Compact select rendered in the list toolbar filters slot. */
  control: ReactNode;
  /** True when an organization filter is applied. */
  active: boolean;
  /** Active-filters chip label, for example "Organization: Acme". Lists without an
   *  active-filters summary ignore it. */
  chipLabel?: ReactNode;
  /** Removes the organization filter from the URL. */
  onClear: () => void;
};

export default function useAdminOrganizationFilter(resetPage: () => void) {
  const { text } = useAdminI18n();
  const { generalSettings } = useGeneralSettings();
  const [params, setParams] = useSearchParams();
  const id = Number(params.get("organization_id"));
  const organizationId = Number.isSafeInteger(id) && id > 0 ? id : undefined;
  const enabled = generalSettings.organizations_enabled || organizationId !== undefined;
  const [organizations, setOrganizations] = useState<OrganizationSummary[]>([]);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    void listOrganizations().then((items) => {
      if (active) setOrganizations(items);
    }).catch(() => {
      if (active) setOrganizations([]);
    });
    return () => { active = false; };
  }, [enabled]);

  const applySelection = useCallback((value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set("organization_id", value);
    else next.delete("organization_id");
    resetPage();
    setParams(next);
  }, [params, resetPage, setParams]);

  const clear = useCallback(() => {
    if (organizationId === undefined) return;
    applySelection("");
  }, [applySelection, organizationId]);

  const options = organizations.map((org) => <option value={org.id} key={org.id}>{org.name}</option>);
  const control = organizationId !== undefined || (enabled && organizations.length > 0) ? (
    <UiSelect size="compact" label={text("Organization")} value={organizationId ?? ""} onChange={(event) => {
      applySelection(event.target.value);
    }}>
      <option value="">{text("All organizations")}</option>
      {organizationId !== undefined && !organizations.some((org) => org.id === organizationId) &&
        <option value={organizationId}>#{organizationId}</option>}
      {options}
    </UiSelect>
  ) : null;

  const listFilter: AdminOrganizationListFilter | undefined = control ? {
    control,
    active: organizationId !== undefined,
    chipLabel: organizationId !== undefined
      ? text("Organization: {name}", {
        name: organizations.find((org) => org.id === organizationId)?.name ?? `#${organizationId}`,
      })
      : undefined,
    onClear: clear,
  } : undefined;

  return { organizationId, listFilter };
}
