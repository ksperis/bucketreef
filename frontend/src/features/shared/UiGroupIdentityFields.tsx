/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ReactNode } from "react";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiInput from "../../components/ui/UiInput";
import UiTextarea from "../../components/ui/UiTextarea";
import { useGroupsI18n } from "../admin/groupsMessage";

type Props = {
  name: string;
  description: string;
  onNameChange: (name: string) => void;
  onDescriptionChange: (description: string) => void;
  nameId?: string;
  nameError?: string;
  nameDisabled?: boolean;
  nameLabel?: string;
  maxNameLength?: number;
  maxDescriptionLength?: number;
  children?: ReactNode;
};

export default function UiGroupIdentityFields({
  name, description, onNameChange, onDescriptionChange,
  nameId, nameError, nameDisabled, nameLabel, maxNameLength, maxDescriptionLength, children,
}: Props) {
  const { text } = useGroupsI18n();
  return (
    <SettingsSection title={text("identity")} presentation="compact">
      <div className="settings-fields">
        <UiInput id={nameId} label={nameLabel ?? text("name")} required disabled={nameDisabled}
          value={name} placeholder={text("namePlaceholder")} error={nameError} maxLength={maxNameLength}
          onChange={(event) => onNameChange(event.target.value)} />
        <UiTextarea label={text("description")} rows={3} value={description}
          placeholder={text("descriptionPlaceholder")} maxLength={maxDescriptionLength}
          onChange={(event) => onDescriptionChange(event.target.value)} />
        {children}
      </div>
    </SettingsSection>
  );
}
