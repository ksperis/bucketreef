/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { iamNameFormatError } from "../../utils/resourceNames";
import { FormEvent, useEffect, useState } from "react";
import { useExecutionContext } from "./ExecutionContextProvider";
import { managerPageBreadcrumbs } from "./managerBreadcrumbs";
import { IamPolicy, createIamPolicy, listIamPoliciesPage } from "../../api/managerIamPolicies";
import ListPageSection from "../../components/list/ListPageSection";
import PageEmptyState from "../../components/PageEmptyState";
import PageHeader from "../../components/PageHeader";
import PageBanner from "../../components/PageBanner";
import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import { workflowPageHostClass } from "../../components/WorkflowPage";
import { extractApiError } from "../../utils/apiError";
import ManagerToolbarSearch from "./ManagerToolbarSearch";
import SettingsWorkflowForm from "../../components/settings/SettingsWorkflowForm";
import SettingsJsonEditor from "../../components/settings/SettingsJsonEditor";
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { useSettingsDraft } from "../../components/settings/useSettingsDraft";
import UiInput from "../../components/ui/UiInput";
import { focusFirstInvalidField } from "../../utils/focusFirstInvalidField";
import { useManagerIamCursorCollection } from "./useManagerIamCursorCollection";
import IamCursorPaginationControls from "./IamCursorPaginationControls";
import { useManagerI18n } from "./managerI18n";

const DEFAULT_POLICY_DOCUMENT = JSON.stringify(
  {
    Version: "2012-10-17",
    Statement: [],
  },
  null,
  2
);

type PolicyDraft = {
  advancedName: string;
  documentText: string;
};

const createPolicyDraft = (): PolicyDraft => ({
  advancedName: "",
  documentText: DEFAULT_POLICY_DOCUMENT,
});

export default function PoliciesPage() {
  const { text } = useManagerI18n();
  const {
    contexts = [],
    selectedContextId = null,
    selectedContextKind,
    contextIdForApi,
    requiresContextSelection,
    accessMode,
  } = useExecutionContext();
  const needsContextSelection = requiresContextSelection && !contextIdForApi;
  const isS3User = selectedContextKind === "s3_user";
  const selectedContext = contexts.find((context) => context.id === selectedContextId) ?? null;
  const createManagedPolicyUnsupported = selectedContext?.endpoint_provider === "ceph";
  const canCreateManagedPolicy = !needsContextSelection && !isS3User && !createManagedPolicyUnsupported;
  const {
    error,
    items: policies,
    load,
    loading,
    setError,
    setItems: setPolicies,
    setLoading,
    search: policyFilter,
    setSearch: setPolicyFilter,
    page,
    pageSize,
    setPageSize,
    canPrevious,
    canNext,
    previousPage,
    nextPage,
  } = useManagerIamCursorCollection(listIamPoliciesPage, { includeDetails: true });
  const {
    draft: policyDraft,
    setDraft: setPolicyDraft,
    accept: acceptPolicyDraft,
    dirty: policyDraftDirty,
  } = useSettingsDraft<PolicyDraft>(createPolicyDraft);
  const { advancedName, documentText } = policyDraft;
  const [showCreateForm, setShowCreateForm] = useState(false);
  const [creating, setCreating] = useState(false);
  const [validationAttempted, setValidationAttempted] = useState(false);
  const policyTableColumns: Array<DataTableColumn<IamPolicy>> = [
    { id: "name", label: text("Name"), primary: true, mobileRole: "primary", render: (policy) => policy.name },
    { id: "arn", label: "ARN", render: (policy) => policy.arn },
    { id: "version", label: text("Version"), render: (policy) => policy.default_version_id ?? "-" },
  ];
  let parsedDocument: Record<string, unknown> | undefined;
  let documentError: string | undefined;
  try {
    parsedDocument = JSON.parse(documentText);
  } catch {
    documentError = "Policy document must be valid JSON.";
  }
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  useEffect(() => {
    if (needsContextSelection) {
      setPolicies([]);
      setLoading(false);
      return;
    }
    load(contextIdForApi);
  }, [contextIdForApi, needsContextSelection, accessMode, load, setLoading, setPolicies]);

  const nameFormatError = iamNameFormatError(advancedName.trim(), "policy");

  const handleAdvancedCreate = async (e: FormEvent) => {
    e.preventDefault();
    if (needsContextSelection || isS3User || creating) return;
    setValidationAttempted(true);
    if (!advancedName.trim() || nameFormatError || documentError) {
      focusFirstInvalidField(e.currentTarget as HTMLFormElement);
      return;
    }
    setCreating(true);
    setError(null);
    setActionMessage(null);
    try {
      await createIamPolicy(contextIdForApi, advancedName.trim(), parsedDocument!);
      acceptPolicyDraft(createPolicyDraft());
      setShowCreateForm(false);
      setActionMessage(text("Policy created"));
      await load(contextIdForApi);
    } catch (err) {
      setError(extractApiError(err, "Unexpected error"));
    } finally {
      setCreating(false);
    }
  };

  const openCreateForm = () => {
    setError(null);
    setValidationAttempted(false);
    acceptPolicyDraft(policyDraft);
    setShowCreateForm(true);
  };

  const closeCreateForm = () => {
    setShowCreateForm(false);
    acceptPolicyDraft(createPolicyDraft());
  };

  const filteredPolicies = policies;
  const filteredTableStatus = resolveListTableStatus({
    loading,
    error,
    rowCount: filteredPolicies.length,
  });

  return (
    <div className={workflowPageHostClass(showCreateForm)}>
      <PageHeader actionPresentation="listing"
        title={text("IAM Policies")}
        description={text("List and create Ceph IAM policies for the selected context.")}
        breadcrumbs={managerPageBreadcrumbs(text, "policies")}
        actions={
          canCreateManagedPolicy
            ? [
                {
                  label: text("Create policy"),
                  onClick: openCreateForm,
                },
              ]
            : []
        }
      />

      {actionMessage && <PageBanner tone="success">{actionMessage}</PageBanner>}
      {!showCreateForm && error && filteredTableStatus !== "error" && <PageBanner tone="error">{text(error)}</PageBanner>}
      {createManagedPolicyUnsupported && (
        <PageBanner tone="info">
          {text("This Ceph endpoint does not support creating managed IAM policies. Attach an existing managed policy or use inline policies on users, groups, and roles.")}
        </PageBanner>
      )}

      {needsContextSelection ? (
        <PageEmptyState
          title={text("Select a context before managing IAM policies")}
          description={text("Policies are created inside an execution context. Choose a context to list, create, and attach managed IAM policies.")}
          primaryAction={{ label: text("Open dashboard"), to: "/manager" }}
          tone="warning"
        />
      ) : isS3User ? (
        <PageEmptyState
          title={text("IAM policies are unavailable for managed S3 user contexts")}
          description={text("Switch to an RGW account or S3 connection context to manage reusable IAM policies.")}
          primaryAction={{ label: text("Open buckets"), to: "/manager/buckets" }}
          tone="warning"
        />
      ) : (
        <ListPageSection variant="page"
            title={text("Policies")}
            countLabel={text("{count} shown on this page", { count: filteredPolicies.length })}
            search={
              <ManagerToolbarSearch
                value={policyFilter}
                onChange={setPolicyFilter}
                placeholder={text("Search by name or ARN")}
              />
            }
        >
          <DataTableShell
            columns={policyTableColumns}
            rows={filteredPolicies}
            rowKey={(policy) => policy.arn}
            status={filteredTableStatus}
            loadingMessage={text("Loading policies...")}
            errorMessage={error ? text(error) : text("Unable to load policies.")}
            emptyMessage={text("No policies.")}
            responsiveCards
            compactMobile
            tableLayout="fixed"
          />
          <IamCursorPaginationControls
            page={page}
            pageSize={pageSize}
            canPrevious={canPrevious}
            canNext={canNext}
            disabled={loading}
            onPrevious={previousPage}
            onNext={nextPage}
            onPageSizeChange={setPageSize}
          />
        </ListPageSection>
      )}

      {showCreateForm && (
        <SettingsWorkflowForm
          title={text("Create IAM policy")}
          description={text("Create a reusable IAM policy from its JSON document.")}
          breadcrumbs={managerPageBreadcrumbs(text, "policies", { label: text("Create") })}
          backLabel={text("Back to policies")}
          onClose={closeCreateForm}
          contentVariant="plain"
          dirty={policyDraftDirty}
          error={error} onSubmit={handleAdvancedCreate}
          busy={creating} disabled={needsContextSelection || isS3User}
          submitLabel={text("Create policy")} busyLabel={text("Creating...")}
        >
          <SettingsSection title={text("Identity")} presentation="compact">
            <div className="settings-fields">
              <UiInput label={text("Policy name")} required value={advancedName} onChange={(event) => setPolicyDraft((current) => ({ ...current, advancedName: event.target.value }))}
                placeholder={text("Policy name")} error={nameFormatError ? text(nameFormatError!) : validationAttempted && !advancedName.trim() ? text("Policy name is required.") : undefined} />
            </div>
          </SettingsSection>
          <SettingsSection title={text("Policy document")} presentation="compact">
            <div className="settings-fields">
              <SettingsJsonEditor label={text("Policy document (JSON)")} value={documentText} onChange={(value) => setPolicyDraft((current) => ({ ...current, documentText: value }))}
                rows={10} error={validationAttempted ? documentError : undefined}
                hint={text("Provide a valid IAM policy JSON document. You can start from the default template and customize statements.")} />
            </div>
          </SettingsSection>
        </SettingsWorkflowForm>
      )}
    </div>
  );
}
