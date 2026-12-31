/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import type { DelegatedGrantWrite, NativeResourceKind, OrganizationGrantAccess } from "../../api/organizations";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import UiButton from "../../components/ui/UiButton";
import UiCheckboxField from "../../components/ui/UiCheckboxField";
import UiSelect from "../../components/ui/UiSelect";
import { useAdminI18n } from "../admin/adminI18n";

type Props = {
  kind: NativeResourceKind;
  existing?: OrganizationGrantAccess;
  disabled: boolean;
  allowGrant: boolean;
  save: (payload: DelegatedGrantWrite) => void;
};

export default function OrganizationGrantFields({ kind, existing, disabled, allowGrant, save }: Props) {
  const { text } = useAdminI18n();
  const { generalSettings } = useGeneralSettings();
  const [manager, setManager] = useState(Boolean(existing?.manager_access || existing?.manager_role));
  const [portal, setPortal] = useState<NonNullable<OrganizationGrantAccess["portal_role"]> | "">(existing?.portal_role ?? "");
  const [browser, setBrowser] = useState(existing?.browser_mode ?? "");
  const account = kind === "account";
  const browserEnabled = generalSettings.browser_enabled && generalSettings.browser_root_enabled;
  const portalBrowserEnabled = generalSettings.portal_enabled && generalSettings.browser_portal_enabled;
  return (
    <form className="space-y-3" onSubmit={(event) => {
      event.preventDefault();
      if (disabled || !allowGrant) return;
      save(account ? {
        manager_role: manager ? "account_administrator" : null,
        portal_role: portal || null,
        browser_mode: browser === "portal" || browser === "personal_iam" ? browser : null,
      } : { manager_access: manager, browser_mode: browser === "personal_key" ? browser : null });
    }}>
      {allowGrant && <fieldset disabled={disabled} className="space-y-3">
        {(generalSettings.manager_enabled || manager) && <UiCheckboxField checked={manager}
          onChange={(event) => setManager(event.target.checked)}>{text("Manager")}</UiCheckboxField>}
        {account && (generalSettings.portal_enabled || portal) && <UiSelect label={text("Portal role")} value={portal}
          onChange={(event) => setPortal(event.target.value as typeof portal)}>
          <option value="">{text("None")}</option>
          <option value="portal_user">{text("Portal user")}</option>
          <option value="portal_manager">{text("Portal manager")}</option>
        </UiSelect>}
        {(browserEnabled || browser) && <UiSelect label={text("Browser mode")} value={browser}
          onChange={(event) => setBrowser(event.target.value as typeof browser)}>
          <option value="">{text("None")}</option>
          {account
            ? <>
              {(portalBrowserEnabled || browser === "portal") && <option value="portal">{text("Portal")}</option>}
              <option value="personal_iam">{text("Personal IAM")}</option>
            </>
            : <option value="personal_key">{text("Personal key")}</option>}
        </UiSelect>}
        <UiButton type="submit">{text("Save")}</UiButton>
      </fieldset>}
      {existing && <UiButton variant="secondary" disabled={disabled} onClick={() => save(account
        ? { manager_role: null, portal_role: null, browser_mode: null }
        : { manager_access: false, browser_mode: null })}>{text("Remove grant")}</UiButton>}
    </form>
  );
}
