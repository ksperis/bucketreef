/*
 * Copyright (c) 2025 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import ManagerManagedAccessSource from "./ManagerManagedAccessSource";
import { ListActions, ListBadge, ListActionButton } from "../../components/list/ListControls";
import { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { S3ExecutionContextSelector } from "../../api/accountParams";
import type { AccessKeyMetadataInput } from "../../api/accessKeyContracts";
import {
  AccessKey,
  createIamAccessKey,
  getIamUser,
  deleteIamAccessKey,
  listIamAccessKeys,
  updateIamAccessKeyMetadata,
  updateIamAccessKeyStatus,
} from "../../api/managerIamUsers";
import { useExecutionContext } from "./ExecutionContextProvider";
import { managerPageBreadcrumbs } from "./managerBreadcrumbs";
import ListPageSection from "../../components/list/ListPageSection";
import OneTimeSecretPanel from "../../components/OneTimeSecretPanel";
import PageBanner from "../../components/PageBanner";
import PageShell from "../../components/PageShell";
import DataTableShell, { type DataTableColumn } from "../../components/list/DataTableShell";
import { resolveListTableStatus } from "../../components/list/listTableStatus";

import { cx } from "../../components/ui/styles";
import { extractApiError } from "../../utils/apiError";
import { formatLocalDateTime } from "../../utils/dateTime";
import { decodeRouteValue } from "../../utils/routeValues";
import { useConfirmActionDialog } from "../../components/useConfirmActionDialog";
import AccessKeyMetadataDialog from "./AccessKeyMetadataDialog";
import AccessKeyExpirationStatus, { accessKeyExpirationIsPast } from "./AccessKeyExpirationStatus";
import { useManagerI18n } from "./managerI18n";

export default function ManagerUserKeysPage({ embedded = false }: { embedded?: boolean }) {
  const { text, intlLocale } = useManagerI18n();
  const { userName } = useParams<{ userName: string }>();
  const {
    selectedContextKind,
    contextIdForApi,
    requiresContextSelection,
    accessMode,
    managerAccessKeyMetadataEnabled,
    managerAccessKeyExpirationEnabled,
  } = useExecutionContext();
  const needsContextSelection = requiresContextSelection && !contextIdForApi;
  const isS3User = selectedContextKind === "s3_user";
  const [identity, setIdentity] = useState<{ context: S3ExecutionContextSelector; name: string; managed: boolean } | null>(null);
  const identityLocked = identity === null || identity.context !== contextIdForApi || identity.name !== userName || identity.managed;
  const [keys, setKeys] = useState<AccessKey[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [createdKey, setCreatedKey] = useState<AccessKey | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [metadataDialog, setMetadataDialog] = useState<{ mode: "create" | "edit"; key?: AccessKey } | null>(null);
  const [metadataError, setMetadataError] = useState<string | null>(null);
  const keyConfirmation = useConfirmActionDialog();

  const isKeyActive = (key: AccessKey): boolean => {
    if (key.status) {
      const normalized = key.status.toLowerCase();
      if (["inactive", "disabled", "suspended"].includes(normalized)) return false;
      if (["active", "enabled"].includes(normalized)) return true;
    }
    return true;
  };

  const load = useCallback(async (contextId: S3ExecutionContextSelector, targetUser: string) => {
    setLoading(true);
    setError(null);
    try {
      const [data, principal] = await Promise.all([listIamAccessKeys(contextId, targetUser), getIamUser(contextId, targetUser)]);
      setIdentity({ context: contextId, name: targetUser, managed: Boolean(principal.is_bucketreef_managed) });
      setKeys(data);
    } catch (err) {
      setError(extractApiError(err, "Unexpected error"));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (needsContextSelection || isS3User) {
      setIdentity(null);
      setKeys([]);
      setLoading(false);
      return;
    }
    if (userName) {
      load(contextIdForApi, userName);
    }
  }, [contextIdForApi, needsContextSelection, isS3User, userName, accessMode, load]);

  const createKey = async (metadata?: AccessKeyMetadataInput) => {
    if (identityLocked || needsContextSelection || !userName) return;
    setBusy("create");
    setError(null);
    setActionMessage(null);
    try {
      const key = metadata
        ? await createIamAccessKey(contextIdForApi, userName, metadata)
        : await createIamAccessKey(contextIdForApi, userName);
      setCreatedKey(key);
      await load(contextIdForApi, userName);
      setActionMessage(text("Access key created"));
      setMetadataDialog(null);
      setMetadataError(null);
    } catch (err) {
      const message = extractApiError(err, "Unexpected error");
      if (metadataDialog) setMetadataError(message);
      else setError(message);
    } finally {
      setBusy(null);
    }
  };

  const handleCreateKey = () => {
    if (identityLocked) return;
    if (managerAccessKeyMetadataEnabled || managerAccessKeyExpirationEnabled) {
      setMetadataError(null);
      setMetadataDialog({ mode: "create" });
      return;
    }
    void createKey();
  };

  const saveMetadata = async (metadata: AccessKeyMetadataInput) => {
    if (!userName || metadataDialog?.mode !== "edit" || !metadataDialog.key) return;
    const key = metadataDialog.key;
    setBusy(`metadata:${key.access_key_id}`);
    setMetadataError(null);
    try {
      await updateIamAccessKeyMetadata(contextIdForApi, userName, key.access_key_id, metadata);
      await load(contextIdForApi, userName);
      setMetadataDialog(null);
      setActionMessage(text("Access-key details updated"));
    } catch (err) {
      setMetadataError(extractApiError(err, "Unexpected error"));
    } finally {
      setBusy(null);
    }
  };

  const deleteKey = async (keyId: string) => {
    if (identityLocked || needsContextSelection || !userName) return;
    setBusy(`delete:${keyId}`);
    setError(null);
    setActionMessage(null);
    try {
      await deleteIamAccessKey(contextIdForApi, userName, keyId);
      await load(contextIdForApi, userName);
      setActionMessage(text("Access key deleted"));
    } catch (err) {
      setError(extractApiError(err, "Unexpected error"));
    } finally {
      setBusy(null);
    }
  };

  const toggleKey = async (keyId: string, nextActive: boolean) => {
    if (identityLocked || needsContextSelection || !userName) return;
    setBusy(`toggle:${keyId}`);
    setError(null);
    setActionMessage(null);
    try {
      await updateIamAccessKeyStatus(contextIdForApi, userName, keyId, nextActive);
      await load(contextIdForApi, userName);
      setActionMessage(text(nextActive ? "Access key enabled" : "Access key disabled"));
    } catch (err) {
      setError(extractApiError(err, "Unexpected error"));
    } finally {
      setBusy(null);
    }
  };

  const handleDeleteKey = (keyId: string) => {
    keyConfirmation.requestConfirmation({
      title: text("Delete IAM access key?"),
      description: text("Permanently remove this access key from the IAM user."),
      confirmLabel: text("Delete key"),
      cancelLabel: text("Cancel"),
      processingLabel: text("Processing..."),
      impactLabel: text("Impact"),
      closeLabel: text("Close modal"),
      details: [
        { label: text("User"), value: pageTitle },
        { label: text("Access key"), value: keyId, mono: true },
      ],
      impacts: [text("Applications using this key will immediately lose access.")],
      onConfirm: () => deleteKey(keyId),
    });
  };

  const handleToggleKey = (keyId: string, nextActive: boolean) => {
    if (nextActive) {
      void toggleKey(keyId, true);
      return;
    }
    keyConfirmation.requestConfirmation({
      title: text("Disable IAM access key?"),
      description: text("Temporarily prevent this access key from authenticating."),
      confirmLabel: text("Disable key"),
      cancelLabel: text("Cancel"),
      processingLabel: text("Processing..."),
      impactLabel: text("Impact"),
      closeLabel: text("Close modal"),
      details: [
        { label: text("User"), value: pageTitle },
        { label: text("Access key"), value: keyId, mono: true },
      ],
      impacts: [text("Applications using this key will lose access until the key is enabled again.")],
      onConfirm: () => toggleKey(keyId, false),
    });
  };

  const pageTitle = decodeRouteValue(userName);

  const tableStatus = resolveListTableStatus({
    loading,
    error,
    rowCount: keys.length,
  });
  const showExpirationColumn = Boolean(managerAccessKeyExpirationEnabled || keys.some((key) => key.expires_at));
  const keyTableColumns: Array<DataTableColumn<AccessKey>> = [
    {
      id: "access-key",
      label: text("Access key"),
      primary: true,
      mobileRole: "primary",
      cellClassName: "font-mono",
      render: (key) => (
        <div className="min-w-0">
        <div className="ui-wrap-row">
          <span>{key.access_key_id}</span>
          {key.is_private_access_managed && (
            <ListBadge tone="neutral" title={text("Managed personal access key")}>
              {text("Personal access")}
            </ListBadge>
          )}
        </div>
        <ManagerManagedAccessSource source={key.management_source} owner={key.management_owner} />
        </div>
      ),
    },
    ...(managerAccessKeyMetadataEnabled ? [{
      id: "details",
      label: text("Name / notes"),
      render: (key: AccessKey) => (
        <div className="min-w-0">
          <div className="font-medium text-[var(--ui-text)]">{key.name || "—"}</div>
          {key.notes && <div className="mt-0.5 line-clamp-2 text-sm text-[var(--ui-text-muted)]">{key.notes}</div>}
        </div>
      ),
    } satisfies DataTableColumn<AccessKey>] : []),
    {
      id: "status",
      label: text("Status"),
      cellClassName: "text-slate-700 dark:text-slate-200",
      render: (key) => text(key.status ?? (isKeyActive(key) ? "Active" : "Inactive")),
    },
    ...(showExpirationColumn ? [{
      id: "expiration",
      label: text("Expiration"),
      render: (key: AccessKey) => (
        <AccessKeyExpirationStatus
          expiresAt={key.expires_at}
          state={key.expiration_state}
          error={key.expiration_last_error}
        />
      ),
    } satisfies DataTableColumn<AccessKey>] : []),
    { id: "created", label: text("Created on"), render: (key) => formatLocalDateTime(key.created_at, intlLocale) },
    {
      id: "actions",
      label: text("Actions"),
      align: "right",
      mobileRole: "actions",
      render: (key) => {
        const active = isKeyActive(key);
        const managed = identityLocked || Boolean(key.management_source);
        const expirationPast = accessKeyExpirationIsPast(key.expires_at);
        const canEditDetails = !managed && Boolean(managerAccessKeyMetadataEnabled || managerAccessKeyExpirationEnabled);
        return (
          <ListActions>
            {canEditDetails && (
              <ListActionButton
                type="button"
                onClick={() => {
                  setMetadataError(null);
                  setMetadataDialog({ mode: "edit", key });
                }}
                disabled={Boolean(busy)}
              >
                {text(busy === `metadata:${key.access_key_id}` ? "Saving..." : "Edit details")}
              </ListActionButton>
            )}
            <ListActionButton
              type="button"
              onClick={() => handleToggleKey(key.access_key_id, !active)}
              disabled={Boolean(busy) || managed || (!active && expirationPast)}
              title={(!active && expirationPast)
                  ? text("Remove or move the expired access-key expiration before enabling this key")
                  : undefined}
            >
              {text(busy === `toggle:${key.access_key_id}` ? "Saving..." : active ? "Disable" : "Enable")}
            </ListActionButton>
            <ListActionButton
              type="button"
              onClick={() => handleDeleteKey(key.access_key_id)}
               variant="danger"
              disabled={Boolean(busy) || managed}
            >
              {text(busy === `delete:${key.access_key_id}` ? "Deleting..." : "Delete")}
            </ListActionButton>
          </ListActions>
        );
      },
    },
  ];

  if (isS3User) {
    if (embedded) {
      return <PageBanner tone="info">{text("IAM users are not available for standalone S3 users. Select an S3 Account to continue.")}</PageBanner>;
    }
    return (
      <PageShell actionPresentation="listing"
          title={text("User access keys")}
          description={text("Rotate IAM access keys for a specific user.")}
          breadcrumbs={managerPageBreadcrumbs(text, "users", { label: text("Access keys") })}
      >
        <PageBanner tone="info">{text("IAM users are not available for standalone S3 users. Select an S3 Account to continue.")}</PageBanner>
      </PageShell>
    );
  }

  if (!userName) {
    return <div className="ui-body text-slate-600">{text("User not specified.")}</div>;
  }

  if (needsContextSelection) {
    return <div className="ui-body text-slate-600">{text("Select a context before managing keys.")}</div>;
  }

  const content = <>
      {error && tableStatus !== "error" && <PageBanner tone="error">{text(error)}</PageBanner>}
      {actionMessage && <PageBanner tone="success">{actionMessage}</PageBanner>}

      {createdKey && createdKey.secret_access_key && (
        <OneTimeSecretPanel
          title={text("Key created for {user}", { user: pageTitle })}
          description={text("The secret is shown only once.")}
          badge={text("Copy these values now")}
          values={[
            { label: text("Access key"), value: createdKey.access_key_id, copyLabel: text("Copy") },
            { label: text("Secret key"), value: createdKey.secret_access_key, copyLabel: text("Copy") },
          ]}
        />
      )}

      <ListPageSection variant="page"
          inlineMobileControls={embedded}
          title={text("Keys")}
          countLabel={text(keys.length === 1 ? "{count} key" : "{count} keys", { count: keys.length })}
          actions={embedded ? (
            <ListActionButton type="button" onClick={handleCreateKey} disabled={identityLocked || busy === "create"}>
              {text(busy === "create" ? "Creating..." : "New key")}
            </ListActionButton>
          ) : undefined}
      >
        <DataTableShell
          responsiveCards
          columns={keyTableColumns}
          rows={keys}
          rowKey={(key) => key.access_key_id}
          rowClassName={(key) =>
            cx("hover:bg-slate-50 dark:hover:bg-slate-800/50", !isKeyActive(key) && "bg-slate-50/70 dark:bg-slate-900/40")
          }
          status={tableStatus}
          loadingMessage={text("Loading keys...")}
          errorMessage={error ? text(error) : text("Unable to load keys.")}
          emptyMessage={text("No keys for this user.")}
        />
      </ListPageSection>

      {keyConfirmation.confirmationDialog}
      {metadataDialog && (
        <AccessKeyMetadataDialog
          mode={metadataDialog.mode}
          initial={metadataDialog.key ? {
            name: metadataDialog.key.name,
            notes: metadataDialog.key.notes,
            expires_at: metadataDialog.key.expires_at,
          } : undefined}
          metadataEnabled={Boolean(managerAccessKeyMetadataEnabled)}
          expirationEnabled={Boolean(
            managerAccessKeyExpirationEnabled && metadataDialog.key?.management_source !== "portal"
          )}
          busy={busy === "create" || busy?.startsWith("metadata:") === true}
          error={metadataError}
          onClose={() => {
            if (busy) return;
            setMetadataDialog(null);
            setMetadataError(null);
          }}
          onSubmit={metadataDialog.mode === "create" ? createKey : saveMetadata}
        />
      )}
    </>;

  if (embedded) return <div className="space-y-4">{content}</div>;

  return (
    <PageShell actionPresentation="listing"
      title={text("IAM access keys")}
      description={
        <>
          {text("Manage access keys for")} <span className="font-semibold text-slate-700 dark:text-slate-100">{pageTitle}</span>.
        </>
      }
      breadcrumbs={managerPageBreadcrumbs(text, "users",
        { label: pageTitle },
        { label: text("Access keys") },
      )}
      actions={[
        { label: text("← Back to users"), to: "/manager/users", variant: "ghost" },
        { label: text("Attached policies"), to: `/manager/users/${encodeURIComponent(pageTitle)}/policies`, variant: "ghost" },
        {
          label: text(busy === "create" ? "Creating..." : "New key"),
          onClick: handleCreateKey,
          disabled: identityLocked || busy === "create",
          variant: "primary",
        },
      ]}
    >

      {content}
    </PageShell>
  );
}
