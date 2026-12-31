/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import { hasAccountAccessRole, type AccountAccessGrant, type S3UserAccessGrant } from "../../api/accountAccess";
import type { DelegatedGrantWrite, NativeResourceKind, OrganizationGrantAccess } from "../../api/organizations";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import UiButton from "../../components/ui/UiButton";
import { useAdminI18n } from "../admin/adminI18n";
import AccountAccessRoleSelectors from "../shared/AccountAccessRoleSelectors";
import { RgwUserBrowserAccess, RgwUserManagerAccess } from "../shared/RgwUserWorkspaceAccess";

type Props = {
  kind: NativeResourceKind;
  label: string;
  existing?: OrganizationGrantAccess;
  disabled: boolean;
  allowGrant: boolean;
  save: (payload: DelegatedGrantWrite) => void;
};

type GrantDraft =
  | { kind: "account"; value: AccountAccessGrant }
  | { kind: "s3_user"; value: S3UserAccessGrant };

export default function OrganizationGrantFields({ kind, label, existing, disabled, allowGrant, save }: Props) {
  const { text } = useAdminI18n();
  const { generalSettings } = useGeneralSettings();
  const [grant, setGrant] = useState<GrantDraft>(() => kind === "account" ? {
    kind,
    value: {
      manager_role: existing?.manager_role ?? null,
      portal_role: existing?.portal_role ?? null,
      browser_mode: existing?.browser_mode === "portal" || existing?.browser_mode === "personal_iam"
        ? existing.browser_mode : null,
      allow_manager_browser_data_access: false,
    },
  } : {
    kind,
    value: {
      manager_access: Boolean(existing?.manager_access),
      browser_mode: existing?.browser_mode === "personal_key" ? existing.browser_mode : null,
      allow_manager_browser_data_access: false,
    },
  });
  if (existing?.provider_managed) return null;

  const hasAccess = grant.kind === "account" ? hasAccountAccessRole(grant.value)
    : grant.value.manager_access || Boolean(grant.value.browser_mode);
  const showManager = generalSettings.manager_enabled
    || (grant.kind === "account" ? grant.value.manager_role !== null : grant.value.manager_access);
  const portalBrowserEnabled = (generalSettings.portal_enabled && generalSettings.browser_portal_enabled)
    || grant.value.browser_mode === "portal";

  return (
    <form className="space-y-3" onSubmit={(event) => {
      event.preventDefault();
      if (disabled || !allowGrant || !hasAccess) return;
      const browser = grant.value.browser_mode;
      save(grant.kind === "account" ? {
        manager_role: grant.value.manager_role,
        portal_role: grant.value.portal_role,
        browser_mode: browser === "portal" || browser === "personal_iam" ? browser : null,
      } : { manager_access: grant.value.manager_access, browser_mode: browser === "personal_key" ? browser : null });
    }}>
      {allowGrant && <fieldset disabled={disabled} className="space-y-3">
        {grant.kind === "account" ? <AccountAccessRoleSelectors label={label} value={grant.value}
          showManager={showManager} showBrowserLabel showExistingBrowser
          browserModes={portalBrowserEnabled ? ["portal", "personal_iam"] : ["personal_iam"]}
          onChange={(value) => setGrant({ kind: "account", value })} /> : (
          <div className="flex flex-wrap items-start gap-3">
            {showManager && <RgwUserManagerAccess label={label} grant={grant.value} fieldLabel={text("Manager")}
              allowEmpty update={(patch) => setGrant({ kind: "s3_user", value: { ...grant.value, ...patch } })} />}
            <RgwUserBrowserAccess label={label} grant={grant.value} fieldLabel={text("Browser mode")}
              modes={["personal_key"]} showExisting allowEmpty
              update={(patch) => setGrant({ kind: "s3_user", value: { ...grant.value, ...patch } })} />
          </div>
        )}
        <UiButton type="submit" disabled={!hasAccess}>{text("Save")}</UiButton>
      </fieldset>}
      {existing && <UiButton variant="secondary" disabled={disabled} onClick={() => save(kind === "account"
        ? { manager_role: null, portal_role: null, browser_mode: null }
        : { manager_access: false, browser_mode: null })}>{text("Remove grant")}</UiButton>}
    </form>
  );
}
