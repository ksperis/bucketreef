/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { SettingsSection } from "../../components/settings/SettingsLayout";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import { QUOTA_SIZE_UNITS, type QuotaSizeUnit } from "../../utils/quotaUnits";
import { useAdminI18n } from "../admin/adminI18n";

type RgwQuotaFieldsProps = {
  storageValue: string;
  storageUnit: QuotaSizeUnit;
  objects?: { value: string; onChange: (value: string) => void };
  disabled: boolean;
  errors?: Record<string, string | undefined>;
  onStorageValueChange: (value: string) => void;
  onStorageUnitChange: (value: QuotaSizeUnit) => void;
};

export default function RgwQuotaFields({
  storageValue,
  storageUnit,
  objects,
  disabled,
  errors = {},
  onStorageValueChange,
  onStorageUnitChange,
}: RgwQuotaFieldsProps) {
  const { text: adminText } = useAdminI18n();
  return (
    <SettingsSection
      presentation="compact"
      title={adminText("Quotas")}
      description={objects ? adminText("Set optional storage and object limits. Leave a value empty to disable that limit.") : undefined}
    >
      <div className="settings-fields sm:grid-cols-2">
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
            placeholder={objects ? adminText("No limit") : undefined}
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
        {objects && <UiInput
          label={adminText("Object quota")}
          name="quota_max_objects"
          error={errors.quota_max_objects}
          type="number"
          min={0}
          step={1}
          value={objects.value}
          disabled={disabled}
          onChange={(event) => objects.onChange(event.target.value)}
          placeholder={adminText("No limit")}
        />}
      </div>
    </SettingsSection>
  );
}
