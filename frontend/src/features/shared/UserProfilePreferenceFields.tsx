/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { UiLanguagePreference } from "../../components/language";
import { SettingsItem, SettingsSection, SettingsSwitch } from "../../components/settings/SettingsLayout";
import UiSelect from "../../components/ui/UiSelect";
import type { ProfileText } from "./profileMessages";
import { useSharedI18n } from "./sharedI18n";

export function UserLanguageField({ value, onChange, disabled, text }: {
  value: UiLanguagePreference; onChange: (value: UiLanguagePreference) => void; disabled?: boolean; text: ProfileText;
}) {
  const { text: surfaceText } = useSharedI18n();
  return <SettingsItem compact className="settings-item-select" title={text("language")} action={
    <UiSelect aria-label={text("language")} className="settings-control w-full sm:w-56" value={value}
      disabled={disabled} onChange={event => onChange(event.target.value as UiLanguagePreference)}>
      <option value="auto">{text("browserAuto")}</option><option value="fr">{surfaceText("Français")}</option>
      <option value="en">{surfaceText("English")}</option><option value="de">{surfaceText("Deutsch")}</option><option value="zh">简体中文</option>
    </UiSelect>
  } />;
}

export function UserNotificationFields({ quotaAlerts, quotaWatch, canWatch, onQuotaAlertsChange, onQuotaWatchChange, disabled, text }: {
  quotaAlerts: boolean; quotaWatch: boolean; canWatch: boolean; disabled?: boolean; text: ProfileText;
  onQuotaAlertsChange: (value: boolean) => void; onQuotaWatchChange: (value: boolean) => void;
}) {
  return <SettingsSection presentation="compact" title={text("notifications")} description={text("notificationsHelp")}>
    <SettingsItem compact title={text("quotaAlerts")} action={<SettingsSwitch checked={quotaAlerts} disabled={disabled}
      onChange={onQuotaAlertsChange} ariaLabel={text("quotaAlerts")} />} />
    {canWatch && <SettingsItem compact title={text("quotaWatch")} description={text("quotaWatchHelp")}
      action={<SettingsSwitch checked={quotaWatch} disabled={disabled} onChange={onQuotaWatchChange} ariaLabel={text("quotaWatch")} />} />}
  </SettingsSection>;
}
