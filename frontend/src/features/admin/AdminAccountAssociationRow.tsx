/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type { ReactNode } from "react";
import { hasAccountAccessRole, type AccountAccessGrant } from "../../api/accountAccess";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import {
  AccountAccessRoleValidationMessage,
  BrowserAccountRoleSelect,
  ManagerAccountRoleSelect,
  PortalAccountRoleSelect,
} from "../shared/AccountAccessRoleSelectors";
import AdminAssociationAdvancedSettings from "./AdminAssociationAdvancedSettings";
import type { AdminUnifiedAssociationRow } from "./AdminUnifiedAssociations";

type Options = {
  key: string;
  label: string;
  resource: ReactNode;
  typeLabel: string;
  errorId: string;
  grant: AccountAccessGrant;
  update: (grant: Partial<AccountAccessGrant>) => void;
  remove: () => void;
  removeLabel: string;
  showManagerRole?: boolean;
  showPortalRole?: boolean;
  disabled?: boolean;
  onAdvancedDirtyChange?: (dirty: boolean) => void;
};

export function buildAccountAssociationRow({
  key, label, resource, typeLabel, errorId, grant, update, remove, removeLabel,
  showManagerRole = true, showPortalRole = true, disabled, onAdvancedDirtyChange,
}: Options): AdminUnifiedAssociationRow {
  const invalid = !hasAccountAccessRole(grant);
  const selectorProps = {
    label,
    value: grant,
    onChange: update,
    invalid,
    describedBy: invalid ? errorId : undefined,
  };

  return {
    key,
    resource: <>{resource}<AccountAccessRoleValidationMessage id={errorId} value={grant} /></>,
    type: typeLabel,
    manager: showManagerRole ? (
      <ManagerAccountRoleSelect {...selectorProps} showLabel={false} fieldClassName="w-full md:w-48" />
    ) : null,
    portal: showPortalRole ? (
      <PortalAccountRoleSelect {...selectorProps} showLabel={false} fieldClassName="w-full md:w-44" />
    ) : null,
    browser: <BrowserAccountRoleSelect {...selectorProps} />,
    actions: (
      <ListActions>
        {showManagerRole && grant.manager_role ? (
          <AdminAssociationAdvancedSettings
            targetLabel={label}
            associationKind="account"
            allowManagerBrowserDataAccess={Boolean(grant.allow_manager_browser_data_access)}
            disabled={disabled}
            onDirtyChange={onAdvancedDirtyChange}
            onApply={(allowed) => update({ allow_manager_browser_data_access: allowed })}
          />
        ) : null}
        <ListActionButton type="button" variant="danger" disabled={disabled} onClick={remove}>
          {removeLabel}
        </ListActionButton>
      </ListActions>
    ),
  };
}
