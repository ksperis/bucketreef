/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { SettingsSection } from "../../components/settings/SettingsLayout";
import { ListActionButton } from "../../components/list/ListControls";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import type { S3ExecutionContextSelector } from "../../api/accountParams";
import { IamPolicy, listIamPoliciesPage } from "../../api/managerIamPolicies";
import { getIamUser } from "../../api/managerIamUsers";
import PageShell from "../../components/PageShell";
import PageBanner from "../../components/PageBanner";
import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { resolveListTableStatus } from "../../components/list/listTableStatus";
import { extractApiError } from "../../utils/apiError";
import { decodeRouteValue } from "../../utils/routeValues";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import InlinePolicyEditor from "./InlinePolicyEditor";
import ManagerIamAssociationPicker, {
  type ManagerIamAssociationFailure,
  type ManagerIamAssociationPickerItem,
} from "./ManagerIamAssociationPicker";
import { useExecutionContext } from "./ExecutionContextProvider";
import { managerPageBreadcrumbs } from "./managerBreadcrumbs";
import { useManagerI18n } from "./managerI18n";
import { isPortalManagedIamGroup } from "./portalManagedIamGroups";
import { canManageIamUserPermissions } from "./iamUserPermissions";
import { useManagerIamCursorCollection } from "./useManagerIamCursorCollection";

type ManagerPolicyEntityType = "user" | "group" | "role";

type PageAction = {
  label: string;
  to?: string;
  onClick?: () => void;
  variant?: "ghost" | "secondary" | "primary" | "danger";
};

type ManagerEntityPoliciesPageProps = {
  entityType: ManagerPolicyEntityType;
  routeParam: "userName" | "groupName" | "roleName";
  listPoliciesForEntity: (contextId: S3ExecutionContextSelector, entityName: string) => Promise<IamPolicy[]>;
  attachPolicyToEntity: (contextId: S3ExecutionContextSelector, entityName: string, policy: IamPolicy) => Promise<IamPolicy>;
  detachPolicyFromEntity: (contextId: S3ExecutionContextSelector, entityName: string, policyArn: string) => Promise<void>;
  listInlinePoliciesForEntity: (contextId: S3ExecutionContextSelector, entityName: string) => Promise<{ name: string; document: Record<string, unknown> }[]>;
  putInlinePolicyForEntity: (
    contextId: S3ExecutionContextSelector,
    entityName: string,
    policyName: string,
    document: Record<string, unknown>
  ) => Promise<{ name: string; document: Record<string, unknown> }>;
  deleteInlinePolicyForEntity: (contextId: S3ExecutionContextSelector, entityName: string, policyName: string) => Promise<void>;
  extraActions?: (entityName: string) => PageAction[];
  embedded?: boolean;
};

type EntityPageConfig = {
  title: string;
  singularLabel: string;
  pluralLabel: string;
  managerRoute: string;
};

const ENTITY_CONFIG: Record<ManagerPolicyEntityType, EntityPageConfig> = {
  user: {
    title: "User policies",
    singularLabel: "user",
    pluralLabel: "users",
    managerRoute: "/manager/users",
  },
  group: {
    title: "Group policies",
    singularLabel: "group",
    pluralLabel: "groups",
    managerRoute: "/manager/groups",
  },
  role: {
    title: "Role policies",
    singularLabel: "role",
    pluralLabel: "roles",
    managerRoute: "/manager/roles",
  },
};

export default function ManagerEntityPoliciesPage(props: ManagerEntityPoliciesPageProps) {
  const rawEntityName = useParams()[props.routeParam];
  const context = useExecutionContext();
  const scope = JSON.stringify([props.entityType, rawEntityName, context.selectedContextKind, context.contextIdForApi, context.requiresContextSelection, context.accessMode]);
  return <ManagerEntityPoliciesContent key={scope} {...props} rawEntityName={rawEntityName} context={context} />;
}

function ManagerEntityPoliciesContent({
  entityType,
  listPoliciesForEntity,
  attachPolicyToEntity,
  detachPolicyFromEntity,
  listInlinePoliciesForEntity,
  putInlinePolicyForEntity,
  deleteInlinePolicyForEntity,
  extraActions,
  embedded = false,
  rawEntityName,
  context,
}: ManagerEntityPoliciesPageProps & { rawEntityName: string | undefined; context: ReturnType<typeof useExecutionContext> }) {
  const { text } = useManagerI18n();
  const config = ENTITY_CONFIG[entityType];
  const singularLabel = text(config.singularLabel);
  const pluralLabel = text(config.pluralLabel);
  const parentPageId = {
    user: "users",
    group: "groups",
    role: "roles",
  } as const;
  const { selectedContextKind, contextIdForApi, requiresContextSelection, namingValidationProfile } = context;
  const needsContextSelection = requiresContextSelection && !contextIdForApi;
  const isS3User = selectedContextKind === "s3_user";

  const [attached, setAttached] = useState<IamPolicy[]>([]);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [selectedPolicies, setSelectedPolicies] = useState<IamPolicy[]>([]);
  const [associationFailures, setAssociationFailures] = useState<ManagerIamAssociationFailure[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [inlineRefreshToken, setInlineRefreshToken] = useState(0);
  const policyConfirmation = useConfirmActionDialog();
  const availablePolicies = useManagerIamCursorCollection(listIamPoliciesPage);

  const decodedEntity = decodeRouteValue(rawEntityName);
  const [userPermissionsEditable, setUserPermissionsEditable] = useState<boolean | null>(null);
  const loadRequest = useRef(0);
  const managedGroup = entityType === "group" && isPortalManagedIamGroup(decodedEntity);
  const managedUser = entityType === "user" && userPermissionsEditable === false;
  const mutationLocked = managedGroup || (entityType === "user" && userPermissionsEditable !== true);

  const load = useCallback(async (contextId: S3ExecutionContextSelector, entityName: string) => {
    const request = ++loadRequest.current;
    setLoading(true);
    setError(null);
    setUserPermissionsEditable(null);
    const [policies, principal] = await Promise.allSettled([
      listPoliciesForEntity(contextId, entityName),
      entityType === "user" ? getIamUser(contextId, entityName) : Promise.resolve(null),
    ]);
    if (request !== loadRequest.current) return;
    if (policies.status === "fulfilled") {
      setAttached(policies.value);
    } else {
      setError(extractApiError(policies.reason, text("Unexpected error")));
    }
    if (principal.status === "fulfilled" && principal.value) {
      setUserPermissionsEditable(canManageIamUserPermissions(principal.value));
    } else if (principal.status === "rejected") {
      setError(extractApiError(principal.reason, text("Unexpected error")));
    }
    setLoading(false);
  }, [entityType, listPoliciesForEntity, text]);

  useEffect(() => {
    if (!isS3User && !needsContextSelection && rawEntityName) {
      void load(contextIdForApi, rawEntityName);
    }
    return () => { loadRequest.current += 1; };
  }, [contextIdForApi, isS3User, load, needsContextSelection, rawEntityName]);

  const handleRefresh = () => {
    if (needsContextSelection || !rawEntityName) return;
    load(contextIdForApi, rawEntityName);
    setInlineRefreshToken((current) => current + 1);
  };

  const availablePolicyItems = useMemo(
    () => availablePolicies.items.filter((policy) => !attached.some((candidate) => candidate.arn === policy.arn)),
    [attached, availablePolicies.items],
  );

  const openPicker = () => {
    if (mutationLocked) return;
    setSelectedPolicies([]);
    setAssociationFailures([]);
    setActionMessage(null);
    setPickerOpen(true);
    availablePolicies.load(contextIdForApi);
  };

  const closePicker = () => {
    if (busy === "attach") return;
    setPickerOpen(false);
    setSelectedPolicies([]);
    setAssociationFailures([]);
  };

  const togglePolicy = (item: ManagerIamAssociationPickerItem, checked: boolean) => {
    if (checked) {
      const policy = availablePolicyItems.find((candidate) => candidate.arn === item.id);
      if (policy) setSelectedPolicies((current) => [...current.filter((candidate) => candidate.arn !== policy.arn), policy]);
      return;
    }
    setSelectedPolicies((current) => current.filter((policy) => policy.arn !== item.id));
  };

  const handleAttach = async () => {
    if (mutationLocked || needsContextSelection || !rawEntityName || selectedPolicies.length === 0 || busy !== null || loading) return;
    setBusy("attach");
    setError(null);
    setActionMessage(null);
    setAssociationFailures([]);
    const results = await Promise.all(selectedPolicies.map(async (policy) => {
      try {
        await attachPolicyToEntity(contextIdForApi, rawEntityName, policy);
        return { policy, error: null };
      } catch (err) {
        return { policy, error: extractApiError(err, text("Unexpected error")) };
      }
    }));
    const failures = results.filter((result) => result.error !== null);
    await load(contextIdForApi, rawEntityName);
    setBusy(null);
    if (failures.length === 0) {
      setPickerOpen(false);
      setSelectedPolicies([]);
      setActionMessage(text("Policies attached"));
      return;
    }
    setSelectedPolicies(failures.map((result) => result.policy));
    setAssociationFailures(failures.map((result) => ({
      id: result.policy.arn,
      label: result.policy.name,
      message: result.error ?? text("Unexpected error"),
    })));
  };

  const detachPolicy = async (policyArn: string) => {
    if (mutationLocked || needsContextSelection || !rawEntityName) return;
    setBusy(policyArn);
    setError(null);
    setActionMessage(null);
    try {
      await detachPolicyFromEntity(contextIdForApi, rawEntityName, policyArn);
      await load(contextIdForApi, rawEntityName);
      setActionMessage(text("Policy detached"));
    } catch (err) {
      setError(extractApiError(err, text("Unexpected error")));
    } finally {
      setBusy(null);
    }
  };

  const handleDetach = (policyArn: string) => {
    if (mutationLocked) return;
    policyConfirmation.requestConfirmation({
      title: text("Detach managed policy?"),
      description: text("Remove this managed policy from the selected {entity}.", { entity: singularLabel }),
      confirmLabel: text("Detach policy"),
      details: [
        { label: singularLabel, value: decodedEntity },
        { label: text("Policy ARN"), value: policyArn, mono: true },
      ],
      impacts: [text("Permissions granted only by this policy will no longer apply to the {entity}.", { entity: singularLabel })],
      onConfirm: () => detachPolicy(policyArn),
    });
  };

  const loadInlinePolicies = useCallback(async () => {
    if (!rawEntityName || needsContextSelection) return [];
    return listInlinePoliciesForEntity(contextIdForApi, rawEntityName);
  }, [contextIdForApi, listInlinePoliciesForEntity, needsContextSelection, rawEntityName]);

  const saveInlinePolicy = async (name: string, document: Record<string, unknown>) => {
    if (mutationLocked || !rawEntityName) return;
    await putInlinePolicyForEntity(contextIdForApi, rawEntityName, name, document);
  };

  const removeInlinePolicy = async (name: string) => {
    if (mutationLocked || !rawEntityName) return;
    await deleteInlinePolicyForEntity(contextIdForApi, rawEntityName, name);
  };

  if (isS3User) {
    if (embedded) {
      return (
        <PageBanner tone="info">
          {text("IAM {entities} are not available for standalone S3 users. Select an S3 Account to continue.", { entities: pluralLabel })}
        </PageBanner>
      );
    }
    return (
      <PageShell actionPresentation="listing"
          title={text(config.title)}
          description={text("Attach/detach IAM policies for a specific {entity}.", { entity: singularLabel })}
          breadcrumbs={managerPageBreadcrumbs(text, parentPageId[entityType], { label: text("Policies") })}
      >
        <PageBanner tone="info">
          {text("IAM {entities} are not available for standalone S3 users. Select an S3 Account to continue.", { entities: pluralLabel })}
        </PageBanner>
      </PageShell>
    );
  }

  if (!rawEntityName) {
    return <div className="ui-body text-slate-600">{text("{entity} not specified.", { entity: singularLabel })}</div>;
  }

  if (needsContextSelection) {
    return <div className="ui-body text-slate-600">{text("Select a context before managing {entities}.", { entities: pluralLabel })}</div>;
  }

  const tableStatus = resolveListTableStatus({ loading, error, rowCount: attached.length });
  const attachedPolicyColumns: Array<DataTableColumn<IamPolicy>> = [
    {
      id: "policy",
      label: text("Policy"),
      primary: true,
      render: (policy) => policy.name,
    },
    {
      id: "arn",
      label: text("ARN"),
      cellClassName: "break-all font-mono text-[11px]",
      render: (policy) => policy.arn,
    },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      render: (policy) => (
        <ListActionButton variant="danger"
          type="button"
          onClick={() => handleDetach(policy.arn)}
          disabled={mutationLocked || busy === policy.arn}
        >
          {text(busy === policy.arn ? "Detaching..." : "Detach")}
        </ListActionButton>
      ),
    },
  ];

  const detailLine =
    entityType === "role"
      ? (
        <>
          {text("Attach/detach policies for role")} <span className="font-semibold text-slate-700 dark:text-slate-100 [overflow-wrap:anywhere]">{decodedEntity}</span>.
        </>
      )
      : (
        <>
          {text("Attach/detach policies for")} <span className="font-semibold text-slate-700 dark:text-slate-100 [overflow-wrap:anywhere]">{decodedEntity}</span>.
        </>
      );

  const content = <>
      {managedGroup && <PageBanner tone="info">{text("Managed by Portal")}</PageBanner>}
      {managedUser && <PageBanner tone="info">{text("Managed by BucketReef")}</PageBanner>}
      {error && <PageBanner tone="error">{text(error)}</PageBanner>}
      {actionMessage && <PageBanner tone="success">{actionMessage}</PageBanner>}
      <div className="settings-compact settings-stack">
        <InlinePolicyEditor
          entityType={entityType}
          namingValidationProfile={namingValidationProfile}
          entityLabel={singularLabel}
          entityName={decodedEntity}
          loadPolicies={loadInlinePolicies}
          savePolicy={saveInlinePolicy}
          deletePolicy={removeInlinePolicy}
          disabled={needsContextSelection}
          readOnly={mutationLocked}
          disabledReason={text("Select a context before editing {entity} inline policies.", { entity: singularLabel })}
          refreshToken={inlineRefreshToken}
          key={`${config.singularLabel}-inline-${contextIdForApi ?? "none"}-${rawEntityName ?? ""}`}
        />

        <SettingsSection
          presentation="compact"
          title={text("Managed policies")}
          description={`${text("Attach/detach managed policies for this {entity}.", { entity: singularLabel })} ${text("Associated: {count}", { count: attached.length })}`}
        >
          <div className="settings-stack">
            <div className="flex justify-end">
              <ListActionButton type="button" onClick={openPicker} disabled={mutationLocked || pickerOpen || busy !== null || loading}>
                {text("Attach policies")}
              </ListActionButton>
            </div>
            {pickerOpen && !mutationLocked ? (
              <ManagerIamAssociationPicker
                title={text("Attach policies")}
                searchLabel={text("Search policies")}
                searchPlaceholder={text("Search policies by name or ARN")}
                emptyMessage={availablePolicies.search.trim()
                  ? text("No matching policies.")
                  : text("No IAM policies available to attach to this {entity}.", { entity: singularLabel })}
                items={availablePolicyItems.map((policy) => ({ id: policy.arn, label: policy.name, secondary: policy.arn }))}
                selectedIds={selectedPolicies.map((policy) => policy.arn)}
                search={availablePolicies.search}
                loading={availablePolicies.loading}
                error={availablePolicies.error}
                failures={associationFailures}
                page={availablePolicies.page}
                pageSize={availablePolicies.pageSize}
                canPrevious={availablePolicies.canPrevious}
                canNext={availablePolicies.canNext}
                submitting={busy === "attach"}
                submitLabel={text("Attach")}
                onSearchChange={availablePolicies.setSearch}
                onToggle={togglePolicy}
                onPreviousPage={availablePolicies.previousPage}
                onNextPage={availablePolicies.nextPage}
                onCancel={closePicker}
                onSubmit={() => void handleAttach()}
              />
            ) : null}
            <DataTableShell
              columns={attachedPolicyColumns}
              rows={attached}
              rowKey={(policy) => policy.arn}
              status={tableStatus}
              loadingMessage={text("Loading policies...")}
              errorMessage={text("Unable to load policies.")}
              emptyMessage={text("No attached policies.")}
              tableClassName="ui-data-table"
              responsiveCards
            />
            <p className="settings-description">{text("Policies must be created first in the Policies tab.")}</p>
          </div>
        </SettingsSection>
      </div>
      {policyConfirmation.confirmationDialog}
    </>;

  if (embedded) return <div className="space-y-4">{content}</div>;

  return (
    <PageShell actionPresentation="listing"
      title={text(config.title)}
      description={detailLine}
      breadcrumbs={managerPageBreadcrumbs(
        text,
        parentPageId[entityType],
        { label: decodedEntity },
        { label: text("Policies") },
      )}
      actions={[
        { label: text("← Back to {entities}", { entities: pluralLabel }), to: config.managerRoute, variant: "ghost" },
        ...(extraActions?.(decodedEntity) ?? []),
        { label: text("Refresh"), onClick: handleRefresh, variant: "ghost" },
      ]}
    >

      {content}
    </PageShell>
  );
}
