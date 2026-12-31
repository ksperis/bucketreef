import type { ReactNode } from "react";
import {
  MANAGER_ACCOUNT_ROLE_OPTIONS,
  PORTAL_ACCOUNT_ROLE_OPTIONS,
  hasAccountAccessRole,
  parseManagerAccountRole,
  parsePortalAccountRole,
  type AccountAccessGrant,
  type AccountBrowserMode,
} from "../../api/accountAccess";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import UiSelect from "../../components/ui/UiSelect";
import BrowserAccessModeSelect, { ACCOUNT_BROWSER_MODES } from "./BrowserAccessModeSelect";
import { useAdminI18n } from "../admin/adminI18n";

const privilegedAccessClass =
  "border-amber-300 bg-amber-50 font-semibold text-amber-900 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-100";
const standardAccessClass =
  "border-sky-300 bg-sky-50 font-semibold text-sky-900 dark:border-sky-800 dark:bg-sky-950/60 dark:text-sky-100";
const rootAccessClass =
  "border-red-300 bg-red-50 font-semibold text-red-900 dark:border-red-800 dark:bg-red-950/60 dark:text-red-100";

type AccountRoleSelectProps = {
  value: AccountAccessGrant;
  onChange: (value: AccountAccessGrant) => void;
  label: string;
  showLabel?: boolean;
  fieldClassName?: string;
  invalid?: boolean;
  describedBy?: string;
};

function copyAccountAccessGrant(value: AccountAccessGrant): AccountAccessGrant {
  return {
    manager_role: value.manager_role,
    portal_role: value.portal_role,
    allow_manager_browser_data_access: value.allow_manager_browser_data_access,
    ...(value.browser_mode === undefined ? {} : { browser_mode: value.browser_mode }),
  };
}

type ManagerAccountRoleSelectProps = AccountRoleSelectProps & {
  error?: ReactNode;
};

export function ManagerAccountRoleSelect({
  value,
  onChange,
  label,
  showLabel = true,
  fieldClassName = "w-52",
  invalid = false,
  describedBy,
  error,
}: ManagerAccountRoleSelectProps) {
  const { text } = useAdminI18n();
  return (
    <UiSelect
      label={showLabel ? "Manager" : undefined}
      error={error}
      aria-label={`Manager role for ${label}`}
      {...(invalid ? { "aria-invalid": true } : {})}
      {...(describedBy ? { "aria-describedby": describedBy } : {})}
      size="compact"
      fieldClassName={fieldClassName}
      className={value.manager_role ? privilegedAccessClass : undefined}
      value={value.manager_role ?? ""}
      onChange={(event) => {
        const managerRole = parseManagerAccountRole(event.target.value);
        onChange({
          ...copyAccountAccessGrant(value),
          manager_role: managerRole,
          allow_manager_browser_data_access:
            managerRole === null ? false : value.allow_manager_browser_data_access,
        });
      }}
    >
      {MANAGER_ACCOUNT_ROLE_OPTIONS.map((option) => (
        <option key={option.value || "none"} value={option.value}>
          {option.value === "" ? text("No Manager access") : text("Account administrator")}
        </option>
      ))}
    </UiSelect>
  );
}

type PortalAccountRoleSelectProps = AccountRoleSelectProps;

export function PortalAccountRoleSelect({
  value,
  onChange,
  label,
  showLabel = true,
  fieldClassName = "w-44",
  invalid = false,
  describedBy,
}: PortalAccountRoleSelectProps) {
  const { text } = useAdminI18n();
  const { generalSettings } = useGeneralSettings();
  const portalEnabled = generalSettings.portal_enabled;
  if (!portalEnabled && !value.portal_role) return null;
  const options = PORTAL_ACCOUNT_ROLE_OPTIONS.filter(
    (option) => portalEnabled || option.value !== "portal_manager" || value.portal_role === "portal_manager",
  );
  return (
    <UiSelect
      label={showLabel ? "Portal" : undefined}
      aria-label={`Portal role for ${label}`}
      {...(invalid ? { "aria-invalid": true } : {})}
      {...(describedBy ? { "aria-describedby": describedBy } : {})}
      size="compact"
      fieldClassName={fieldClassName}
      className={value.portal_role === "portal_manager" ? privilegedAccessClass : value.portal_role === "portal_user" ? standardAccessClass : undefined}
      value={value.portal_role ?? ""}
      onChange={(event) =>
        onChange({
          ...copyAccountAccessGrant(value),
          portal_role: parsePortalAccountRole(event.target.value),
        })
      }
    >
      {options.map((option) => (
        <option key={option.value || "none"} value={option.value}>
          {option.value === ""
            ? text("No Portal access")
            : option.value === "portal_manager"
              ? text("Portal manager")
              : text("Portal user")}
        </option>
      ))}
    </UiSelect>
  );
}

type AccountAccessRoleValidationMessageProps = {
  id: string;
  value: AccountAccessGrant;
};

export function AccountAccessRoleValidationMessage({
  id,
  value,
}: AccountAccessRoleValidationMessageProps) {
  const { text } = useAdminI18n();
  if (hasAccountAccessRole(value)) return null;

  return (
    <p id={id} role="alert" className="mt-1 max-w-56 ui-caption font-semibold text-rose-600 dark:text-rose-300">
      {text("Choose at least one role for this association.")}
    </p>
  );
}

type AccountAccessRoleSelectorsProps = {
  value: AccountAccessGrant;
  onChange: (value: AccountAccessGrant) => void;
  label: string;
  showValidation?: boolean;
  showManager?: boolean;
  browserModes?: readonly AccountBrowserMode[];
  showBrowserLabel?: boolean;
  showExistingBrowser?: boolean;
};

export function BrowserAccountRoleSelect({
  value,
  onChange,
  label,
  invalid,
  describedBy,
  modes = ACCOUNT_BROWSER_MODES,
  fieldLabel,
  showExisting,
}: Pick<AccountRoleSelectProps, "value" | "onChange" | "label" | "invalid" | "describedBy"> & {
  modes?: readonly AccountBrowserMode[];
  fieldLabel?: string;
  showExisting?: boolean;
}) {
  return (
    <BrowserAccessModeSelect
      label={label}
      modes={modes}
      invalid={invalid}
      describedBy={describedBy}
      fieldLabel={fieldLabel}
      showExisting={showExisting}
      value={value.browser_mode}
      className={value.browser_mode === "account_root" ? rootAccessClass : value.browser_mode ? standardAccessClass : undefined}
      onChange={(browser_mode) => onChange({ ...copyAccountAccessGrant(value), browser_mode })}
    />
  );
}

export default function AccountAccessRoleSelectors({
  value,
  onChange,
  label,
  showValidation = false,
  showManager = true,
  browserModes,
  showBrowserLabel = false,
  showExistingBrowser = false,
}: AccountAccessRoleSelectorsProps) {
  const { text } = useAdminI18n();
  const missingRole = showValidation && !hasAccountAccessRole(value);

  return (
    <div className="flex flex-wrap items-start gap-3">
      {showManager && <ManagerAccountRoleSelect
        label={label}
        value={value}
        onChange={onChange}
        error={missingRole ? text("Choose at least one role for this association.") : undefined}
      />}
      <PortalAccountRoleSelect
        label={label}
        value={value}
        onChange={onChange}
      />
      <BrowserAccountRoleSelect label={label} value={value} onChange={onChange} modes={browserModes}
        fieldLabel={showBrowserLabel ? text("Browser mode") : undefined} showExisting={showExistingBrowser} />
    </div>
  );
}
