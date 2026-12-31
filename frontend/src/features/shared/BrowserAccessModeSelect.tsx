/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { AccountBrowserMode, BrowserAccessMode, S3UserBrowserMode } from "../../api/accountAccess";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import UiSelect from "../../components/ui/UiSelect";
import { useI18n } from "../../i18n";
import { BROWSER_ACCESS_LABELS } from "./browserAccessLabels";

export const ACCOUNT_BROWSER_MODES: readonly AccountBrowserMode[] = ["portal", "personal_iam", "account_root"];
export const RGW_USER_BROWSER_MODES: readonly S3UserBrowserMode[] = ["personal_key", "shared_key"];

export function useShowBrowserRights() {
  const { generalSettings } = useGeneralSettings();
  return generalSettings.browser_enabled && generalSettings.browser_root_enabled;
}

export default function BrowserAccessModeSelect<Mode extends BrowserAccessMode>({
  label,
  modes,
  value,
  onChange,
  allowEmpty = true,
  className,
  invalid = false,
  describedBy,
  fieldLabel,
  showExisting = false,
}: {
  label: string;
  modes: readonly Mode[];
  value: Mode | null | undefined;
  onChange: (mode: Mode | null) => void;
  allowEmpty?: boolean;
  className?: string;
  invalid?: boolean;
  describedBy?: string;
  fieldLabel?: string;
  showExisting?: boolean;
}) {
  const { t } = useI18n();
  const { generalSettings } = useGeneralSettings();
  const showRights = useShowBrowserRights();
  if (!showRights && !(showExisting && value)) return null;
  const isShared = (mode: Mode) => mode === "shared_key" || mode === "account_root";
  const sharedEnabled = Boolean(generalSettings.allow_shared_identity_access);
  const availableModes = modes.filter((mode) => sharedEnabled || !isShared(mode) || mode === value);
  return (
    <UiSelect
      size="compact"
      label={fieldLabel}
      fieldClassName="w-full md:min-w-36"
      className={className}
      {...(invalid ? { "aria-invalid": true } : {})}
      {...(describedBy ? { "aria-describedby": describedBy } : {})}
      aria-label={`${t({ en: "Browser access", fr: "Accès Browser", de: "Browser-Zugriff", zh: "Browser 访问" })} · ${label}`}
      value={value ?? ""}
      onChange={(event) => onChange(modes.find((mode) => mode === event.target.value) ?? null)}
    >
      <option value="" disabled={!allowEmpty}>
        {t({ en: "No access", fr: "Aucun accès", de: "Kein Zugriff", zh: "无访问权限" })}
      </option>
      {availableModes.map((mode) => (
        <option key={mode} value={mode} disabled={!sharedEnabled && isShared(mode)}>
          {t(BROWSER_ACCESS_LABELS[mode])}
          {!sharedEnabled && isShared(mode) ? ` (${t({ en: "disabled", fr: "désactivé", de: "deaktiviert", zh: "已禁用" })})` : ""}
        </option>
      ))}
    </UiSelect>
  );
}
