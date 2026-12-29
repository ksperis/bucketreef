/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import FeatureOverrideField from "../../components/settings/FeatureOverrideField";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { getS3Account, updateS3Account, fetchAccountPortalSettings, updateAccountPortalSettings, type S3Account, type S3AccountSummary } from "../../api/accounts";
import { hasAccountAccessRole, getAccountAccessRequiredMessage } from "../../api/accountAccess";
import type { PortalAccountSettings } from "../../api/portalAccounts";
import WorkflowPage, { WorkflowMetadata } from "../../components/WorkflowPage";
import WorkflowTabs from "../../components/WorkflowTabs";
import InlineSummary from "../../components/InlineSummary";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsButton, SettingsPersistentEditActions } from "../../components/settings/SettingsControls";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import { useSettingsRemoteDraft } from "../../components/settings/useSettingsRemoteDraft";
import { useSettingsFormController } from "../../components/settings/useSettingsFormController";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";
import UiTextarea from "../../components/ui/UiTextarea";
import UiTagEditor from "../../components/UiTagEditor";
import UsageTile from "../../components/UsageTile";
import { useTagCatalog } from "../../hooks/useTagCatalog";
import { extractApiError } from "../../utils/apiError";
import { focusFirstInvalidField } from "../../utils/focusFirstInvalidField";
import { formatBytes, formatCompactNumber } from "../../utils/format";
import ProjectSettingsEditor, { type ProjectSettingsAdapter } from "../shared/ProjectSettingsEditor";
import { useAdminPageBreadcrumbs } from "./adminBreadcrumbs";
import { useAdminAccountStats } from "./useAdminAccountStats";
import { useShowBrowserRights } from "./BrowserAccessModeSelect";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import { useI18n } from "../../i18n";
import { adminAssociationPanelClass } from "./AdminAssociationPicker";
import AdminQuotaFields from "./AdminQuotaFields";
import AdminManagerFeatureOverrides from "./AdminManagerFeatureOverrides";
import { adminLimitErrors, adminQuotaErrors } from "./useAdminRgwFormValidation";
import {
  ADMIN_ACCOUNT_LIMIT_FIELDS,
  adminAccountForm,
  adminAccountPayload,
  type AdminAccountForm,
} from "./adminAccountForm";
import { adminQuotaChanged } from "./adminQuotaForm";
import AdminAccountUiAccess from "./AdminAccountUiAccess";
import { useAdminI18n } from "./adminI18n";
import useAdminEndpointAdminOpsPermissions from "./useAdminEndpointAdminOpsPermissions";

type EditTab = "general" | "ui_access" | "settings" | "manager" | "portal";
type EditorState = { dirty: boolean; busy: boolean };
type Props = {
  account: S3Account | S3AccountSummary;
  canManageManagerFeatures: boolean;
  onClose: () => void;
  onSaved: () => Promise<void>;
  onStateChange: (state: EditorState) => void;
};
const settingsSnapshot = (value: PortalAccountSettings) => ({ ...value, project_override: value.admin_override, can_update: true });
const portalAdapter: ProjectSettingsAdapter = {
  load: async id => settingsSnapshot(await fetchAccountPortalSettings(id)),
  save: async (id, payload) => settingsSnapshot(await updateAccountPortalSettings(id, payload)),
};
/** Mount by account ID so a late read or save cannot replace another account's draft. */
export default function AdminAccountEditor(props: Props) {
  const { text: adminText } = useAdminI18n();
  const adminBreadcrumbs = useAdminPageBreadcrumbs();
  const load = useCallback(() => getS3Account(props.account.id), [props.account.id]);
  const remote = useSettingsRemoteDraft<S3Account | null>(
    () => null,
    load,
    adminText("Unable to load account configuration."),
  );
  if (remote.draft && !remote.loading && !remote.loadError) return <LoadedAccountEditor {...props} account={remote.draft} />;
  return <WorkflowPage title={adminText("Edit {name}", { name: props.account.name })}
    description={adminText("Manage quotas, usage, UI associations, Manager features, and Portal overrides for this account.")}
    breadcrumbs={adminBreadcrumbs("accounts", { label: adminText("Edit") })} onBack={props.onClose} backLabel={adminText("Back to accounts")}
    width="wide" contentVariant="plain" contentClassName="settings-compact settings-form">
    {remote.loading ? <p role="status">{adminText("Loading account configuration...")}</p> : <UiInlineMessage tone="error" role="alert">
      {remote.loadError} <SettingsButton variant="secondary" onClick={remote.retry}>{adminText("Retry")}</SettingsButton>
    </UiInlineMessage>}
  </WorkflowPage>;
}

function LoadedAccountEditor({ account, canManageManagerFeatures, onClose, onSaved, onStateChange }: Props & { account: S3Account }) {
  const { locale, intlLocale, text: adminText } = useAdminI18n();
  const { t: projectSettingsText } = useI18n();
  const adminBreadcrumbs = useAdminPageBreadcrumbs();
  const form = useSettingsDraft(() => adminAccountForm(account));
  const [tab, setTab] = useState<EditTab>("general");
  const [portalDirty, setPortalDirty] = useState(false);
  const [portalBusy, setPortalBusy] = useState(false);
  const [uiAccessPending, setUiAccessPending] = useState(false);
  const [attempted, setAttempted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [savedAccount, setSavedAccount] = useState(account);
  const formRef = useRef<HTMLFormElement>(null);
  const active = useRef(true);
  useEffect(() => { active.current = true; return () => { active.current = false; }; }, []);
  const formatPermissionError = useCallback(
    (error: unknown) => extractApiError(error, adminText("Unable to check endpoint permissions.")),
    [adminText]
  );
  const {
    permissionsByEndpointId,
    loadingByEndpointId: permissionLoadingByEndpointId,
    errorByEndpointId: permissionErrorByEndpointId,
    loadPermissions,
  } = useAdminEndpointAdminOpsPermissions({ formatError: formatPermissionError });
  const permissionLoaded = Object.prototype.hasOwnProperty.call(
    permissionsByEndpointId,
    account.storage_endpoint_id
  );
  const endpointPermissions = permissionsByEndpointId[account.storage_endpoint_id];
  const permissionLoading =
    !permissionLoaded || Boolean(permissionLoadingByEndpointId[account.storage_endpoint_id]);
  const permissionError = permissionErrorByEndpointId[account.storage_endpoint_id] ?? null;
  useEffect(() => {
    if (permissionLoaded) return;
    void loadPermissions(account.storage_endpoint_id);
  }, [account.storage_endpoint_id, loadPermissions, permissionLoaded]);
  const allowQuotaUpdates = Boolean(account.storage_endpoint_capabilities.admin && account.rgw_account_id && endpointPermissions?.accounts_write);
  const allowLimitUpdates = allowQuotaUpdates;
  const { generalSettings } = useGeneralSettings();
  const showBrowserRights = useShowBrowserRights();
  const allowBucketQuotas = Boolean(endpointPermissions?.buckets_write);
  const storageMetricsEnabled = Boolean(account.storage_endpoint_capabilities.metrics && account.rgw_account_id);
  const usage = useAdminAccountStats(account.id, storageMetricsEnabled);
  const tags = useTagCatalog({ kind: "admin", domain: "admin_managed" }, true);
  const quotaErrors = allowQuotaUpdates ? adminQuotaErrors(form.draft) : {};
  const limitErrors = adminLimitErrors(form.draft, ADMIN_ACCOUNT_LIMIT_FIELDS);
  const update = <K extends keyof AdminAccountForm>(key: K, value: AdminAccountForm[K]) => {
    form.setDraft(current => ({ ...current, [key]: value }));
    setSaved(false);
  };
  const updateFeature = (key: keyof AdminAccountForm["feature_overrides"], value: boolean | null) => {
    form.setDraft(current => ({ ...current, feature_overrides: { ...current.feature_overrides, [key]: value } }));
    setSaved(false);
  };
  const save = async (event: FormEvent<HTMLFormElement>) => {
    setAttempted(true);
    setError(null);
    setSaved(false);
    const invalidUsers = form.draft.user_links.some(link => !hasAccountAccessRole(link));
    const invalidGroups = form.draft.group_links.some(link => !hasAccountAccessRole(link));
    if (invalidUsers || invalidGroups || uiAccessPending) {
      setTab("ui_access");
      setError(invalidUsers || invalidGroups
        ? adminText(getAccountAccessRequiredMessage())
        : adminText("Add the selected UI {kind}, or cancel their selection, before saving.", {
            kind: adminText("principals"),
          }));
      focusFirstInvalidField(event.currentTarget);
      return;
    }
    if (Object.values(limitErrors).some(Boolean)) {
      setTab("settings");
      window.requestAnimationFrame(() => {
        formRef.current?.querySelector<HTMLElement>('[data-rgw-limits] [aria-invalid="true"]:not(:disabled)')?.focus();
      });
      return;
    }
    if (Object.values(quotaErrors).some(Boolean)) {
      setTab("general");
      focusFirstInvalidField(event.currentTarget);
      return;
    }
    if (adminQuotaChanged(form.draft, form.baseline) && !allowQuotaUpdates) {
      setTab("general");
      setError(adminText("Quota changes require verified accounts=write permission on this endpoint."));
      return;
    }
    const snapshot = form.draft;
    try {
      const updatedAccount = await updateS3Account(
        account.id,
        adminAccountPayload(
          snapshot,
          form.baseline,
          allowQuotaUpdates,
          allowLimitUpdates,
          canManageManagerFeatures,
          showBrowserRights,
        ),
      );
      if (!active.current) return;
      setSavedAccount(updatedAccount);
      form.accept(adminAccountForm(updatedAccount));
      setSaved(true);
      await onSaved();
    } catch (cause) {
      if (active.current) setError(extractApiError(cause, adminText("Unable to save account configuration.")));
    }
  };
  const dirty = form.dirty || portalDirty || uiAccessPending;
  const saveableDirty = form.dirty || uiAccessPending;
  const controller = useSettingsFormController({ dirty, busy: portalBusy, disabled: !saveableDirty, onSubmit: save, onClose });
  useEffect(() => {
    onStateChange({ dirty, busy: controller.locked });
    return () => onStateChange({ dirty: false, busy: false });
  }, [dirty, controller.locked, onStateChange]);
  return <>
    <WorkflowPage title={adminText("Edit {name}", { name: account.name })}
      description={adminText("Manage quotas, usage, UI associations, Manager features, and Portal overrides for this account.")}
      breadcrumbs={adminBreadcrumbs("accounts", { label: adminText("Edit") })} onBack={controller.requestClose} backDisabled={controller.locked}
      backLabel={adminText("Back to accounts")} width="wide" contentVariant="plain" contentClassName="settings-compact settings-form"
      metaContent={<WorkflowMetadata items={[
        { label: adminText("RGW ID"), value: account.rgw_account_id },
        { label: adminText("Ceph tenant"), value: account.rgw_tenant || adminText("Default") },
        { label: adminText("Endpoint"), value: account.storage_endpoint_name ?? "—", title: account.storage_endpoint_url },
        ...(account.organization_name
          ? [{ label: adminText("Organization"), value: account.organization_name }]
          : []),
      ]} />}>
      <WorkflowTabs<EditTab> activeTab={tab} onTabChange={next => { if (!controller.locked) setTab(next); }}
        ariaLabel={adminText("RGW account configuration sections")} idPrefix="admin-rgw-account-edit" panelClassName="mt-3 min-w-0"
        tabs={[{ id: "general", label: adminText("General") }, { id: "ui_access", label: adminText("User access") },
          { id: "settings", label: adminText("Settings") },
          { id: "manager", label: adminText("Manager features"), visible: canManageManagerFeatures }, { id: "portal", label: adminText("Portal settings") }]
          .map(item => ({ ...item, id: item.id as EditTab, disabled: controller.locked }))}>
        <div hidden={tab === "portal"}>
          <SettingsForm label={adminText("Edit RGW account")} formRef={formRef} onSubmit={controller.submit} busy={controller.locked}
            submitDisabled={!saveableDirty} onCancel={controller.requestClose} submitLabel={adminText("Save changes")} busyLabel={adminText("Saving...")}
            actions={<SettingsPersistentEditActions dirty={dirty} busy={controller.locked} disabled={!saveableDirty}
              onCancel={controller.requestClose} saveLabel={adminText("Save changes")} savingLabel={adminText("Saving...")}
              cancelLabel={controller.labels.cancel} doneLabel={controller.labels.done} />}>
            {error && <UiInlineMessage tone="error" role="alert">{error}</UiInlineMessage>}
            {saved && <UiInlineMessage tone="success" role="status">{adminText("Account settings saved.")}{portalDirty ? adminText(" Portal changes remain unsaved.") : ""}</UiInlineMessage>}
            <div hidden={tab !== "general"}><div className="settings-stack">
              <SettingsSection title={adminText("Account details")} description={adminText("Use the description and administrative tags to make this account easier to find and organize.")} presentation="compact">
                <UiTextarea label={adminText("Description")} rows={3} maxLength={2000}
                  value={form.draft.description} disabled={controller.locked}
                  onChange={event => update("description", event.target.value)} />
                {tags.error && <UiInlineMessage tone="warning">{tags.error}</UiInlineMessage>}
                <UiTagEditor label={adminText("Tags")} tags={form.draft.tags} catalog={tags.catalog} disabled={controller.locked}
                  onChange={value => update("tags", value)} placeholder={adminText("Add a tag for this account")} hint={tags.loading ? adminText("Loading existing tag catalog...") : undefined} />
              </SettingsSection>
              <SettingsSection title={adminText("Usage")} description={adminText("Observed storage use and the currently saved limits.")} presentation="compact">
                {!storageMetricsEnabled ? <UiInlineMessage tone="info">{adminText("Storage metrics are not available for this account.")}</UiInlineMessage>
                  : usage.loading ? <p role="status">{adminText("Loading storage usage...")}</p>
                    : usage.error ? <UiInlineMessage tone="error">{usage.error} <SettingsButton variant="secondary" onClick={() => void usage.reload()}>{adminText("Retry usage")}</SettingsButton></UiInlineMessage>
                      : <>
                        <div className="grid gap-2 sm:grid-cols-2">
                          <UsageTile
                            label={adminText("Storage")}
                            used={usage.stats?.total_bytes ?? null}
                            quota={savedAccount.quota_max_size_bytes}
                            formatter={formatBytes}
                            quotaFormatter={formatBytes}
                            emptyHint={adminText("No storage quota defined.")}
                          />
                          <UsageTile
                            label={adminText("Objects")}
                            used={usage.stats?.total_objects ?? null}
                            quota={savedAccount.quota_max_objects ?? null}
                            formatter={formatCompactNumber}
                            quotaFormatter={value => value != null ? value.toLocaleString(intlLocale) : "-"}
                            unitHint={adminText("objects")}
                            emptyHint={adminText("No object quota defined.")}
                          />
                        </div>
                        {usage.stats?.bucket_overview && <InlineSummary items={[
                          { label: adminText("Active buckets"), value: `${usage.stats.bucket_overview.non_empty_buckets}/${usage.stats.bucket_overview.bucket_count}` },
                          { label: adminText("Empty buckets"), value: String(usage.stats.bucket_overview.empty_buckets) },
                          { label: adminText("Average size"), value: usage.stats.bucket_overview.avg_bucket_size_bytes == null ? "—" : formatBytes(usage.stats.bucket_overview.avg_bucket_size_bytes) },
                          { label: adminText("Average objects"), value: usage.stats.bucket_overview.avg_objects_per_bucket == null ? "—" : formatCompactNumber(usage.stats.bucket_overview.avg_objects_per_bucket) },
                        ]} />}
                      </>}
              </SettingsSection>
              <AdminQuotaFields compact storageValue={form.draft.quota_max_size_value} storageUnit={form.draft.quota_max_size_unit}
                objectValue={form.draft.quota_max_objects} disabled={!allowQuotaUpdates} errors={attempted ? quotaErrors : {}}
                onStorageValueChange={value => update("quota_max_size_value", value)} onStorageUnitChange={value => update("quota_max_size_unit", value)}
                onObjectValueChange={value => update("quota_max_objects", value)} />
              {permissionLoading ? <p role="status">{adminText("Checking endpoint permissions...")}</p> : permissionError ? <UiInlineMessage tone="error" role="alert">
                {permissionError} <SettingsButton variant="secondary" onClick={() => void loadPermissions(account.storage_endpoint_id)}>{adminText("Retry permissions")}</SettingsButton>
              </UiInlineMessage> : !allowQuotaUpdates && <UiInlineMessage tone="info">{adminText("Quota editing requires Admin Ops support and accounts=write on the endpoint.")}</UiInlineMessage>}
            </div></div>
            <div hidden={tab !== "ui_access"} className={adminAssociationPanelClass}>
              <AdminAccountUiAccess
                userLinks={form.draft.user_links}
                groupLinks={form.draft.group_links}
                onUserLinksChange={value => update("user_links", value)}
                onGroupLinksChange={value => update("group_links", value)}
                disabled={controller.locked}
                onPendingChange={setUiAccessPending}
              />
            </div>
            <div hidden={tab !== "settings"}>
              <div className="settings-stack">
                <SettingsSection title={adminText("Services and monitoring")} description={adminText("Account-specific overrides for shared project services.")} presentation="compact">
                  <FeatureOverrideField title={adminText("Bucket composition statistics")} value={form.draft.feature_overrides.bucket_usage_stats}
                    policy={generalSettings.project_feature_policies.bucket_usage_stats} disabled={controller.locked}
                    triState
                    description={adminText("Provides detailed bucket composition statistics in Manager and Portal.")}
                    onChange={value => updateFeature("bucket_usage_stats", value)} />
                  <FeatureOverrideField title={adminText("Automatic bucket composition collection")} value={form.draft.feature_overrides.bucket_usage_stats_collection}
                    policy={generalSettings.project_collection_policies.bucket_usage_stats} disabled={controller.locked}
                    triState
                    description={adminText("Controls scheduled refreshes for this account. Bucket composition statistics must also be enabled.")}
                    onChange={value => updateFeature("bucket_usage_stats_collection", value)} />
                </SettingsSection>
                <SettingsSection title={adminText("Limits")} description={adminText("Leave empty to clear a limit.")} presentation="compact">
                  <div className="settings-fields md:grid-cols-2" data-rgw-limits>
                    {ADMIN_ACCOUNT_LIMIT_FIELDS.map(([field, label]) => (
                      <UiInput key={field} name={field} label={adminText(label)} type="number" min={0} step={1}
                        value={form.draft[field]} disabled={controller.locked || !allowLimitUpdates}
                        error={attempted ? limitErrors[field] : undefined}
                        onChange={event => update(field, event.target.value)} />
                    ))}
                  </div>
                </SettingsSection>
                {permissionLoading ? <p role="status">{adminText("Checking endpoint permissions...")}</p>
                  : permissionError ? <UiInlineMessage tone="error" role="alert">
                    {permissionError} <SettingsButton variant="secondary" onClick={() => void loadPermissions(account.storage_endpoint_id)}>{adminText("Retry permissions")}</SettingsButton>
                  </UiInlineMessage>
                    : !allowLimitUpdates && <UiInlineMessage tone="info">{adminText("Limit editing requires Admin Ops support and accounts=write on the endpoint.")}</UiInlineMessage>}
              </div>
            </div>
            {canManageManagerFeatures && <div hidden={tab !== "manager"}>
              <AdminManagerFeatureOverrides
                resource="account"
                value={form.draft.feature_overrides}
                disabled={controller.locked}
                bucketQuotaAvailable={allowBucketQuotas}
                onChange={updateFeature}
              />
            </div>}
          </SettingsForm>
        </div>
        <div hidden={tab !== "portal"}>
          <ProjectSettingsEditor accountId={account.id} projectName={account.name} adapter={portalAdapter} admin navigationGuard={false}
            t={projectSettingsText} locale={locale} disabled={controller.locked} onDirtyChange={setPortalDirty} onBusyChange={setPortalBusy} />
        </div>
      </WorkflowTabs>
    </WorkflowPage>
    {controller.confirmationDialog}
    {controller.navigationGuard}
  </>;
}
