/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { ListActions, ListBadge, ListActionButton } from "../../components/list/ListControls";
import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import DataTableShell from "../../components/list/DataTableShell";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import InlineSummary from "../../components/InlineSummary";
import { getCephAdminAccountDetail, type CephAdminRgwAccountDetail } from "../../api/cephAdminAccounts";
import {
  CephAdminRgwUserDetail,
  UpdateCephAdminUserPayload,
  getCephAdminUserDetail,
  updateCephAdminUserConfig,
} from "../../api/cephAdminUsers";
import { getCephAdminUserMetrics } from "../../api/cephAdminMetrics";
import {
  type CephAdminRgwAccessKey,
  type CephAdminRgwGeneratedAccessKey,
  createCephAdminUserKey,
  deleteCephAdminUserKey,
  listCephAdminUserKeys,
  updateCephAdminUserKeyStatus,
} from "../../api/cephAdminUserKeys";
import AddS3ConnectionFromKeyModal from "../../components/AddS3ConnectionFromKeyModal";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { SettingsButton } from "../../components/settings/SettingsControls";
import SettingsForm from "../../components/settings/SettingsForm";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import { useSettingsFormController } from "../../components/settings/useSettingsFormController";
import OneTimeSecretPanel from "../../components/OneTimeSecretPanel";
import PageBanner from "../../components/PageBanner";
import UiButton from "../../components/ui/UiButton";
import UiInput from "../../components/ui/UiInput";
import { CephAdminUserProfileFields, CephAdminUserFlags, CephAdminUserCapsFields } from "./CephAdminUserFormFields";
import {
  cephAdminUserDraftFromDetail,
  createEmptyCephAdminUserDraft,
  parseCephAdminUserCaps,
  validateCephAdminUserLimits,
  type CephAdminUserDraft,
} from "./cephAdminUserForm";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";

import { extractApiError } from "../../utils/apiError";
import { formatLocalDateTime } from "../../utils/dateTime";
import { focusFirstInvalidField } from "../../utils/focusFirstInvalidField";
import { canCreateManualPrivateConnections, readStoredUser } from "../../utils/workspaces";
import { buildCephConnectionDefaults } from "../shared/s3ConnectionFromKey";
import CephAdminQuotaFields from "./CephAdminQuotaFields";
import { buildCephAdminQuotaPatch } from "./quotaPatch";
import { parseOptionalNonNegativeInteger, parseQuotaBytes } from "./quotaForm";
import { useCephAdminI18n } from "./cephAdminI18n";
import DetailsDrawerNavigation, {
  guardDetailsDrawerNavigation,
  type DetailsDrawerNavigationState,
} from "../shared/DetailsDrawerNavigation";
import DetailsDrawerShell from "../shared/DetailsDrawerShell";
import CephAdminEntityMetricsPanel from "./CephAdminEntityMetricsPanel";
import CephAdminOverviewUsage from "./CephAdminOverviewUsage";
import { useCephAdminDrawerMetrics } from "./useCephAdminDrawerMetrics";

type Props = {
  endpointId: number;
  endpointUrl?: string | null;
  uid: string;
  tenant?: string | null;
  expectedAccountId?: string | null;
  canViewMetrics?: boolean;
  navigation?: DetailsDrawerNavigationState;
  onClose: () => void;
  onSaved?: (detail: CephAdminRgwUserDetail) => void;
};

type TabId = "overview" | "ceph" | "s3" | "metrics";

const keyActive = (key: CephAdminRgwAccessKey): boolean => {
  if (key.is_active !== null) return key.is_active;
  const status = (key.status || "").toLowerCase();
  if (["disabled", "inactive", "suspended"].includes(status)) return false;
  if (["active", "enabled"].includes(status)) return true;
  return true;
};

export default function CephAdminUserEditModal({
  endpointId,
  endpointUrl,
  uid,
  tenant,
  expectedAccountId,
  canViewMetrics = true,
  navigation,
  onClose,
  onSaved,
}: Props) {
  const { text: surfaceText } = useCephAdminI18n();
  const keyConfirmation = useConfirmActionDialog();
  const canAddAsS3Connection = useMemo(
    () => canCreateManualPrivateConnections(readStoredUser()),
    []
  );
  const [activeTab, setActiveTab] = useState<TabId>("overview");
  const [detail, setDetail] = useState<CephAdminRgwUserDetail | null>(null);
  const [keys, setKeys] = useState<CephAdminRgwAccessKey[]>([]);
  const [detailLoading, setDetailLoading] = useState(true);
  const [detailError, setDetailError] = useState<string | null>(null);


  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveStatus, setSaveStatus] = useState<string | null>(null);

  const [keysLoading, setKeysLoading] = useState(false);
  const [keysError, setKeysError] = useState<string | null>(null);
  const [keysStatus, setKeysStatus] = useState<string | null>(null);
  const [keysBusy, setKeysBusy] = useState<string | null>(null);
  const [createdKey, setCreatedKey] = useState<CephAdminRgwGeneratedAccessKey | null>(null);
  const [showAddConnectionModal, setShowAddConnectionModal] = useState(false);
  const { draft, setDraft, accept, dirty } = useSettingsDraft<CephAdminUserDraft>(
    () => createEmptyCephAdminUserDraft(true)
  );

  const [accountDetail, setAccountDetail] = useState<{ limits: CephAdminRgwAccountDetail | null } | null>(null);
  const [metricsAttempt, setMetricsAttempt] = useState(0);
  const selection = JSON.stringify([endpointId, uid, tenant, expectedAccountId]);
  const [currentSelection, setCurrentSelection] = useState(selection);
  if (currentSelection !== selection) {
    setCurrentSelection(selection);
    setDetail(null);
    setDetailLoading(true);
    setDetailError(null);
    setAccountDetail(null);
    setSaveError(null);
    setSaveStatus(null);
    setKeys([]);
    setKeysError(null);
    setKeysStatus(null);
    setCreatedKey(null);
    setShowAddConnectionModal(false);
  }

  const refreshKeys = async () => {
    setKeysLoading(true);
    setKeysError(null);
    try {
      const payload = await listCephAdminUserKeys(endpointId, uid, tenant, expectedAccountId ?? detail?.account_id);
      setKeys(payload);
    } catch (err) {
      setKeysError(extractApiError(err, "Unexpected error"));
    } finally {
      setKeysLoading(false);
    }
  };

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setDetailLoading(true);
      setDetailError(null);
      accept(createEmptyCephAdminUserDraft(true));
      try {
        const payload = await getCephAdminUserDetail(endpointId, uid, tenant, expectedAccountId);
        if (cancelled) return;
        if (expectedAccountId !== undefined && payload.account_id !== expectedAccountId) {
          throw new Error("RGW user account has changed; refresh the user list");
        }
        setDetail(payload);
        setKeys(payload.keys);
        accept(cephAdminUserDraftFromDetail(payload));
      } catch (err) {
        if (!cancelled) {
          setDetailError(extractApiError(err, "Unexpected error"));
          setDetail(null);
          setKeys([]);
        }
      } finally {
        if (!cancelled) {
          setDetailLoading(false);
        }
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [accept, endpointId, uid, tenant, expectedAccountId]);

  const loadMetrics = useCallback(
    () => getCephAdminUserMetrics(endpointId, uid, tenant, detail?.account_id ?? ""),
    [endpointId, uid, tenant, detail?.account_id],
  );
  const { metrics, loading: metricsLoading, error: metricsError } = useCephAdminDrawerMetrics(
    loadMetrics, canViewMetrics && Boolean(detail), metricsAttempt,
  );

  const accountId = detail?.account_id;
  useEffect(() => {
    if (!accountId) return;
    let cancelled = false;
    getCephAdminAccountDetail(endpointId, accountId).then(
      (account) => {
        if (!cancelled) setAccountDetail({ limits: account.account_id === accountId ? account : null });
      },
      () => {
        if (!cancelled) setAccountDetail({ limits: null });
      },
    );
    return () => { cancelled = true; };
  }, [accountId, endpointId, selection]);

  useEffect(() => {
    if (!canViewMetrics && activeTab === "metrics") {
      setActiveTab("overview");
    }
  }, [activeTab, canViewMetrics]);

  const [validationShown, setValidationShown] = useState(false);
  const validationErrors = validateCephAdminUserLimits({
    maxBuckets: draft.profile.maxBuckets,
    quotaEnabled: draft.quota.enabled,
    quotaSize: draft.quota.size,
    quotaUnit: draft.quota.unit,
    quotaObjects: draft.quota.objects,
  });
  const fieldErrors = validationShown ? validationErrors : {};

  const submit = (event: FormEvent<HTMLFormElement>) => {
    if (saving || detailLoading || !detail) return;
    setValidationShown(true);
    setSaveError(null);
    setSaveStatus(null);
    if (Object.keys(validationErrors).length > 0) {
      focusFirstInvalidField(event.currentTarget);
      return;
    }
    const parsedMaxBuckets = parseOptionalNonNegativeInteger(draft.profile.maxBuckets);
    const parsedQuotaBytes = draft.quota.enabled ? parseQuotaBytes(draft.quota.size, draft.quota.unit) : null;
    const parsedQuotaObjects = draft.quota.enabled ? parseOptionalNonNegativeInteger(draft.quota.objects) : null;

    const nextDefaultPlacement = draft.profile.defaultPlacement.trim();
    const nextDefaultStorageClass = draft.profile.defaultStorageClass.trim();

    setSaving(true);
    return (async () => {
      try {
        const payload: UpdateCephAdminUserPayload = {
          display_name: draft.profile.displayName.trim() || null,
          email: draft.profile.email.trim() || null,
          suspended: draft.flags.suspended,
          max_buckets: parsedMaxBuckets,
          op_mask: draft.profile.opMask.trim() || null,
          caps: {
            mode: draft.caps.mode,
            values: parseCephAdminUserCaps(draft.caps.text),
          },
          extra_params: {
            "default-placement": nextDefaultPlacement || "",
            "default-storage-class": nextDefaultStorageClass || "",
          },
          ...buildCephAdminQuotaPatch(
            {
              enabled: "quota_enabled",
              maxSizeBytes: "quota_max_size_bytes",
              maxObjects: "quota_max_objects",
            },
            detail?.quota,
            {
              enabled: draft.quota.enabled,
              maxSizeBytes: parsedQuotaBytes,
              maxObjects: parsedQuotaObjects,
            }
          ),
        };
        const updated = await updateCephAdminUserConfig(
          endpointId,
          uid,
          payload,
          tenant,
          expectedAccountId ?? detail.account_id
        );
        setDetail(updated);
        setKeys(updated.keys);
        accept(draft);
        setSaveStatus(surfaceText("User configuration updated."));
        onSaved?.(updated);
      } catch (err) {
        setSaveError(extractApiError(err, surfaceText("Unexpected error")));
      } finally {
        setSaving(false);
      }
    })();
  };
  const formController = useSettingsFormController({
    dirty: !detailLoading && dirty,
    busy: saving || keysBusy !== null || keysLoading,
    disabled: detailLoading || !detail,
    onSubmit: submit,
    onClose,
  });

  const handleCreateKey = async () => {
    setKeysError(null);
    setKeysStatus(null);
    setCreatedKey(null);
    setKeysBusy("create");
    try {
      const created = await createCephAdminUserKey(endpointId, uid, tenant, expectedAccountId ?? detail?.account_id);
      setCreatedKey(created);
      await refreshKeys();
      setKeysStatus(surfaceText("Access key created."));
    } catch (err) {
      setKeysError(extractApiError(err, surfaceText("Unexpected error")));
    } finally {
      setKeysBusy(null);
    }
  };

  const handleToggleKey = async (key: CephAdminRgwAccessKey, nextActive: boolean) => {
    if (key.is_private_access_managed) return;
    const marker = `toggle:${key.access_key}`;
    setKeysBusy(marker);
    setKeysError(null);
    setKeysStatus(null);
    try {
      await updateCephAdminUserKeyStatus(endpointId, uid, key.access_key, nextActive, tenant, expectedAccountId ?? detail?.account_id);
      await refreshKeys();
      setKeysStatus(nextActive ? surfaceText("Access key enabled.") : surfaceText("Access key disabled."));
    } catch (err) {
      setKeysError(extractApiError(err, surfaceText("Unexpected error")));
    } finally {
      setKeysBusy(null);
    }
  };

  const deleteKey = async (key: CephAdminRgwAccessKey) => {
    if (key.is_private_access_managed) return;
    const marker = `delete:${key.access_key}`;
    setKeysBusy(marker);
    setKeysError(null);
    setKeysStatus(null);
    try {
      await deleteCephAdminUserKey(endpointId, uid, key.access_key, tenant, expectedAccountId ?? detail?.account_id);
      await refreshKeys();
      setKeysStatus(surfaceText("Access key deleted."));
    } catch (err) {
      setKeysError(extractApiError(err, surfaceText("Unexpected error")));
    } finally {
      setKeysBusy(null);
    }
  };

  const identityLabel = useMemo(() => {
    if (tenant) return `${tenant}$${uid}`;
    return uid;
  }, [tenant, uid]);

  const handleDeleteKey = (key: CephAdminRgwAccessKey) => {
    if (key.is_private_access_managed) return;
    keyConfirmation.requestConfirmation({
      title: surfaceText("Delete access key?"),
      description: surfaceText("Permanently remove this S3 access key from the Ceph user."),
      confirmLabel: surfaceText("Delete key"),
      details: [
        { label: surfaceText("Ceph user"), value: identityLabel },
        { label: surfaceText("Access key"), value: key.access_key, mono: true },
      ],
      impacts: [surfaceText("Applications using this key will immediately lose access.")],
      onConfirm: () => deleteKey(key),
    });
  };

  const displayName = detail?.display_name?.trim();
  const accountLimits = accountDetail?.limits;
  const usageQuota = accountId ? accountLimits?.quota : detail?.quota;
  const flags = [
    detail?.admin && surfaceText("Admin"),
    detail?.system && surfaceText("System"),
    detail?.account_root && surfaceText("Account root"),
  ].filter(Boolean);
  const overviewTab = (
    <section className="space-y-4">
      {detailLoading && <PageBanner tone="info">{surfaceText("Loading user details...")}</PageBanner>}
      {detailError && <PageBanner tone="error">{detailError}</PageBanner>}
      {detail && (
        <>
          <InlineSummary items={[
            {
              label: surfaceText("Status"),
              value: detail.suspended == null ? surfaceText("Unknown") : detail.suspended ? surfaceText("Suspended") : surfaceText("Active"),
              tone: detail.suspended ? "warning" : "neutral",
            },
            {
              label: surfaceText("Account"),
              value: detail.account_name ?? accountId ?? surfaceText("No account"),
            },
            ...(flags.length ? [{ label: surfaceText("Flags"), value: flags.join(" · ") }] : []),
          ]} />
          <CephAdminOverviewUsage
            bucketCount={metrics?.bucket_count ?? accountLimits?.bucket_count}
            maxBuckets={accountId ? accountLimits?.max_buckets : detail.max_buckets}
            usedBytes={metrics?.total_bytes}
            quota={usageQuota}
            accountUsage={Boolean(accountId)}
            limitsLoading={Boolean(accountId) && !accountDetail}
            loading={metricsLoading}
          />
        </>
      )}
    </section>
  );

  const cephTab = (
    <SettingsForm
      label={surfaceText("RGW user configuration")}
      busy={formController.locked || detailLoading}
      disabled={!detail}
      submitDisabled={detailLoading || !detail}
      onSubmit={formController.submit}
      onCancel={formController.requestClose}
      submitLabel={surfaceText("Save configuration")}
      busyLabel={surfaceText("Saving...")}
      actions={(
        <SettingsButton type="submit" disabled={formController.locked || detailLoading || !detail} loading={formController.locked}>
          {formController.locked ? surfaceText("Saving...") : surfaceText("Save configuration")}
        </SettingsButton>
      )}
    >
      <div className="settings-compact settings-form settings-stack">
        {detailLoading && <PageBanner tone="info">{surfaceText("Loading user details...")}</PageBanner>}
        {detailError && <PageBanner tone="error">{detailError}</PageBanner>}
        {saveError && <PageBanner tone="error">{saveError}</PageBanner>}
        {saveStatus && <PageBanner tone="success">{saveStatus}</PageBanner>}
        <SettingsSection title={surfaceText("Profile")} presentation="compact">
          <CephAdminUserProfileFields values={draft.profile}
            onChange={(field, value) => setDraft(current => ({ ...current, profile: { ...current.profile, [field]: value } }))}
            maxBucketsError={fieldErrors.maxBuckets} maxBucketsHint={surfaceText("Leave empty to clear the limit.")}>
            <UiInput label={surfaceText("Default placement")} value={draft.profile.defaultPlacement}
              onChange={(event) => setDraft(current => ({ ...current, profile: { ...current.profile, defaultPlacement: event.target.value } }))}
              placeholder={surfaceText("e.g. default-placement")} />
            <UiInput label={surfaceText("Default storage class")} value={draft.profile.defaultStorageClass}
              onChange={(event) => setDraft(current => ({ ...current, profile: { ...current.profile, defaultStorageClass: event.target.value } }))}
              placeholder={surfaceText("e.g. STANDARD")} />
          </CephAdminUserProfileFields>
        </SettingsSection>
        <CephAdminUserFlags values={draft.flags} readOnlyFields={["admin", "system"]}
          onChange={(field, value) => setDraft(current => ({ ...current, flags: { ...current.flags, [field]: value } }))} />
        <CephAdminQuotaFields title={surfaceText("User quota")} enabledLabel={surfaceText("Enable user quota")}
          enabled={draft.quota.enabled} onEnabledChange={(enabled) => setDraft(current => ({ ...current, quota: { ...current.quota, enabled } }))}
          sizeValue={draft.quota.size} onSizeChange={(size) => setDraft(current => ({ ...current, quota: { ...current.quota, size } }))}
          unitValue={draft.quota.unit} onUnitChange={(unit) => setDraft(current => ({ ...current, quota: { ...current.quota, unit } }))}
          objectValue={draft.quota.objects} onObjectChange={(objects) => setDraft(current => ({ ...current, quota: { ...current.quota, objects } }))}
          sizePlaceholder={surfaceText("Leave empty to clear")} objectPlaceholder={surfaceText("Leave empty to clear")}
          sizeError={fieldErrors.quotaSize} objectError={fieldErrors.quotaObjects} />
        <CephAdminUserCapsFields mode={draft.caps.mode}
          onModeChange={(mode) => setDraft(current => ({ ...current, caps: { ...current.caps, mode } }))}
          value={draft.caps.text} onChange={(text) => setDraft(current => ({ ...current, caps: { ...current.caps, text } }))} />
      </div>
    </SettingsForm>
  );

  const s3Tab = (
    <section className="space-y-4">

      {keysError && <PageBanner tone="error">{keysError}</PageBanner>}
      {keysStatus && <PageBanner tone="success">{keysStatus}</PageBanner>}

      {createdKey && (
        <OneTimeSecretPanel
          title={surfaceText("Key created")}
          description={surfaceText("Secret is shown only once.")}
          values={[
            { label: surfaceText("Access key"), value: createdKey.access_key, copyLabel: surfaceText("Copy") },
            { label: surfaceText("Secret key"), value: createdKey.secret_key, copyLabel: surfaceText("Copy") },
          ]}
          actions={canAddAsS3Connection ? (
            <SettingsButton
              type="button"
              onClick={() => setShowAddConnectionModal(true)}
              variant="secondary"
            >
              {surfaceText("Add as S3 Connection")}</SettingsButton>
          ) : undefined}
        />
      )}

      <div className="ui-wrap-end">
        <UiButton
          type="button"
          onClick={refreshKeys}
          disabled={keysLoading}
          variant="secondary"
          size="sm"
        >
          {keysLoading ? surfaceText("Loading...") : surfaceText("Refresh")}
        </UiButton>
        <UiButton
          type="button"
          onClick={handleCreateKey}
          disabled={keysBusy === "create"}
          size="sm"
        >
          {keysBusy === "create" ? surfaceText("Creating...") : surfaceText("New key")}
        </UiButton>
      </div>

      <DataTableShell
        columns={[
          {
            id: "access-key",
            label: surfaceText("Access key"),
            primary: true,
            cellClassName: "font-mono",
            render: (key) => (
              <div className="ui-wrap-row">
                <span>{key.access_key}</span>
                {key.is_private_access_managed && (
                  <ListBadge tone="neutral" title={surfaceText("Managed private access key")}>
                    {surfaceText("Private access")}
                  </ListBadge>
                )}
              </div>
            ),
          },
          {
            id: "status",
            label: surfaceText("Status"),
            render: (key) => key.status ?? (keyActive(key) ? "enabled" : "disabled"),
          },
          {
            id: "created",
            label: surfaceText("Created"),
            render: (key) => formatLocalDateTime(key.created_at),
          },
          {
            id: "actions",
            label: surfaceText("Actions"),
            align: "right",
            mobileRole: "actions",
            actionWidth: "wide",
            render: (key) => {
              const active = keyActive(key);
              const managedPrivate = key.is_private_access_managed;
              const toggleBusy = keysBusy === `toggle:${key.access_key}`;
              const deleteBusy = keysBusy === `delete:${key.access_key}`;
              return (
                <ListActions>
                  <ListActionButton
                    type="button"
                    onClick={() => handleToggleKey(key, !active)}
                    disabled={toggleBusy || deleteBusy || managedPrivate}
                    title={managedPrivate ? surfaceText("Update the linked private connection instead") : undefined}
                  >
                    {toggleBusy ? surfaceText("Saving...") : active ? surfaceText("Disable") : surfaceText("Enable")}
                  </ListActionButton>
                  <ListActionButton
                    type="button"
                    onClick={() => handleDeleteKey(key)}
                    disabled={toggleBusy || deleteBusy || managedPrivate}
                    title={managedPrivate ? surfaceText("Delete the linked private connection instead") : undefined}
                    variant="danger"
                  >
                    {deleteBusy ? surfaceText("Deleting...") : surfaceText("Delete")}
                  </ListActionButton>
                </ListActions>
              );
            },
          },
        ]}
        rows={keys}
        rowKey={(key) => key.access_key}
        status={resolveListTableStatus({ loading: keysLoading, error: keysError, rowCount: keys.length })}
        loadingMessage={surfaceText("Loading access keys...")}
        errorMessage={keysError ?? surfaceText("Unable to load access keys.")}
        emptyMessage={surfaceText("No access keys for this user.")}
        primaryColumnId="access-key"
      />
    </section>
  );

  const metricsTab = (
    <CephAdminEntityMetricsPanel
      error={metricsError}
      loading={metricsLoading}
      metrics={metrics}
      quota={usageQuota}
    />
  );

  const tabs = [
    { id: "overview", label: surfaceText("Overview") },
    { id: "ceph", label: "Ceph Admin" },
    { id: "s3", label: surfaceText("Key Management") },
    ...(canViewMetrics ? [{ id: "metrics", label: surfaceText("Metrics") }] : []),
  ];
  const activeContent =
    detailLoading ? overviewTab : activeTab === "ceph"
      ? cephTab
      : activeTab === "s3"
        ? s3Tab
        : activeTab === "metrics"
          ? metricsTab
          : overviewTab;
  const guardedNavigation = guardDetailsDrawerNavigation(
    navigation,
    formController.requestTransition,
  );
  const navigationActions = guardedNavigation ? (
    <DetailsDrawerNavigation
      navigation={guardedNavigation}
      labels={{
        group: surfaceText("Loaded users"),
        previous: surfaceText("Previous user"),
        next: surfaceText("Next user"),
      }}
    />
  ) : undefined;
  const addConnectionDefaults = useMemo(() => {
    if (!createdKey) return null;
    return buildCephConnectionDefaults(uid, createdKey.access_key, {
      accountId: detail?.account_id,
      tenant,
    });
  }, [createdKey, detail?.account_id, tenant, uid]);

  return <>
    <DetailsDrawerShell
      title={displayName || identityLabel}
      wrapTitle
      subtitle={
        <p className="ui-caption-token-muted [overflow-wrap:anywhere]">
          {displayName && displayName !== identityLabel ? identityLabel : surfaceText("RGW user settings")}
        </p>
      }
      actions={navigationActions}
      activeTab={activeTab}
      tabs={tabs}
      tabsAriaLabel={surfaceText("User configuration sections")}
      onTabChange={(tab) => {
        if (tab === "metrics" && metricsError) setMetricsAttempt(current => current + 1);
        setActiveTab(tab as TabId);
      }}
      returnFocus={navigation?.returnFocus}
      onClose={formController.requestClose}
      width="wide"
    >
      {activeContent}
    </DetailsDrawerShell>
    {canAddAsS3Connection && showAddConnectionModal && createdKey && addConnectionDefaults && (
      <AddS3ConnectionFromKeyModal
        isOpen={showAddConnectionModal}
        title={surfaceText("Add this key as S3 Connection")}
        zIndexClass="z-[60]"
        lockEndpoint
        accessKeyId={createdKey.access_key}
        secretAccessKey={createdKey.secret_key}
        defaultName={addConnectionDefaults.name}
        defaultEndpointId={endpointId}
        defaultEndpointUrl={endpointUrl ?? null}
        defaultProviderHint="ceph"
        defaultAccessManager={false}
        defaultAccessBrowser
        defaultRgwUserUid={addConnectionDefaults.rgwIdentity.userUid}
        defaultRgwTenant={addConnectionDefaults.rgwIdentity.tenant}
        defaultRgwAccountId={addConnectionDefaults.rgwIdentity.accountId}
        onClose={() => setShowAddConnectionModal(false)}
        onCreated={() => {
          setKeysStatus(surfaceText("S3 connection created."));
          setKeysError(null);
        }}
      />
    )}
    {keyConfirmation.confirmationDialog}
    {formController.confirmationDialog}
    {formController.navigationGuard}
  </>;
}
