/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { FormEvent, useEffect, useMemo, useState } from "react";
import {
  isRecentWebAuthnVerificationCancelled,
  useRecentWebAuthnStepUp,
} from "../../auth/useRecentWebAuthnStepUp";
import PageHeader from "../../components/PageHeader";
import { useAdminPageBreadcrumbs } from "./adminBreadcrumbs";
import ConfirmActionDialog from "../../components/ConfirmActionDialog";
import WorkflowPage, { workflowPageHostClass } from "../../components/WorkflowPage";
import WorkflowTabs from "../../components/WorkflowTabs";
import PageBanner from "../../components/PageBanner";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import UiInput from "../../components/ui/UiInput";

import { useTagCatalog } from "../../hooks/useTagCatalog";
import useLazyListLoader from "../../hooks/useLazyListLoader";
import {
  S3ConnectionAdminItem,
  createAdminS3Connection,
  deleteAdminS3Connection,
  updateAdminS3Connection,
  validateAdminS3ConnectionCredentials,
} from "../../api/s3ConnectionsAdmin";
import { connectionFeatureDraft } from "../../api/featureOverrides";
import { listStorageEndpoints } from "../../api/storageEndpoints";
import { extractApiError } from "../../utils/apiError";
import { type TextMatchMode } from "../../utils/textMatch";
import { normalizeUiTags } from "../../utils/uiTags";
import { adminAssociationPanelClass } from "./AdminAssociationPicker";
import type { AdminSimpleIdAssociationsState } from "./AdminSimpleIdAssociationsPanel";
import AdminSimpleUiAccess from "./AdminSimpleUiAccess";
import { useShowBrowserRights } from "../shared/BrowserAccessModeSelect";
import type { AdminPrincipalPresentation } from "./AdminPrincipalIdentity";
import SettingsForm from "../../components/settings/SettingsForm";
import { SettingsPersistentEditActions } from "../../components/settings/SettingsControls";
import FeatureOverrideField from "../../components/settings/FeatureOverrideField";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { useGeneralSettings } from "../../components/GeneralSettingsContext";
import S3ConnectionIdentityFields from "../shared/S3ConnectionIdentityFields";
import { useS3ConnectionFormValidation } from "../shared/useS3ConnectionFormValidation";
import S3ConnectionEndpointFields from "../shared/S3ConnectionEndpointFields";
import S3ConnectionCredentialFields from "../shared/S3ConnectionCredentialFields";
import S3CredentialsValidationMessage from "../shared/S3CredentialsValidationMessage";
import { useLiveS3CredentialsValidation } from "../shared/useLiveS3CredentialsValidation";
import {
  buildCreateS3ConnectionBaseline,
  buildEditAdminS3ConnectionBaseline,
  buildS3CredentialsValidationPayload,
  createDefaultAdminS3ConnectionForm,
  normalizeS3ConnectionLinkedIds,
  preferredS3ConnectionEndpointId,
  prepareCreateAdminS3ConnectionPayload,
  prepareUpdateAdminS3ConnectionPayload,
  type EditAdminS3ConnectionForm,
  type S3ConnectionEndpointMode,
} from "../shared/s3ConnectionFormModel";
import { useUnsavedChangesGuard } from "../../components/useUnsavedChangesGuard";
import { useSettingsBaseline } from "../../components/settings/useSettingsDraft";
import SettingsNavigationGuard from "../../components/settings/SettingsNavigationGuard";
import { settingsLabels } from "../../components/settings/settingsLabels";
import { useI18n } from "../../i18n";
import { useAdminI18n } from "./adminI18n";
import useAdminAssociationPickerState from "./useAdminAssociationPickerState";
import useAdminPaginationState from "./useAdminPaginationState";
import AdminS3ConnectionsList from "./AdminS3ConnectionsList";
import useAdminPrincipalCatalogs from "./useAdminPrincipalCatalogs";
import useAdminS3ConnectionsListController from "./useAdminS3ConnectionsListController";
import {
  deriveAdminAssociationOptions,
  MAX_VISIBLE_ASSOCIATION_OPTIONS,
} from "./adminAssociationOptions";

type EditTab = "general" | "ui_access";

export default function S3ConnectionsPage() {
  const showBrowserRights = useShowBrowserRights();
  const { text: adminText } = useAdminI18n();
  const { t } = useI18n();
  const discardLabels = settingsLabels(t);
  const adminBreadcrumbs = useAdminPageBreadcrumbs();
  const { generalSettings } = useGeneralSettings();
  const { runWithStepUp, verificationDialog } = useRecentWebAuthnStepUp();
  const {
    filter,
    page,
    pageSize,
    handleFilterChange,
    handlePageChange,
    handlePageSizeChange,
    resetPage,
    ensurePageInRange,
  } = useAdminPaginationState();
  const [quickFilterMode, setQuickFilterMode] = useState<TextMatchMode>("contains");
  const {
    items,
    loading,
    error,
    total,
    actionMessage,
    setActionMessage,
    selectedIds,
    resolvedFilteredSelectableIds,
    statusBusyId,
    selectAllFilteredBusy,
    bulkStatusAction,
    bulkDeleteOpen,
    bulkDeleteBusy,
    refreshItems,
    clearSelection,
    removeSelectedId,
    toggleRowSelection,
    setSelectionForFilteredResults,
    submitToggleConnectionStatus,
    submitBulkStatusChange,
    openBulkDelete,
    closeBulkDelete,
    submitBulkDelete,
  } = useAdminS3ConnectionsListController({
    filter,
    quickFilterMode,
    page,
    pageSize,
    ensurePageInRange,
    runWithStepUp,
  });

  const {
    items: storageEndpoints,
    loading: loadingEndpoints,
    refresh: refreshStorageEndpoints,
  } = useLazyListLoader(listStorageEndpoints);
  const {
    users: portalUsers,
    groups: uiGroups,
    usersLoading: portalUsersLoading,
    groupsLoading: uiGroupsLoading,
    loadUsers: loadPortalUsers,
    loadGroups,
    usersPagination,
    groupsPagination,
  } = useAdminPrincipalCatalogs();

  const [showCreateModal, setShowCreateModal] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [createEndpointMode, setCreateEndpointMode] = useState<S3ConnectionEndpointMode>("custom");
  const [createEndpointPresetId, setCreateEndpointPresetId] = useState("");
  const [createForm, setCreateForm] = useState(createDefaultAdminS3ConnectionForm);

  const [editing, setEditing] = useState<S3ConnectionAdminItem | null>(null);
  const [editBusy, setEditBusy] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [editEndpointMode, setEditEndpointMode] = useState<S3ConnectionEndpointMode>("custom");
  const [editEndpointPresetId, setEditEndpointPresetId] = useState("");
  const [editForm, setEditForm] = useState<EditAdminS3ConnectionForm>({
    name: "",
    tags: [],
    provider_hint: "",
    rgw_user_uid: "",
    rgw_tenant: "",
    rgw_account_id: "",
    endpoint_url: "",
    region: "",
    force_path_style: false,
    verify_tls: true,
    feature_overrides: connectionFeatureDraft(),
  });
  const [editCredentials, setEditCredentials] = useState({
    access_key_id: "",
    secret_access_key: "",
  });
  const [editTab, setEditTab] = useState<EditTab>("general");
  const [editLinkedUserIds, setEditLinkedUserIds] = useState<number[]>([]);
  const [editLinkedGroupIds, setEditLinkedGroupIds] = useState<number[]>([]);
  const [editBrowserUserIds, setEditBrowserUserIds] = useState<number[]>([]);
  const [editBrowserGroupIds, setEditBrowserGroupIds] = useState<number[]>([]);
  const editUserPicker = useAdminAssociationPickerState();
  const editGroupPicker = useAdminAssociationPickerState();

  const [deleteTarget, setDeleteTarget] = useState<S3ConnectionAdminItem | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const showEditGeneralTab = editTab === "general";
  const showEditUiAccessTab = editTab === "ui_access";
  const {
    catalog: adminTagCatalog,
    loading: adminTagCatalogLoading,
    error: adminTagCatalogError,
  } = useTagCatalog(
    { kind: "admin", domain: "admin_managed" },
    Boolean(showCreateModal || editing)
  );

  const resetEditUsersState = () => {
    setEditTab("general");
    setEditLinkedUserIds([]);
    setEditLinkedGroupIds([]);
    setEditBrowserUserIds([]);
    setEditBrowserGroupIds([]);
    editUserPicker.reset();
    editGroupPicker.reset();
  };
  const closeEditModal = () => {
    setEditing(null);
    setEditError(null);
    setEditCredentials({ access_key_id: "", secret_access_key: "" });
    resetEditUsersState();
  };

  const resetCreateForm = () => {
    const nextForm = createDefaultAdminS3ConnectionForm();
    setCreateEndpointMode("custom");
    setCreateEndpointPresetId("");
    setCreateError(null);
    setCreateForm(nextForm);
    acceptCreateDraft(buildCreateS3ConnectionBaseline(nextForm, "custom", ""));
  };

  const openCreateModal = () => {
    createFormValidation.reset();
    const nextForm = createDefaultAdminS3ConnectionForm();
    let nextEndpointMode: S3ConnectionEndpointMode = "custom";
    let nextEndpointPresetId = "";
    if (defaultEndpoint) {
      nextEndpointMode = "preset";
      nextEndpointPresetId = String(defaultEndpoint.id);
      Object.assign(nextForm, {
        endpoint_url: defaultEndpoint.endpoint_url,
        region: defaultEndpoint.region || "",
        force_path_style: false,
        verify_tls: true,
      });
    }
    setCreateEndpointMode(nextEndpointMode);
    setCreateEndpointPresetId(nextEndpointPresetId);
    setCreateError(null);
    setCreateForm(nextForm);
    acceptCreateDraft(
      buildCreateS3ConnectionBaseline(nextForm, nextEndpointMode, nextEndpointPresetId),
    );
    setShowCreateModal(true);
  };

  useEffect(() => {
    void refreshStorageEndpoints();
  }, [refreshStorageEndpoints]);

  useEffect(() => {
    const setSearch = usersPagination.setSearch;
    setSearch(editUserPicker.search);
  }, [editUserPicker.search, usersPagination.setSearch]);

  useEffect(() => {
    const setSearch = groupsPagination.setSearch;
    setSearch(editGroupPicker.search);
  }, [editGroupPicker.search, groupsPagination.setSearch]);

  const createValidationPayload = useMemo(
    () =>
      buildS3CredentialsValidationPayload(
        createForm,
        createEndpointMode,
        createEndpointPresetId,
      ),
    [createEndpointMode, createEndpointPresetId, createForm],
  );

  const createCredentialsValidation = useLiveS3CredentialsValidation({
    enabled: showCreateModal,
    payload: createValidationPayload,
    validate: validateAdminS3ConnectionCredentials,
  });

  const defaultEndpoint = storageEndpoints.find((ep) => ep.is_default);
  const portalUserOptions = useMemo(
    () => portalUsers.map((user) => ({ id: user.id, label: user.email })),
    [portalUsers],
  );
  const groupOptions = useMemo(
    () => uiGroups.map((group) => ({ id: group.id, label: group.name })),
    [uiGroups],
  );
  const portalUserLabelById = useMemo(
    () => {
      const labels = new Map<number, string>();
      editing?.user_details.forEach((user) => labels.set(user.id, user.email));
      portalUserOptions.forEach((user) => labels.set(user.id, user.label));
      return labels;
    },
    [editing, portalUserOptions],
  );
  const groupLabelById = useMemo(
    () => {
      const labels = new Map<number, string>();
      editing?.group_details.forEach((group) => labels.set(group.id, group.name));
      groupOptions.forEach((group) => labels.set(group.id, group.label));
      return labels;
    },
    [editing, groupOptions],
  );
  const portalUserPrincipalById = useMemo(() => {
    const principals = new Map<number, AdminPrincipalPresentation>();
    editing?.user_details.forEach((user) => principals.set(user.id, {
      kind: "user",
      email: user.email,
      fullName: user.full_name,
      avatar: user.avatar,
      fallback: user.email,
    }));
    portalUsers.forEach((user) => principals.set(user.id, {
      kind: "user",
      email: user.email,
      fullName: user.full_name,
      avatar: user.avatar,
      fallback: user.email,
    }));
    return principals;
  }, [editing, portalUsers]);
  const groupPrincipalById = useMemo(() => {
    const principals = new Map<number, AdminPrincipalPresentation>();
    editing?.group_details.forEach((group) => principals.set(group.id, {
      kind: "group",
      name: group.name,
      description: group.description,
      avatar: group.avatar,
      fallback: group.name,
    }));
    uiGroups.forEach((group) => principals.set(group.id, {
      kind: "group",
      name: group.name,
      description: group.description,
      avatar: group.avatar,
      fallback: group.name,
    }));
    return principals;
  }, [editing, uiGroups]);
  const { available: availableEditUsers, visible: visibleAvailableEditUsers } = useMemo(
    () =>
      deriveAdminAssociationOptions({
        items: portalUserOptions,
        selectedIds: new Set([...editLinkedUserIds, ...editBrowserUserIds]),
        search: editUserPicker.search,
        getId: (option) => option.id,
        getLabel: (option) => option.label,
      }, usersPagination.pageSize),
    [editLinkedUserIds, editBrowserUserIds, editUserPicker.search, portalUserOptions, usersPagination.pageSize],
  );
  const { available: availableEditGroups, visible: visibleAvailableEditGroups } = useMemo(
    () =>
      deriveAdminAssociationOptions({
        items: groupOptions,
        selectedIds: new Set([...editLinkedGroupIds, ...editBrowserGroupIds]),
        search: editGroupPicker.search,
        getId: (option) => option.id,
        getLabel: (option) => option.label,
      }, groupsPagination.pageSize),
    [editGroupPicker.search, editLinkedGroupIds, editBrowserGroupIds, groupOptions, groupsPagination.pageSize],
  );
  const editUserAssociationState: AdminSimpleIdAssociationsState = {
    selected: editLinkedUserIds,
    setSelected: setEditLinkedUserIds,
    browserSelected: editBrowserUserIds,
    setBrowserSelected: setEditBrowserUserIds,
    labelById: portalUserLabelById,
    principalById: portalUserPrincipalById,
    available: availableEditUsers,
    visible: visibleAvailableEditUsers,
    search: editUserPicker.search,
    setSearch: editUserPicker.setSearch,
    loading: portalUsersLoading,
    showPanel: editUserPicker.open,
    setShowPanel: editUserPicker.setOpen,
    selections: editUserPicker.selections,
    setSelections: editUserPicker.setSelections,
    toggleSelection: editUserPicker.toggleSelection,
    pagination: {
      page: usersPagination.page,
      pageSize: usersPagination.pageSize,
      total: usersPagination.total,
      onPageChange: usersPagination.setPage,
      onPageSizeChange: usersPagination.setPageSize,
    },
  };
  const editGroupAssociationState: AdminSimpleIdAssociationsState = {
    selected: editLinkedGroupIds,
    setSelected: setEditLinkedGroupIds,
    browserSelected: editBrowserGroupIds,
    setBrowserSelected: setEditBrowserGroupIds,
    labelById: groupLabelById,
    principalById: groupPrincipalById,
    available: availableEditGroups,
    visible: visibleAvailableEditGroups,
    search: editGroupPicker.search,
    setSearch: editGroupPicker.setSearch,
    loading: uiGroupsLoading,
    showPanel: editGroupPicker.open,
    setShowPanel: editGroupPicker.setOpen,
    selections: editGroupPicker.selections,
    setSelections: editGroupPicker.setSelections,
    toggleSelection: editGroupPicker.toggleSelection,
    pagination: {
      page: groupsPagination.page,
      pageSize: groupsPagination.pageSize,
      total: groupsPagination.total,
      onPageChange: groupsPagination.setPage,
      onPageSizeChange: groupsPagination.setPageSize,
    },
  };
  const createDraft = useMemo(
    () =>
      buildCreateS3ConnectionBaseline(
        createForm,
        createEndpointMode,
        createEndpointPresetId,
      ),
    [createEndpointMode, createEndpointPresetId, createForm]
  );
  const { accept: acceptCreateDraft, dirty: createDraftDirty } = useSettingsBaseline(
    createDraft,
    createDraft,
  );
  const createCloseGuard = useUnsavedChangesGuard({
    hasUnsavedChanges: showCreateModal && createDraftDirty,
    disabled: creating,
    onClose: () => setShowCreateModal(false),
  });
  const editDraft = useMemo(
    () =>
      buildEditAdminS3ConnectionBaseline({
        credentialDraft: editCredentials,
        endpointId: editEndpointPresetId,
        endpointMode: editEndpointMode,
        form: editForm,
        linkedGroupIds: editLinkedGroupIds,
        linkedUserIds: editLinkedUserIds,
        browserGroupIds: editBrowserGroupIds,
        browserUserIds: editBrowserUserIds,
      }),
    [editCredentials, editEndpointMode, editEndpointPresetId, editForm, editLinkedGroupIds, editLinkedUserIds, editBrowserGroupIds, editBrowserUserIds]
  );
  const { accept: acceptEditDraft, dirty: editDraftDirty } = useSettingsBaseline(
    editDraft,
    editDraft,
  );
  const editCloseGuard = useUnsavedChangesGuard({
    hasUnsavedChanges: Boolean(editing) && editDraftDirty,
    disabled: editBusy,
    onClose: closeEditModal,
  });
  const createPrepared = prepareCreateAdminS3ConnectionPayload(createForm, createEndpointMode, createEndpointPresetId);
  const createFormValidation = useS3ConnectionFormValidation(createPrepared, createEndpointMode === "custom" ? createForm.endpoint_url : undefined);
  const editPrepared = prepareUpdateAdminS3ConnectionPayload({
    credentialDraft: editCredentials, endpointId: editEndpointPresetId, endpointMode: editEndpointMode,
    form: editForm, linkedGroupIds: editLinkedGroupIds, linkedUserIds: editLinkedUserIds,
    browserGroupIds: showBrowserRights ? editBrowserGroupIds : undefined,
    browserUserIds: showBrowserRights ? editBrowserUserIds : undefined,
  });
  const editFormValidation = useS3ConnectionFormValidation(editPrepared, editEndpointMode === "custom" ? editForm.endpoint_url : undefined);
  const openEdit = (conn: S3ConnectionAdminItem, initialTab: EditTab = "general") => {
    editFormValidation.reset();
    const presetMatch =
      conn.storage_endpoint_id != null
        ? storageEndpoints.find((ep) => ep.id === conn.storage_endpoint_id)
        : storageEndpoints.find((ep) => ep.endpoint_url === conn.endpoint_url);
    const nextEndpointMode: S3ConnectionEndpointMode =
      conn.storage_endpoint_id != null ? "preset" : presetMatch ? "preset" : "custom";
    const nextEndpointPresetId =
      conn.storage_endpoint_id != null ? String(conn.storage_endpoint_id) : presetMatch ? String(presetMatch.id) : "";
    const nextForm: EditAdminS3ConnectionForm = {
      name: conn.name,
      tags: normalizeUiTags(conn.tags),
      provider_hint: conn.provider_hint || "",
      rgw_user_uid: conn.rgw_user_uid || "",
      rgw_tenant: conn.rgw_tenant || "",
      rgw_account_id: conn.rgw_account_id || "",
      endpoint_url: conn.endpoint_url,
      region: conn.region || "",
      force_path_style: conn.force_path_style,
      verify_tls: conn.verify_tls,
      feature_overrides: connectionFeatureDraft(conn.feature_overrides),
    };
    const nextLinkedUserIds = normalizeS3ConnectionLinkedIds(conn.user_details.filter((user) => user.manager_access).map((user) => user.id));
    const nextLinkedGroupIds = normalizeS3ConnectionLinkedIds(conn.group_details.filter((group) => group.manager_access).map((group) => group.id));
    const nextBrowserUserIds = normalizeS3ConnectionLinkedIds(conn.user_details.filter((user) => user.browser_access).map((user) => user.id));
    const nextBrowserGroupIds = normalizeS3ConnectionLinkedIds(conn.group_details.filter((group) => group.browser_access).map((group) => group.id));
    setEditing(conn);
    setEditEndpointMode(nextEndpointMode);
    setEditEndpointPresetId(nextEndpointPresetId);
    setEditForm(nextForm);
    setEditTab(initialTab);
    setEditLinkedUserIds(nextLinkedUserIds);
    setEditLinkedGroupIds(nextLinkedGroupIds);
    setEditBrowserUserIds(nextBrowserUserIds);
    setEditBrowserGroupIds(nextBrowserGroupIds);
    editUserPicker.reset();
    editGroupPicker.reset();
    const nextCredentialDraft = { access_key_id: "", secret_access_key: "" };
    setEditCredentials(nextCredentialDraft);
    acceptEditDraft(
      buildEditAdminS3ConnectionBaseline({
        credentialDraft: nextCredentialDraft,
        endpointId: nextEndpointPresetId,
        endpointMode: nextEndpointMode,
        form: nextForm,
        linkedGroupIds: nextLinkedGroupIds,
        linkedUserIds: nextLinkedUserIds,
        browserUserIds: nextBrowserUserIds,
        browserGroupIds: nextBrowserGroupIds,
      }),
    );
    setEditError(null);
  };

  const submitCreate = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (creating || !createFormValidation.validate(e.currentTarget) || createPrepared.payload === null) return;
    const prepared = createPrepared;
    setCreating(true);
    setCreateError(null);
    try {
      await runWithStepUp(() => createAdminS3Connection(prepared.payload));
      setShowCreateModal(false);
      resetCreateForm();
      setActionMessage(adminText("Connection created."));
      await refreshItems();
    } catch (err) {
      if (!isRecentWebAuthnVerificationCancelled(err)) {
        setCreateError(extractApiError(err, adminText("Unexpected error")));
      }
    } finally {
      setCreating(false);
    }
  };

  const submitEdit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!editing || editBusy) return;
    if (!editFormValidation.validate(e.currentTarget) || editPrepared.payload === null) {
      setEditTab("general");
      return;
    }
    const prepared = editPrepared;
    setEditBusy(true);
    setEditError(null);
    try {
      const updated = await runWithStepUp(() => updateAdminS3Connection(editing.id, prepared.payload));
      openEdit(updated, editTab);
      setActionMessage(adminText("Connection updated."));
      await refreshItems();
    } catch (err) {
      if (!isRecentWebAuthnVerificationCancelled(err)) {
        setEditError(extractApiError(err, adminText("Unexpected error")));
      }
    } finally {
      setEditBusy(false);
    }
  };

  const submitDelete = async () => {
    if (!deleteTarget || deleteBusy) return;
    setDeleteBusy(true);
    setDeleteError(null);
    try {
      await deleteAdminS3Connection(deleteTarget.id);
      setDeleteTarget(null);
      removeSelectedId(deleteTarget.id);
      setActionMessage(adminText("Connection deleted."));
      await refreshItems();
    } catch (err) {
      setDeleteError(extractApiError(err, adminText("Unexpected error")));
    } finally {
      setDeleteBusy(false);
    }
  };

  return (
    <div className={workflowPageHostClass(showCreateModal || Boolean(editing))}>
      <SettingsNavigationGuard title={discardLabels.discardTitle} description={discardLabels.discardDescription}
        cancelLabel={discardLabels.keepEditing} confirmLabel={discardLabels.discard}
        dirty={(showCreateModal && createDraftDirty) || (Boolean(editing) && editDraftDirty)}
        discardDisabled={creating || editBusy}
        onDiscard={() => {
          if (showCreateModal) setShowCreateModal(false);
          if (editing) closeEditModal();
        }} />
      <PageHeader actionPresentation="listing"
        title={adminText("S3 Connections")}
        description={adminText("Credential-based S3 contexts assigned to linked UI users and groups.")}
        breadcrumbs={adminBreadcrumbs("shared-connections")}
        actions={[{ label: "Add connection", onClick: openCreateModal }]}
      />

      {actionMessage && <PageBanner tone="success">{actionMessage}</PageBanner>}
      {error && <PageBanner tone="error">{error}</PageBanner>}

      <AdminS3ConnectionsList
        items={items}
        storageEndpoints={storageEndpoints}
        loading={loading}
        error={error}
        total={total}
        filter={filter}
        quickFilterMode={quickFilterMode}
        page={page}
        pageSize={pageSize}
        selectedIds={selectedIds}
        resolvedFilteredSelectableIds={resolvedFilteredSelectableIds}
        statusBusyId={statusBusyId}
        selectAllFilteredBusy={selectAllFilteredBusy}
        bulkStatusAction={bulkStatusAction}
        bulkDeleteBusy={bulkDeleteBusy}
        onFilterChange={(value) => {
          handleFilterChange(value);
          clearSelection();
        }}
        onQuickFilterModeChange={(mode) => {
          setQuickFilterMode(mode);
          clearSelection();
          resetPage();
        }}
        onPageChange={handlePageChange}
        onPageSizeChange={handlePageSizeChange}
        onToggleRowSelection={toggleRowSelection}
        onSelectAllFiltered={setSelectionForFilteredResults}
        onToggleStatus={submitToggleConnectionStatus}
        onEdit={openEdit}
        onDelete={setDeleteTarget}
        onBulkStatusChange={submitBulkStatusChange}
        onBulkDelete={openBulkDelete}
      />

      {/* Create modal */}
      {showCreateModal && (
        <WorkflowPage
          title={adminText("Add S3 connection")}
          description={adminText("Configure endpoint access, credentials, and workspace availability for this S3 connection.")}
          breadcrumbs={adminBreadcrumbs("shared-connections", { label: adminText("Create") })}
          backLabel={adminText("Back to connections")}
          onBack={createCloseGuard.requestClose}
          backDisabled={creating}
          contentVariant="plain"
          contentClassName="settings-compact"
          width="wide"
        >
          {createError && (
            <UiInlineMessage tone="error" className="mb-3">
              {createError}
            </UiInlineMessage>
          )}
          <SettingsForm label={adminText("Create S3 connection")} onSubmit={submitCreate} busy={creating}
            onCancel={createCloseGuard.requestClose} submitLabel={adminText("Create")} busyLabel={adminText("Creating...")}>
            <S3ConnectionIdentityFields name={createForm.name} nameError={createFormValidation.errorFor("name")}
              onNameChange={(name) => setCreateForm((current) => ({ ...current, name }))} catalogError={adminTagCatalogError}
              tagEditor={{ tags: createForm.tags, catalog: adminTagCatalog,
                onChange: (tags) => setCreateForm((current) => ({ ...current, tags })),
                placeholder: adminText("Add a tag for this S3 connection"), disabled: creating,
                hint: adminTagCatalogLoading ? adminText("Loading existing tag catalog...") : undefined }} />
            <S3ConnectionEndpointFields mode={createEndpointMode}
              onModeChange={(mode) => { setCreateEndpointMode(mode); if (mode === "preset") setCreateEndpointPresetId(preferredS3ConnectionEndpointId(createEndpointPresetId, storageEndpoints)); }}
              modeInputName="create-admin-s3-connection-endpoint-mode" endpointId={createEndpointPresetId}
              onEndpointIdChange={setCreateEndpointPresetId} endpoints={storageEndpoints} loadingEndpoints={loadingEndpoints}
              form={createForm} onFormChange={(field, value) => setCreateForm((current) => ({ ...current, [field]: value }))}
              endpointIdError={createFormValidation.errorFor("endpointId")} endpointUrlError={createFormValidation.errorFor("endpointUrl")} />
            <SettingsSection title={adminText("Credentials")} presentation="compact">
              <div className="settings-stack">
                <S3ConnectionCredentialFields accessKeyId={createForm.access_key_id} secretAccessKey={createForm.secret_access_key}
                  onAccessKeyIdChange={(value) => setCreateForm((current) => ({ ...current, access_key_id: value }))}
                  onSecretAccessKeyChange={(value) => setCreateForm((current) => ({ ...current, secret_access_key: value }))}
                  error={createFormValidation.errorFor("credentials")} required accessKeyLabel={adminText("Access key ID")} secretAccessKeyLabel={adminText("Secret access key")} />
                <S3CredentialsValidationMessage validation={createCredentialsValidation} />
              </div>
            </SettingsSection>
            <SettingsSection title={adminText("Access")} presentation="compact">
              <p className="settings-label">{adminText("Manager access")}</p>
              <p className="settings-description mt-1">{adminText("Assign this shared connection to UI users or groups to make it available as a Manager execution context.")}</p>
              <p className="settings-label mt-3">{adminText("Browser access")}</p>
              <p className="settings-description mt-1">{adminText("Shared connections are not available in Browser. Browser access requires an eligible private connection.")}</p>
            </SettingsSection>
          </SettingsForm>
          {createCloseGuard.confirmationDialog}
        </WorkflowPage>
      )}

      {/* Edit modal */}
      {editing && (
        <WorkflowPage
          title={adminText("Edit connection · {name}", { name: editing.name })}
          description={adminText("Manage endpoint access, credentials, workspace availability, and UI associations for this S3 connection.")}
          breadcrumbs={adminBreadcrumbs("shared-connections", { label: adminText("Edit") })}
          backLabel={adminText("Back to connections")}
          onBack={editCloseGuard.requestClose}
          backDisabled={editBusy}
          contentClassName="settings-compact"
          contentVariant="plain"
          width="wide"
        >
          {editError && (
            <UiInlineMessage tone="error" className="mb-3">
              {editError}
            </UiInlineMessage>
          )}
          {actionMessage && <UiInlineMessage tone="success" role="status" className="mb-3">{actionMessage}</UiInlineMessage>}
          <SettingsForm label={adminText("Edit S3 connection")} onSubmit={submitEdit} busy={editBusy}
            onCancel={editCloseGuard.requestClose} submitLabel={adminText("Save")} busyLabel={adminText("Saving...")}
            actions={<SettingsPersistentEditActions dirty={Boolean(editing) && editDraftDirty}
              busy={editBusy} onCancel={editCloseGuard.requestClose} saveLabel={adminText("Save")} savingLabel={adminText("Saving...")} />}>
            <WorkflowTabs<EditTab>
              panelClassName={editTab === "ui_access" ? adminAssociationPanelClass : undefined}
              activeTab={editTab}
              onTabChange={setEditTab}
              ariaLabel={adminText("S3 connection configuration sections")}
              idPrefix="admin-shared-connection-edit"
              tabs={[
                { id: "general", label: adminText("General") },
                { id: "ui_access", label: adminText("User access") },
              ]}
            >

            {showEditGeneralTab && (
              <>
            <S3ConnectionIdentityFields name={editForm.name} nameError={editFormValidation.errorFor("name")}
              onNameChange={(name) => setEditForm((current) => ({ ...current, name }))} catalogError={adminTagCatalogError}
              tagEditor={{ tags: editForm.tags, catalog: adminTagCatalog,
                onChange: (tags) => setEditForm((current) => ({ ...current, tags })),
                placeholder: adminText("Add a tag for this S3 connection"), disabled: editBusy,
                hint: adminTagCatalogLoading ? adminText("Loading existing tag catalog...") : undefined }} />
            <S3ConnectionEndpointFields mode={editEndpointMode}
              onModeChange={(mode) => { setEditEndpointMode(mode); if (mode === "preset") setEditEndpointPresetId(preferredS3ConnectionEndpointId(editEndpointPresetId, storageEndpoints)); }}
              modeInputName="edit-admin-s3-connection-endpoint-mode" endpointId={editEndpointPresetId}
              onEndpointIdChange={setEditEndpointPresetId} endpoints={storageEndpoints} loadingEndpoints={loadingEndpoints}
              form={editForm} onFormChange={(field, value) => setEditForm((current) => ({ ...current, [field]: value }))}
              endpointIdError={editFormValidation.errorFor("endpointId")} endpointUrlError={editFormValidation.errorFor("endpointUrl")} />
            <SettingsSection title={adminText("Credentials")} presentation="compact" description={adminText("Leave blank to keep the current keys.")}>
              <div className="settings-stack">
                <S3ConnectionCredentialFields accessKeyId={editCredentials.access_key_id} secretAccessKey={editCredentials.secret_access_key}
                  onAccessKeyIdChange={(value) => setEditCredentials((current) => ({ ...current, access_key_id: value }))}
                  onSecretAccessKeyChange={(value) => setEditCredentials((current) => ({ ...current, secret_access_key: value }))}
                  error={editFormValidation.errorFor("credentials")} />

              </div>
            </SettingsSection>
                <SettingsSection title={adminText("Access and RGW identity")} presentation="compact"
                  description={adminText("Persist the canonical RGW principal used for metrics and identity resolution when it is known.")}>
                  <div className="settings-stack">
                    <div><p className="settings-label">{adminText("Created by:")}</p>
                      <p className="settings-description mt-1 [overflow-wrap:anywhere]">{editing.created_by_email || editing.created_by_user_id}</p></div>
                    <div><p className="settings-label">{adminText("Manager access")}</p>
                      <p className="settings-description mt-1">{adminText("Assign this shared connection to UI users or groups to make it available as a Manager execution context.")}</p></div>
                    <div><p className="settings-label">{adminText("Browser access")}</p>
                      <p className="settings-description mt-1">{adminText("Shared connections are not available in Browser. Browser access requires an eligible private connection.")}</p></div>
                    <div className="settings-fields sm:grid-cols-3">
                    <UiInput
                      label={adminText("RGW user UID")}
                      value={editForm.rgw_user_uid}
                      onChange={(e) => setEditForm((p) => ({ ...p, rgw_user_uid: e.target.value }))}
                      placeholder="alice"
                    />
                    <UiInput
                      label={adminText("RGW tenant")}
                      value={editForm.rgw_tenant}
                      onChange={(e) => setEditForm((p) => ({ ...p, rgw_tenant: e.target.value }))}
                      placeholder={adminText("Optional tenant")}
                    />
                    <UiInput
                      label={adminText("RGW account ID")}
                      value={editForm.rgw_account_id}
                      onChange={(e) => setEditForm((p) => ({ ...p, rgw_account_id: e.target.value }))}
                      placeholder="RGW00000000000000000"
                    />
                    </div>
                  </div>
                </SettingsSection>
                <SettingsSection title={adminText("Activity history")} presentation="compact">
                  <FeatureOverrideField
                    title={adminText("Manager activity history")}
                    value={editForm.feature_overrides.activity_history}
                    policy={generalSettings.manager_feature_policies.activity_history}
                    disabled={editBusy}
                    help={adminText("Shows control and configuration actions performed through this shared Manager connection. It does not include S3 object access logs.")}
                    onChange={(value) => setEditForm((current) => ({ ...current, feature_overrides: { activity_history: value } }))}
                  />
                </SettingsSection>
              </>
            )}

            {showEditUiAccessTab && (
              <AdminSimpleUiAccess
                users={editUserAssociationState}
                groups={editGroupAssociationState}
                maxVisibleOptions={MAX_VISIBLE_ASSOCIATION_OPTIONS}
                ensureUsers={() => void loadPortalUsers()}
                ensureGroups={() => void loadGroups()}
                normalizeSelection={normalizeS3ConnectionLinkedIds}
              />
            )}
            </WorkflowTabs>

          </SettingsForm>
          {editCloseGuard.confirmationDialog}

        </WorkflowPage>
      )}

      {/* Bulk delete modal */}
      {bulkDeleteOpen && (
        <ConfirmActionDialog
          title={`Delete selected (${selectedIds.length})`}
          description={`This will permanently delete ${selectedIds.length} selected connection${selectedIds.length > 1 ? "s" : ""} and their credentials.`}
          confirmLabel={adminText("Delete selected connections")}
          processingLabel="Deleting..."
          loading={bulkDeleteBusy}
          onCancel={closeBulkDelete}
          onConfirm={() => void submitBulkDelete()}
        />
      )}

      {/* Delete modal */}
      {deleteTarget && (
        <ConfirmActionDialog
          title={`Delete: ${deleteTarget.name}`}
          description={adminText("This will permanently delete the connection and its credentials.")}
          confirmLabel={adminText("Delete")}
          processingLabel="Deleting..."
          loading={deleteBusy}
          error={deleteError}
          onCancel={() => setDeleteTarget(null)}
          onConfirm={() => void submitDelete()}
        />
      )}
      {verificationDialog}
    </div>
  );
}
