/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ReactNode } from "react";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiInput from "../../components/ui/UiInput";
import UiTextarea from "../../components/ui/UiTextarea";
import { WorkflowMetadata } from "../../components/WorkflowPage";
import { useAdminI18n } from "../admin/adminI18n";

type EditableField = { value: string; onChange: (value: string) => void };
type Props = {
  kind: "account" | "s3_user";
  help?: string;
  name?: EditableField & { required?: boolean; maxLength?: number };
  email?: { value: string; onChange?: (value: string) => void };
  description: EditableField;
  children?: ReactNode;
};

export default function RgwIdentityDetails({ kind, help, name, email, description, children }: Props) {
  const { text } = useAdminI18n();
  const editEmail = email?.onChange;
  return (
    <SettingsSection title={text(kind === "account" ? "Account details" : "User details")}
      description={help} presentation="compact">
      <div className="settings-fields sm:grid-cols-2">
        {name && <UiInput label={text(kind === "account" ? "Name" : "Display name")} value={name.value}
          required={name.required} maxLength={name.maxLength} onChange={(event) => name.onChange(event.target.value)} />}
        {email && (editEmail
          ? <UiInput label={text("Email")} type="email" value={email.value}
            onChange={(event) => editEmail(event.target.value)} />
          : <WorkflowMetadata items={[{ label: text("Email contact"), value: email.value || text("None") }]} />)}
        <div className="settings-fields sm:col-span-2">
          <UiTextarea label={text("Description")} rows={3} maxLength={2000}
            value={description.value} onChange={(event) => description.onChange(event.target.value)} />
          {children}
        </div>
      </div>
    </SettingsSection>
  );
}
