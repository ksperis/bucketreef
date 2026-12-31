/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import UiSelect from "../../components/ui/UiSelect";
import { useI18n } from "../../i18n";
import type { AdminSimpleIdAssociationsState } from "./AdminSimpleIdAssociationsPanel";
import BrowserAccessModeSelect from "../shared/BrowserAccessModeSelect";

type Props = { state: AdminSimpleIdAssociationsState; id: number; label: string };
const modes = ["connection"] as const;

function updateIds(ids: number[], id: number, allowed: boolean) {
  const updated = ids.filter((item) => item !== id);
  return allowed ? [...updated, id] : updated;
}

export function connectionAssociationIds(state: AdminSimpleIdAssociationsState) {
  return [...new Set([...state.selected, ...(state.browserSelected ?? [])])];
}

export function removeConnectionAssociation(state: AdminSimpleIdAssociationsState, id: number, showBrowser: boolean) {
  state.setSelected((ids) => updateIds(ids, id, false));
  if (showBrowser) state.setBrowserSelected?.((ids) => updateIds(ids, id, false));
}

export function ConnectionManagerAccess({ state, id, label }: Props) {
  const { t } = useI18n();
  return (
    <UiSelect
      size="compact"
      aria-label={`Manager · ${label}`}
      value={state.selected.includes(id) ? "access" : "none"}
      onChange={(event) => {
        const allowed = event.target.value === "access";
        state.setSelected((ids) => updateIds(ids, id, allowed));
      }}
    >
      <option value="access">{t({ en: "Access", fr: "Accès", de: "Zugriff", zh: "访问" })}</option>
      <option value="none">{t({ en: "No access", fr: "Aucun accès", de: "Kein Zugriff", zh: "无访问权限" })}</option>
    </UiSelect>
  );
}

export function ConnectionBrowserAccess({ state, id, label }: Props) {
  return (
    <BrowserAccessModeSelect
      label={label}
      modes={modes}
      value={state.browserSelected?.includes(id) ? "connection" : null}
      onChange={(mode) => state.setBrowserSelected?.((ids) => updateIds(ids, id, mode !== null))}
    />
  );
}
