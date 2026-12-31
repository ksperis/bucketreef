/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { AccountBrowserMode } from "../../api/accountAccess";
import {
  setOrganizationResourceGrant, type DelegatedGrantWrite, type NativeResourceKind,
  type OrganizationGrantAccess, type PrincipalKind,
} from "../../api/organizations";
import type { PaginatedResponse } from "../../api/types";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import { ListActionButton, ListActions } from "../../components/list/ListControls";
import { equalSettings } from "../../components/settings/useSettingsDraft";
import UiButton from "../../components/ui/UiButton";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { uiMutedTextClass } from "../../components/ui/styles";
import type { PaginatedOptionsQuery } from "../../hooks/usePaginatedOptions";
import { AdminAssociationCheckboxPicker } from "../admin/AdminAssociationPicker";
import { useAdminI18n } from "../admin/adminI18n";
import { BrowserAccountRoleSelect, ManagerAccountRoleSelect, PortalAccountRoleSelect } from "../shared/AccountAccessRoleSelectors";
import { useShowBrowserRights } from "../shared/BrowserAccessModeSelect";
import { BROWSER_ACCESS_LABELS } from "../shared/browserAccessLabels";
import { RgwUserBrowserAccess, RgwUserManagerAccess } from "../shared/RgwUserWorkspaceAccess";
import WorkspaceAccessTable, { type WorkspaceAccessRow } from "../shared/WorkspaceAccessTable";
import { useOrganizationWorkspace } from "./OrganizationContext";
import useOrganizationAssociationPicker from "./useOrganizationAssociationPicker";

export type GrantTarget = {
  id: number;
  name: string;
  detail?: string;
  typeLabel: string;
  resourceKind: NativeResourceKind;
  resourcePath: string | null;
  principalKind: PrincipalKind;
  principalId: number;
  canReceive: boolean;
};

export type GrantEntry = {
  target: GrantTarget;
  access: OrganizationGrantAccess;
  viaGroup?: { name: string; path: string };
};

export type GrantPickerSource = {
  key: string;
  title: string;
  unavailable?: string;
} & (
  { options: GrantTarget[] } |
  { load: (query: PaginatedOptionsQuery) => Promise<PaginatedResponse<GrantTarget>> }
);

type Props = {
  title: string;
  targetLabel: string;
  grants: GrantEntry[] | null;
  error: string | null;
  retry: () => void;
  sources: GrantPickerSource[];
  disabled?: boolean;
  onDirtyChange: (dirty: boolean) => void;
};

const targetKey = (target: GrantTarget) => `${target.resourceKind}:${target.principalKind}:${target.principalId}:${target.id}`;
const pickerLabel = ({ name, detail }: GrantTarget) => detail ? `${name} · ${detail}` : name;

function delegatedAccess(kind: NativeResourceKind, grant?: OrganizationGrantAccess): DelegatedGrantWrite {
  const browser = grant?.browser_mode;
  return kind === "account" ? {
    manager_role: grant?.manager_role ?? null,
    portal_role: grant?.portal_role ?? null,
    browser_mode: browser === "portal" || browser === "personal_iam" ? browser : null,
  } : {
    manager_access: Boolean(grant?.manager_access),
    browser_mode: browser === "personal_key" ? browser : null,
  };
}

/** Both orientations edit the same delegated grant, one saved row at a time. */
export default function OrganizationGrantTable({
  title, targetLabel, grants, error, retry, sources, disabled, onDirtyChange,
}: Props) {
  const { text, locale } = useAdminI18n();
  const { busy, perform } = useOrganizationWorkspace();
  const { generalSettings } = useGeneralSettings();
  const showBrowser = useShowBrowserRights();
  const [pickerKey, setPickerKey] = useState<string | null>(null);
  const [pickerDirty, setPickerDirty] = useState(false);
  const [added, setAdded] = useState<GrantTarget[]>([]);
  const [drafts, setDrafts] = useState<Record<string, DelegatedGrantWrite>>({});
  const [mutationError, setMutationError] = useState<string | null>(null);

  const occupied = useMemo(() => new Set([
    ...(grants ?? []).filter(({ viaGroup }) => !viaGroup).map(({ target }) => targetKey(target)),
    ...added.map(targetKey),
  ]), [grants, added]);
  const dirty = pickerDirty || added.length > 0 || Object.keys(drafts).length > 0;
  useEffect(() => onDirtyChange(dirty), [dirty, onDirtyChange]);

  const closePicker = () => {
    setPickerKey(null);
    setPickerDirty(false);
  };
  const setDraft = (key: string, value?: DelegatedGrantWrite) => setDrafts((previous) => {
    const next = { ...previous };
    if (value) next[key] = value;
    else delete next[key];
    return next;
  });
  const discardRow = (target: GrantTarget) => {
    const key = targetKey(target);
    setDraft(key);
    setAdded((previous) => previous.filter((item) => targetKey(item) !== key));
    setMutationError(null);
  };
  const save = (target: GrantTarget, payload: DelegatedGrantWrite) => {
    const path = target.resourcePath;
    if (busy || disabled || !path) return;
    setMutationError(null);
    return perform(async () => {
      await setOrganizationResourceGrant(path, target.principalKind, target.principalId, payload);
      discardRow(target);
    }, setMutationError);
  };
  const onlyActiveUsers = text("Only active UI users can receive delegated workspace access.");

  const buildRow = (target: GrantTarget, access?: OrganizationGrantAccess, viaGroup?: GrantEntry["viaGroup"]): WorkspaceAccessRow => {
    const key = targetKey(target);
    // Row controls keep the bare name; the endpoint detail stays in the picker
    // options where disambiguating same-name resources matters.
    const label = target.name;
    const baseline = delegatedAccess(target.resourceKind, access);
    const draft = viaGroup ? undefined : drafts[key];
    const value = draft ?? baseline;
    const account = "manager_role" in value;
    const manager = account ? value.manager_role : value.manager_access;
    const portal = account ? value.portal_role : null;
    const browser = value.browser_mode;
    const accountBrowserModes: readonly AccountBrowserMode[] =
      browser === "portal" || (generalSettings.portal_enabled && generalSettings.browser_portal_enabled)
        ? ["portal", "personal_iam"] : ["personal_iam"];
    const removable = Boolean(target.resourcePath) && !viaGroup && !access?.provider_managed;
    const editable = removable && target.canReceive;
    const update = (next: DelegatedGrantWrite) => setDraft(key, equalSettings(baseline, next) ? undefined : next);
    const unavailable = (manager && !generalSettings.manager_enabled) || (browser && !showBrowser)
      || (browser === "portal" && !generalSettings.portal_enabled);
    const canSave = Boolean((draft || !access) && (manager || portal || browser) && !unavailable);
    const managerVisible = generalSettings.manager_enabled || Boolean(access?.manager_role || access?.manager_access);
    const managerCell = editable && managerVisible
      ? account
        ? <ManagerAccountRoleSelect label={label} value={{ ...value, allow_manager_browser_data_access: false }}
            showLabel={false} onChange={(next) => update({ ...value, manager_role: next.manager_role })} />
        : <RgwUserManagerAccess label={label} grant={{ ...value, allow_manager_browser_data_access: false }}
            allowEmpty update={(patch) => update({ ...value, manager_access: patch.manager_access ?? value.manager_access })} />
      : access?.manager_role ? text("Account administrator") : access?.manager_access ? text("Access") : "—";
    const portalCell = editable && account && (generalSettings.portal_enabled || portal)
      ? <PortalAccountRoleSelect label={label} value={{ ...value, allow_manager_browser_data_access: false }}
          showLabel={false} onChange={(next) => update({ ...value, portal_role: next.portal_role })} />
      : access?.portal_role ? text(access.portal_role === "portal_manager" ? "Portal manager" : "Portal user") : null;
    const browserCell = editable && (showBrowser || browser)
      ? account
        ? <BrowserAccountRoleSelect label={label} value={{ ...value, allow_manager_browser_data_access: false }}
            modes={accountBrowserModes}
            showExisting onChange={(next) => update({ ...value, browser_mode: next.browser_mode === "portal"
              || next.browser_mode === "personal_iam" ? next.browser_mode : null })} />
        : <RgwUserBrowserAccess label={label} grant={{ ...value, allow_manager_browser_data_access: false }}
            allowEmpty showExisting modes={["personal_key"]}
            update={(patch) => update({ ...value, browser_mode: patch.browser_mode === "personal_key" ? "personal_key" : null })} />
      : access?.browser_mode ? BROWSER_ACCESS_LABELS[access.browser_mode][locale] : null;
    return {
      key: viaGroup ? `${key}:${viaGroup.path}` : key,
      resourceKey: key,
      resource: (
        <div className="space-y-0.5">
          <div>{target.name}</div>
          {target.detail && <div className={uiMutedTextClass}>{target.detail}</div>}
          <div className={uiMutedTextClass}>{viaGroup
            ? <Link className="underline" to={viaGroup.path}>{text("Via {group}", { group: viaGroup.name })}</Link>
            : text(access ? "Direct" : "Unsaved grant")}</div>
          {access?.provider_managed && <div className={uiMutedTextClass}>{text("The provider manages this workspace grant.")}</div>}
          {!viaGroup && !target.resourcePath && <div className={uiMutedTextClass}>{text("This resource is unavailable.")}</div>}
          {removable && !target.canReceive && <div className={uiMutedTextClass}>{onlyActiveUsers}</div>}
        </div>
      ),
      type: target.typeLabel,
      manager: managerCell,
      portal: portalCell,
      browser: browserCell,
      browserUngated: Boolean(access?.browser_mode),
      actions: (
        <ListActions>
          {editable && (draft || !access) && (
            <ListActionButton aria-label={text("Save grant for {name}", { name: label })} disabled={!canSave}
              onClick={() => void save(target, value)}>{text("Save")}</ListActionButton>
          )}
          {(draft || !access) && (
            <ListActionButton aria-label={text("Discard grant changes for {name}", { name: label })}
              onClick={() => discardRow(target)}>{text("Cancel")}</ListActionButton>
          )}
          {removable && access && (
            <ListActionButton variant="danger" aria-label={text("Remove grant for {name}", { name: label })}
              onClick={() => void save(target, delegatedAccess(target.resourceKind))}>
              {text("Remove grant")}
            </ListActionButton>
          )}
        </ListActions>
      ),
    };
  };

  const directKeys = new Set(grants?.filter(({ viaGroup }) => !viaGroup).map(({ target }) => targetKey(target)));
  const rows = [
    ...(grants ?? []).map(({ target, access, viaGroup }) => buildRow(target, access, viaGroup)),
    ...added.filter((target) => !directKeys.has(targetKey(target))).map((target) => buildRow(target)),
  ];
  const count = new Set(grants?.map(({ target }) => targetKey(target))).size;
  const picker = sources.find((source) => source.key === pickerKey);
  const unavailableReasons = [...new Set(sources.flatMap((source) => source.unavailable ? [source.unavailable] : []))];
  return (
    <div className="space-y-3">
      {mutationError && <UiInlineMessage tone="error" role="alert">{mutationError}</UiInlineMessage>}
      <fieldset disabled={busy || disabled || !grants} className="min-w-0">
        <WorkspaceAccessTable title={title} rows={rows}
          resourceLabel={targetLabel} typeLabel={text("Type")} managerLabel={text("Manager")} portalLabel={text("Portal")}
          showPortal={rows.some((row) => row.portal != null)} actionsLabel={text("Actions")} emptyMessage={text("No workspace grants")}
          status={error ? "error" : !grants ? "loading" : rows.length ? "ready" : "empty"}
          statusMessage={error ?? text("Loading…")}
          countLabel={text("{count} linked", { count })}
          addActions={sources.map((source) => ({
            key: source.key, label: source.title,
            disabled: Boolean(source.unavailable) || picker !== undefined,
            onAction: () => setPickerKey(source.key),
          }))}
          picker={(
            <>
              {grants && unavailableReasons.map((reason) => <p key={reason} className={uiMutedTextClass}>{reason}</p>)}
              {picker && <GrantPicker key={picker.key} source={picker} occupied={occupied}
                onDirtyChange={setPickerDirty} onClose={closePicker}
                onAdd={(targets) => {
                  setAdded((previous) => [...previous, ...targets]);
                  closePicker();
                }} />}
            </>
          )}
        />
      </fieldset>
      {error && <UiButton variant="secondary" onClick={retry}>{text("Retry")}</UiButton>}
    </div>
  );
}

function GrantPicker({ source, occupied, onAdd, onClose, onDirtyChange }: {
  source: GrantPickerSource;
  occupied: ReadonlySet<string>;
  onAdd: (targets: GrantTarget[]) => void;
  onClose: () => void;
  onDirtyChange: (dirty: boolean) => void;
}) {
  const { text } = useAdminI18n();
  const canPick = (target: GrantTarget) => target.canReceive && !occupied.has(targetKey(target));
  const load = useCallback(async (query: PaginatedOptionsQuery) => {
    if ("load" in source) return source.load(query);
    const search = query.search?.toLowerCase() ?? "";
    const page = query.page ?? 1;
    const pageSize = query.page_size ?? 25;
    const first = (page - 1) * pageSize;
    const available = source.options.filter((target) =>
      !occupied.has(targetKey(target)) && pickerLabel(target).toLowerCase().includes(search));
    return {
      items: available.slice(first, first + pageSize),
      page, page_size: pageSize, total: available.length, has_next: first + pageSize < available.length,
    };
  }, [occupied, source]);
  const { state, picked, pageSize } = useOrganizationAssociationPicker(load, {
    initiallyOpen: true, include: canPick, optionLabel: pickerLabel,
  });
  const selecting = state.selections.length > 0;
  useEffect(() => onDirtyChange(selecting), [selecting, onDirtyChange]);
  return <AdminAssociationCheckboxPicker state={{ ...state, setShowPanel: onClose }} title={source.title}
    maxVisibleOptions={pageSize} loadingLabel={text("Loading…")}
    emptyLabel={text("No eligible entries on this page.")}
    onAdd={(ids) => {
      const targets = ids.flatMap((id) => {
        const target = picked.get(id);
        return target && canPick(target) ? [target] : [];
      });
      onAdd(targets);
    }} />;
}
