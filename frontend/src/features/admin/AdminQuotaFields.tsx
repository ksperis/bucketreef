/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { WorkflowSection } from "../../components/WorkflowPage";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import { QUOTA_SIZE_UNITS, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "./adminI18n";

type AdminQuotaFieldsProps = {
  storageValue: string;
  storageUnit: QuotaSizeUnit;
  objectValue: string;
  disabled: boolean;
  compact?: boolean;
  errors?: Record<string, string | undefined>;
  onStorageValueChange: (value: string) => void;
  onStorageUnitChange: (value: QuotaSizeUnit) => void;
  onObjectValueChange: (value: string) => void;
};

export default function AdminQuotaFields({
  storageValue,
  storageUnit,
  objectValue,
  disabled,
  compact = false,
  errors = {},
  onStorageValueChange,
  onStorageUnitChange,
  onObjectValueChange,
}: AdminQuotaFieldsProps) {
  const { text: adminText } = useAdminI18n();
  const Section = compact ? SettingsSection : WorkflowSection;
  return (
    <Section
      presentation="compact"
      title={adminText("Quotas")}
      description={adminText("Set optional storage and object limits. Leave a value empty to disable that limit.")}
    >
      <div className={compact ? "settings-fields sm:grid-cols-2" : "grid gap-4 md:grid-cols-2"}>
        <div className="grid grid-cols-[minmax(0,1fr)_6rem] items-start gap-2">
          <UiInput
            label={adminText("Storage quota")}
            name="quota_max_size_value"
            error={errors.quota_max_size_value}
            type="number"
            min={0}
            step="any"
            value={storageValue}
            disabled={disabled}
            onChange={(event) => onStorageValueChange(event.target.value)}
            placeholder={adminText("No limit")}
          />
          <UiSelect
            label={adminText("Unit")}
            aria-label={adminText("Storage quota unit")}
            value={storageUnit}
            disabled={disabled}
            onChange={(event) => onStorageUnitChange(event.target.value as QuotaSizeUnit)}
          >
            {QUOTA_SIZE_UNITS.map((unit) => (
              <option key={unit} value={unit}>{unit}</option>
            ))}
          </UiSelect>
        </div>
        <UiInput
          label={adminText("Object quota")}
          name="quota_max_objects"
          error={errors.quota_max_objects}
          type="number"
          min={0}
          step={1}
          value={objectValue}
          disabled={disabled}
          onChange={(event) => onObjectValueChange(event.target.value)}
          placeholder={adminText("No limit")}
        />
      </div>
    </Section>
  );
}
