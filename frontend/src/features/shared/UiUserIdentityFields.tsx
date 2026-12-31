/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ReactNode } from "react";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiInput from "../../components/ui/UiInput";
import { useAdminUserI18n } from "../admin/adminUserMessage";

type Field = { value: string; onChange?: (value: string) => void };
type Props = {
  idPrefix: string;
  email: Field & { required?: boolean; error?: string; placeholder?: string };
  fullName: Field & { maxLength?: number; placeholder?: string };
  afterEmail?: ReactNode;
  accountFields?: ReactNode;
  children?: ReactNode;
};

/** Identity fields shared by UI profiles; the caller decides which values can be changed. */
export default function UiUserIdentityFields({ idPrefix, email, fullName, afterEmail, accountFields, children }: Props) {
  const { text } = useAdminUserI18n();
  return (
    <SettingsSection title={text("identity")} presentation="compact">
      <div className="settings-fields">
        <UiInput id={`${idPrefix}-email`} label={text("email")} type="email" autoComplete="off"
          value={email.value} readOnly={!email.onChange} required={email.required}
          error={email.error} placeholder={email.placeholder}
          onChange={(event) => email.onChange?.(event.target.value)} />
        {afterEmail}
        <UiInput label={text("fullName")} value={fullName.value} readOnly={!fullName.onChange}
          maxLength={fullName.maxLength} placeholder={fullName.placeholder}
          onChange={(event) => fullName.onChange?.(event.target.value)} />
        {accountFields}
      </div>
      {children}
    </SettingsSection>
  );
}
