/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { S3UserAccessGrant } from "../../api/accountAccess";
import UiSelect from "../../components/ui/UiSelect";
import { useI18n } from "../../i18n";
import BrowserAccessModeSelect, { RGW_USER_BROWSER_MODES } from "./BrowserAccessModeSelect";

type Props = {
  label: string;
  grant: S3UserAccessGrant;
  update: (grant: Partial<S3UserAccessGrant>) => void;
};

export function RgwUserManagerAccess({ label, grant, update }: Props) {
  const { t } = useI18n();
  return (
    <UiSelect
      size="compact"
      aria-label={`Manager · ${label}`}
      value={grant.manager_access === false ? "none" : "access"}
      onChange={(event) => {
        const manager_access = event.target.value === "access";
        update({
          manager_access,
          allow_manager_browser_data_access: manager_access && grant.allow_manager_browser_data_access,
        });
      }}
    >
      <option value="access">{t({ en: "Access", fr: "Accès", de: "Zugriff", zh: "访问" })}</option>
      <option value="none" disabled={!grant.browser_mode}>
        {t({ en: "No access", fr: "Aucun accès", de: "Kein Zugriff", zh: "无访问权限" })}
      </option>
    </UiSelect>
  );
}

export function RgwUserBrowserAccess({ label, grant, update }: Props) {
  return (
    <BrowserAccessModeSelect
      label={label}
      modes={RGW_USER_BROWSER_MODES}
      value={grant.browser_mode}
      allowEmpty={grant.manager_access !== false}
      onChange={(browser_mode) => update({ browser_mode })}
    />
  );
}
