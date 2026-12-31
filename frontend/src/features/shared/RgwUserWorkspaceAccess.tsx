/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { S3UserAccessGrant, S3UserBrowserMode } from "../../api/accountAccess";
import UiSelect from "../../components/ui/UiSelect";
import { useI18n } from "../../i18n";
import BrowserAccessModeSelect, { RGW_USER_BROWSER_MODES } from "./BrowserAccessModeSelect";

type Props = {
  label: string;
  grant: S3UserAccessGrant;
  update: (grant: Partial<S3UserAccessGrant>) => void;
};

export function RgwUserManagerAccess({
  label, grant, update, fieldLabel, allowEmpty = Boolean(grant.browser_mode),
}: Props & { fieldLabel?: string; allowEmpty?: boolean }) {
  const { t } = useI18n();
  return (
    <UiSelect
      size="compact"
      label={fieldLabel}
      aria-label={`Manager · ${label}`}
      value={grant.manager_access ? "access" : "none"}
      onChange={(event) => {
        const manager_access = event.target.value === "access";
        update({
          manager_access,
          allow_manager_browser_data_access: manager_access && grant.allow_manager_browser_data_access,
        });
      }}
    >
      <option value="access">{t({ en: "Access", fr: "Accès", de: "Zugriff", zh: "访问" })}</option>
      <option value="none" disabled={!allowEmpty}>
        {t({ en: "No access", fr: "Aucun accès", de: "Kein Zugriff", zh: "无访问权限" })}
      </option>
    </UiSelect>
  );
}

export function RgwUserBrowserAccess({
  label, grant, update, modes = RGW_USER_BROWSER_MODES, fieldLabel, showExisting, allowEmpty = grant.manager_access,
}: Props & { modes?: readonly S3UserBrowserMode[]; fieldLabel?: string; showExisting?: boolean; allowEmpty?: boolean }) {
  return (
    <BrowserAccessModeSelect
      label={label}
      modes={modes}
      value={grant.browser_mode}
      allowEmpty={allowEmpty}
      fieldLabel={fieldLabel}
      showExisting={showExisting}
      onChange={(browser_mode) => update({ browser_mode })}
    />
  );
}
