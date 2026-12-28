/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { listOrganizations, type OrganizationSummary } from "../../api/organizations";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import UiSelect from "../../components/ui/UiSelect";
import { useAdminI18n } from "./adminI18n";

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

  const options = organizations.map((org) => <option value={org.id} key={org.id}>{org.name}</option>);
  const control = organizationId !== undefined || (enabled && organizations.length > 0) ? (
    <UiSelect size="compact" label={text("Organization")} value={organizationId ?? ""} onChange={(event) => {
      const next = new URLSearchParams(params);
      if (event.target.value) next.set("organization_id", event.target.value);
      else next.delete("organization_id");
      resetPage();
      setParams(next);
    }}>
      <option value="">{text("All organizations")}</option>
      {organizationId !== undefined && !organizations.some((org) => org.id === organizationId) &&
        <option value={organizationId}>#{organizationId}</option>}
      {options}
    </UiSelect>
  ) : null;
  return { organizationId, control };
}
