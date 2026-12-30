/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback } from "react";
import { interpolateText, translate, useI18n, type I18nMessage } from "../../../i18n";
import { adminMessage } from "../adminI18n";

const m = (en: string, zh: string) => adminMessage(en, zh);

const appSettingsMessage = {
  loadError: m("Unable to load settings.", "无法加载设置。"),
  saveError: m("Unable to save settings.", "无法保存设置。"),
  defaultsError: m("Unable to load default settings.", "无法加载默认设置。"),
  saved: m("Settings saved.", "设置已保存。"),
  scopeError: m("Setting is outside this page's scope.", "此设置不在当前页面的范围内。"),
  fieldConflict: m("Changed on the server. Cancel to load the current value.", "服务器上的值已更改。取消更改可加载当前值。"),
  settingsConflict: m(
    "These settings changed on the server. Cancel to load their current values, or review your changes before trying again.",
    "这些设置在服务器上已更改。请取消更改以加载当前值，或检查你的更改后再重试。",
  ),
  settingsStale: m(
    "Settings changed on the server while saving. Your changes are kept; review them and save again to apply them on the latest settings.",
    "保存时服务器上的设置已更改。你的更改已保留；请检查后再次保存，将其应用到最新的设置。",
  ),
  experimental: m("Experimental", "实验性"),
  disabled: m("Disabled", "已禁用"),
  targetedActivation: m("Targeted activation", "定向启用"),
  enabledByDefault: m("Enabled by default", "默认启用"),
  integerMinimum: m("{label} must be a whole number of at least {min}.", "{label}必须是大于或等于 {min} 的整数。"),
  integerRange: m("{label} must be a whole number between {min} and {max}.", "{label}必须是 {min} 到 {max} 之间的整数。"),
  verifyPasskey: m("Verify with passkey", "使用通行密钥验证"),
  verificationDescription: m(
    "Confirm your identity to continue this sensitive action in the current session.",
    "请确认你的身份，以在当前会话中继续此敏感操作。",
  ),
  cancel: m("Cancel", "取消"),
  close: m("Close", "关闭"),
  verificationCancelled: m(
    "Passkey verification was cancelled or timed out. Please try again.",
    "通行密钥验证已取消或超时，请重试。",
  ),
  verificationFailed: m("Passkey verification failed. Please try again.", "通行密钥验证失败，请重试。"),
} satisfies Record<string, I18nMessage>;

export type AppSettingsMessageKey = keyof typeof appSettingsMessage;
export type AppSettingsText = (key: AppSettingsMessageKey, values?: Record<string, string | number>) => string;

/** Pure utilities retain their English default without reading UI language state. */
export const appSettingsSource: AppSettingsText = (key, values) =>
  interpolateText(translate(appSettingsMessage[key], "en"), values);

export function useAppSettingsI18n() {
  const { locale, t } = useI18n();
  const text: AppSettingsText = useCallback(
    (key, values) => interpolateText(t(appSettingsMessage[key]), values),
    [t],
  );
  return { locale, text };
}
