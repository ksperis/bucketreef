/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useContext } from "react";
import UiSelect from "../ui/UiSelect";
import { useI18n } from "../../i18n";
import { ListOptionsContext } from "./ListOptionsContext";

type MobileTableSortProps<Field extends string> = {
  options: ReadonlyArray<{ value: Field; label: string }>;
  field: Field;
  direction: "asc" | "desc";
  onFieldChange: (field: Field) => void;
  onDirectionChange: (direction: "asc" | "desc") => void;
  labels?: { sortBy: string; direction: string; ascending: string; descending: string };
};

/** Responsive table cards hide their column headers below 768px. */
export default function MobileTableSort<Field extends string>({
  options, field, direction, onFieldChange, onDirectionChange,
  labels,
}: MobileTableSortProps<Field>) {
  const { t } = useI18n();
  const inOptionsSheet = useContext(ListOptionsContext) !== null;
  const resolvedLabels = labels ?? {
    sortBy: t({ en: "Sort by", fr: "Trier par", de: "Sortieren nach", zh: "排序依据" }),
    direction: t({ en: "Direction", fr: "Ordre", de: "Richtung", zh: "排序方向" }),
    ascending: t({ en: "Ascending", fr: "Croissant", de: "Aufsteigend", zh: "升序" }),
    descending: t({ en: "Descending", fr: "Décroissant", de: "Absteigend", zh: "降序" }),
  };
  return (
    <div className="ui-list-mobile-sort">
      <UiSelect label={resolvedLabels.sortBy} size="compact" value={field} onChange={(event) => onFieldChange(event.target.value as Field)}>
        {options.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
      </UiSelect>
      <UiSelect label={inOptionsSheet ? resolvedLabels.direction : undefined} aria-label={resolvedLabels.direction} size="compact" value={direction} onChange={(event) => onDirectionChange(event.target.value as "asc" | "desc")}>
        <option value="asc">{resolvedLabels.ascending}</option>
        <option value="desc">{resolvedLabels.descending}</option>
      </UiSelect>
    </div>
  );
}
