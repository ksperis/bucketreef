/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ReactNode } from "react";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import AdminAssociationAdvancedSettings from "./AdminAssociationAdvancedSettings";
import type { AdminRgwUserAccessAssociationsState } from "./AdminRgwUserAccessAssociationsPanel";
import type { AdminUnifiedAssociationRow } from "./AdminUnifiedAssociations";
import type { AdminRgwUserAccessLink } from "./adminRgwUserAccessAssociationModel";
import { RgwUserBrowserAccess, RgwUserManagerAccess } from "../shared/RgwUserWorkspaceAccess";

type Presentation = {
  keyPrefix: string;
  typeLabel: string;
  removeLabel: string;
  fallbackLabel: (id: number) => string;
  renderResource?: (id: number, label: string) => ReactNode;
};

export function buildRgwUserAssociationRows<TLink extends AdminRgwUserAccessLink>(
  state: Pick<AdminRgwUserAccessAssociationsState<TLink>, "selected" | "setSelected" | "adapter" | "labelById">,
  { keyPrefix, typeLabel, removeLabel, fallbackLabel, renderResource }: Presentation,
): AdminUnifiedAssociationRow[] {
  return state.selected.map((entry) => {
    const id = state.adapter.getId(entry);
    const label = state.labelById.get(id) ?? fallbackLabel(id);
    const update = (grant: Partial<AdminRgwUserAccessLink>) => state.setSelected((current) =>
      current.map((item) => state.adapter.getId(item) === id ? { ...item, ...grant } : item));
    return {
      key: `${keyPrefix}-${id}`,
      resource: renderResource ? renderResource(id, label) : label,
      type: typeLabel,
      manager: <RgwUserManagerAccess label={label} grant={entry} update={update} />,
      browser: <RgwUserBrowserAccess label={label} grant={entry} update={update} />,
      actions: (
        <ListActions>
          <AdminAssociationAdvancedSettings
            targetLabel={label}
            associationKind="rgw_user"
            disabled={!entry.manager_access}
            allowManagerBrowserDataAccess={Boolean(entry.allow_manager_browser_data_access)}
            onApply={(allowed) => update({ allow_manager_browser_data_access: allowed })}
          />
          <ListActionButton
            type="button"
            variant="danger"
            onClick={() => state.setSelected((current) => current.filter((item) => state.adapter.getId(item) !== id))}
          >
            {removeLabel}
          </ListActionButton>
        </ListActions>
      ),
    };
  });
}
