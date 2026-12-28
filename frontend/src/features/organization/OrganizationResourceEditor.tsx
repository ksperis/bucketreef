/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useState } from "react";
import client from "../../api/client";
import type {
  DelegatedOrganization, DelegatedWorkspaceGrant, OrganizationResource, PrincipalKind,
} from "../../api/organizations";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import { SettingsDialog } from "../../components/settings/SettingsControls";
import UiButton from "../../components/ui/UiButton";
import UiCheckboxField from "../../components/ui/UiCheckboxField";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiSelect from "../../components/ui/UiSelect";
import UiTextarea from "../../components/ui/UiTextarea";
import { useAdminI18n } from "../admin/adminI18n";
import type { OrganizationAction } from "../admin/OrganizationFields";

type Props = {
  path: string;
  resource: OrganizationResource;
  organization: DelegatedOrganization;
  busy: boolean;
  perform: OrganizationAction;
};

export default function OrganizationResourceEditor({ path, resource, organization, busy, perform }: Props) {
  const { text } = useAdminI18n();
  const [dialog, setDialog] = useState<"details" | "access" | null>(null);
  const [grants, setGrants] = useState<DelegatedWorkspaceGrant[]>([]);
  const [name, setName] = useState(resource.name);
  const [description, setDescription] = useState(resource.description ?? "");
  const [dialogError, setDialogError] = useState<string | null>(null);
  const runInDialog: OrganizationAction = (mutation) => {
    setDialogError(null);
    return perform(mutation, setDialogError);
  };
  const loadGrants = async () => {
    setGrants((await client.get<DelegatedWorkspaceGrant[]>(`${path}/grants`)).data);
  };
  return (
    <>
      <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => {
        setDialogError(null);
        setName(resource.name);
        setDescription(resource.description ?? "");
        setDialog("details");
      }}>{text("Edit")}</UiButton>
      <UiButton size="sm" variant="secondary" disabled={busy} onClick={() => void perform(async () => {
        await loadGrants();
        setDialogError(null);
        setDialog("access");
      })}>{text("Workspace access")}</UiButton>
      {dialog && <SettingsDialog title={resource.name} onClose={() => setDialog(null)}
        closeLabel={text("Close")} closeDisabled={busy}>
        {dialogError && <UiInlineMessage tone="error">{dialogError}</UiInlineMessage>}
        {dialog === "details" ? <form className="space-y-3" onSubmit={(event) => {
          event.preventDefault();
          void runInDialog(async () => {
            await client.put(path, { name, description: description || null });
            setDialog(null);
          });
        }}>
          <UiInput label={text("Name")} value={name} maxLength={255} required disabled={busy}
            onChange={(event) => setName(event.target.value)} />
          <UiTextarea label={text("Description")} value={description} maxLength={2000} disabled={busy}
            onChange={(event) => setDescription(event.target.value)} />
          <UiButton type="submit" disabled={busy || !name.trim()}>{text("Save")}</UiButton>
        </form> : <GrantEditor account={resource.kind === "account"} path={path} organization={organization}
          grants={grants} onSaved={loadGrants} busy={busy} perform={runInDialog} />}
      </SettingsDialog>}
    </>
  );
}

function GrantEditor({ account, path, organization, grants, onSaved, busy, perform }: {
  account: boolean;
  path: string;
  organization: DelegatedOrganization;
  grants: DelegatedWorkspaceGrant[];
  onSaved: () => Promise<void>;
  busy: boolean;
  perform: OrganizationAction;
}) {
  const { text } = useAdminI18n();
  const { generalSettings } = useGeneralSettings();
  const [kind, setKind] = useState<PrincipalKind>("user");
  const [id, setId] = useState<number | null>(null);
  const principals = kind === "user" ? organization.users : organization.groups;
  const existing = grants.find((grant) => grant.principal_kind === kind && grant.principal_id === id);
  const user = kind === "user" ? organization.users.find((row) => row.id === id) : undefined;
  return (
    <div className="space-y-3">
      <UiSelect label={text("Principal type")} value={kind} disabled={busy} onChange={(event) => {
        setKind(event.target.value as PrincipalKind);
        setId(null);
      }}>
        <option value="user">{text("UI Users")}</option>
        <option value="group">{text("UI Groups")}</option>
      </UiSelect>
      <UiSelect label={text("Principal")} value={id ?? ""} disabled={busy}
        onChange={(event) => setId(Number(event.target.value) || null)}>
        <option value="">{text("Select")}</option>
        {principals.map((row) => <option key={row.id} value={row.id}>{row.name}</option>)}
      </UiSelect>
      {existing?.provider_managed && <p>{text("The provider manages this workspace grant.")}</p>}
      {id !== null && !existing?.provider_managed && <GrantFields
        key={`${kind}:${id}:${JSON.stringify(existing ?? null)}`}
        account={account} existing={existing} disabled={busy} allowGrant={user?.is_active !== false}
        managerEnabled={generalSettings.manager_enabled} portalEnabled={generalSettings.portal_enabled}
        browserEnabled={generalSettings.browser_enabled && generalSettings.browser_root_enabled}
        portalBrowserEnabled={generalSettings.browser_portal_enabled}
        save={(payload) => void perform(async () => {
          await client.put(`${path}/grants/${kind}/${id}`, payload);
          await onSaved();
        })} />}
    </div>
  );
}

function GrantFields({ account, existing, disabled, allowGrant, managerEnabled, portalEnabled, browserEnabled,
  portalBrowserEnabled, save }: {
  account: boolean;
  existing?: DelegatedWorkspaceGrant;
  disabled: boolean;
  allowGrant: boolean;
  managerEnabled: boolean;
  portalEnabled: boolean;
  browserEnabled: boolean;
  portalBrowserEnabled: boolean;
  save: (payload: Record<string, unknown>) => void;
}) {
  const { text } = useAdminI18n();
  const [manager, setManager] = useState(Boolean(existing?.manager_access || existing?.manager_role));
  const [portal, setPortal] = useState(existing?.portal_role ?? "");
  const [browser, setBrowser] = useState(existing?.browser_mode ?? "");
  const accountPayload = {
    manager_role: manager ? "account_administrator" : null,
    portal_role: portal || null,
    browser_mode: browser || null,
  };
  return (
    <form className="space-y-3" onSubmit={(event) => {
      event.preventDefault();
      save(account ? accountPayload : { manager_access: manager, browser_mode: browser || null });
    }}>
      {allowGrant && <fieldset disabled={disabled} className="space-y-3">
        {(managerEnabled || manager) && <UiCheckboxField checked={manager}
          onChange={(event) => setManager(event.target.checked)}>{text("Manager")}</UiCheckboxField>}
        {account && (portalEnabled || portal) && <UiSelect label={text("Portal role")} value={portal}
          onChange={(event) => setPortal(event.target.value as typeof portal)}>
          <option value="">{text("None")}</option>
          <option value="portal_user">{text("Portal user")}</option>
          <option value="portal_manager">{text("Portal manager")}</option>
        </UiSelect>}
        {(browserEnabled || browser) && <UiSelect label={text("Browser mode")} value={browser}
          onChange={(event) => setBrowser(event.target.value as typeof browser)}>
          <option value="">{text("None")}</option>
          {account
            ? <>
              {(portalEnabled && portalBrowserEnabled || browser === "portal") &&
                <option value="portal">{text("Portal")}</option>}
              <option value="personal_iam">{text("Personal IAM")}</option>
            </>
            : <option value="personal_key">{text("Personal key")}</option>}
        </UiSelect>}
        <UiButton type="submit" disabled={disabled}>{text("Save")}</UiButton>
      </fieldset>}
      {existing && <UiButton variant="secondary" disabled={disabled} onClick={() => save(account
        ? { manager_role: null, portal_role: null, browser_mode: null }
        : { manager_access: false, browser_mode: null })}>{text("Remove grant")}</UiButton>}
    </form>
  );
}
