/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import {
  createManagerMigration,
  getManagerMigration,
  runManagerMigrationPrecheck,
  updateManagerMigration,
  type BucketMigrationDraftRequest,
} from "../../../api/managerMigrations";
import DataTableShell from "../../../components/list/DataTableShell";
import { ListActionButton } from "../../../components/list/ListControls";
import { resolveListTableStatus } from "../../../components/list/listTableStatus";
import PaginationControls from "../../../components/PaginationControls";
import SettingsWorkflowForm from "../../../components/settings/SettingsWorkflowForm";
import { SettingsChoiceRow } from "../../../components/settings/SettingsLayout";
import { WorkflowSection } from "../../../components/WorkflowPage";
import UiCheckboxField from "../../../components/ui/UiCheckboxField";
import UiDetails from "../../../components/ui/UiDetails";
import UiInput from "../../../components/ui/UiInput";
import UiSelect from "../../../components/ui/UiSelect";
import UiInlineMessage from "../../../components/ui/UiInlineMessage";
import { listExecutionContextOptions } from "../../../api/executionContexts";
import usePaginatedOptions from "../../../hooks/usePaginatedOptions";
import { useExecutionContext } from "../ExecutionContextProvider";
import { managerPageBreadcrumbs } from "../managerBreadcrumbs";
import { useManagerSourceBuckets } from "./hooks";
import { isSameS3Endpoint } from "../../../utils/s3Endpoint";
import { extractError } from "./shared";
import { MigrationStages, targetNameError } from "./MigrationWorkflow";
import { useManagerI18n } from "../managerI18n";

export default function ManagerMigrationWizardPage() {
  const { text } = useManagerI18n();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const editId = /^\d+$/.test(params.get("from") ?? "")
    ? Number(params.get("from"))
    : null;
  const { selectedContextId, contexts } = useExecutionContext();
  const [sourceId, setSourceId] = useState(selectedContextId ?? "");
  const {
    sourceBuckets,
    bucketsLoading,
    bucketsError,
    filter,
    setFilter,
    page: sourcePage,
    setPage: setSourcePage,
    pageSize: sourcePageSize,
    setPageSize: setSourcePageSize,
    total: sourceBucketTotal,
  } = useManagerSourceBuckets(sourceId);
  const [targetId, setTargetId] = useState("");
  const loadTargetContexts = useCallback(
    (query: { page?: number; page_size?: number; search?: string }) =>
      listExecutionContextOptions("manager", {
        ...query,
        exclude_id: sourceId || undefined,
        manager_account_admin_only: true,
      }),
    [sourceId],
  );
  const targetContextCatalog = usePaginatedOptions(loadTargetContexts, { initialPageSize: 25 });
  const [selected, setSelected] = useState<string[]>([]);
  const [overrides, setOverrides] = useState<Record<string, string>>({});
  const [prefix, setPrefix] = useState("");
  const [suffix, setSuffix] = useState("");
  const [mode, setMode] = useState<"pre_sync" | "one_shot">("pre_sync");
  const [copySettings, setCopySettings] = useState(false);
  const [lockTarget, setLockTarget] = useState(true);
  const [storageCopy, setStorageCopy] = useState(false);
  const [temporaryGrant, setTemporaryGrant] = useState(false);
  const [revision, setRevision] = useState<number>();
  const [savedId, setSavedId] = useState<number | null>(editId);
  const [loading, setLoading] = useState(Boolean(editId));
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  const [completed, setCompleted] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  const source = contexts.find((entry) => entry.id === sourceId) ?? null;
  const target = contexts.find((entry) => entry.id === targetId) ?? null;
  const targetContextOptions = useMemo(() => {
    const items = [...targetContextCatalog.items];
    if (target && !items.some((entry) => entry.id === target.id)) {
      items.unshift(target);
    }
    return items;
  }, [target, targetContextCatalog.items]);
  const sameEndpoint = isSameS3Endpoint(source?.endpoint_url, target?.endpoint_url);
  const contextChanged = Boolean(sourceId && selectedContextId !== sourceId);
  const translatedTargetNameError = (name: string) => {
    const validationError = targetNameError(name);
    return validationError ? text(validationError) : null;
  };
  const mappings = selected.map((name) => ({
    source_bucket: name,
    target_bucket: overrides[name] ?? `${prefix}${name}${suffix}`,
  }));
  const errors = new Map(
    mappings.map(({ source_bucket, target_bucket }) => [
      source_bucket,
      translatedTargetNameError(target_bucket) ||
        (mappings.filter((entry) => entry.target_bucket === target_bucket)
          .length > 1
          ? text("Each destination name must be unique.")
          : null) ||
        (sameEndpoint && target_bucket === source_bucket
          ? text("Source and destination names must differ on the same storage.")
          : null),
    ]),
  );
  const rows = useMemo(
    () =>
      [
        ...new Set([
          ...sourceBuckets.map((bucket) => bucket.name),
          ...selected,
        ]),
      ].filter((name) => name.toLowerCase().includes(filter.trim().toLowerCase())),
    [sourceBuckets, selected, filter],
  );

  useEffect(() => {
    if (!sourceId && !dirty) setSourceId(selectedContextId ?? "");
  }, [selectedContextId, sourceId, dirty]);
  useEffect(() => {
    if (error) errorRef.current?.focus();
  }, [error]);
  useEffect(() => {
    if (!editId) return;
    let canceled = false;
    getManagerMigration(editId)
      .then((detail) => {
        if (canceled) return;
        if (!detail.available_actions.edit?.enabled)
          throw new Error(
            detail.available_actions.edit?.reason ??
              text("This migration cannot be edited."),
          );
        setSourceId(detail.source_context_id);
        setTargetId(detail.target_context_id);
        setSelected(detail.items.map((item) => item.source_bucket));
        setOverrides(
          Object.fromEntries(
            detail.items.map((item) => [
              item.source_bucket,
              item.target_bucket,
            ]),
          ),
        );
        setMode(detail.mode);
        setCopySettings(detail.copy_bucket_settings);
        setLockTarget(detail.lock_target_writes);
        setStorageCopy(detail.use_same_endpoint_copy);
        setTemporaryGrant(detail.auto_grant_source_read_for_copy);
        setRevision(detail.configuration_revision);
      })
      .catch((failure) => {
        if (!canceled) setError(extractError(failure));
      })
      .finally(() => {
        if (!canceled) setLoading(false);
      });
    return () => {
      canceled = true;
    };
  }, [editId, text]);

  async function submit() {
    setError(null);
    const problem = !sourceId
      ? text("Select a source context.")
      : !targetId
        ? text("Select a destination context.")
        : !selected.length
          ? text("Select at least one bucket.")
          : [...errors.values()].find(Boolean);
    if (problem) {
      setError(problem);
      return;
    }
    if (
      source?.kind === "account" &&
      target?.kind === "account" &&
      (source.manager_role !== "account_administrator" ||
        target.manager_role !== "account_administrator")
    ) {
      setError(
        text("Cross-account migrations require admin access on both source and target account contexts."),
      );
      return;
    }
    setBusy(true);
    try {
      const payload: BucketMigrationDraftRequest = {
        source_context_id: sourceId,
        target_context_id: targetId,
        buckets: mappings,
        mode,
        copy_bucket_settings: copySettings,
        lock_target_writes: lockTarget,
        use_same_endpoint_copy: storageCopy && sameEndpoint,
        auto_grant_source_read_for_copy:
          storageCopy && sameEndpoint && temporaryGrant,
        strong_integrity_check: true,
      };
      let detail;
      if (savedId) {
        if (revision === undefined) {
          throw new Error(text("Reload the draft before saving your changes."));
        }
        detail = await updateManagerMigration(savedId, {
          ...payload,
          configuration_revision: revision,
        });
      } else {
        detail = await createManagerMigration(payload);
      }
      setSavedId(detail.id);
      setRevision(detail.configuration_revision);
      setDirty(false);
      await runManagerMigrationPrecheck(detail.id, false);
      flushSync(() => setCompleted(true));
      navigate(`/manager/migrations/${detail.id}`);
    } catch (failure) {
      setError(extractError(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <SettingsWorkflowForm
      title={editId ? text("Edit draft #{id}", { id: editId }) : text("New migration")}
      description={text("Prepare new destination buckets, check the plan, then choose when to copy and cut over.")}
      breadcrumbs={managerPageBreadcrumbs(text, "migration", { label: text("Prepare") })}
      backLabel={text("Back to migrations")}
      width="wide"
      dirty={dirty}
      busy={busy}
      loading={loading}
      completed={completed}
      disabled={contextChanged || Boolean(editId && !revision)}
      submitLabel={text("Check migration")}
      busyLabel={text("Saving and queuing checks…")}
      onSubmit={submit}
      onClose={(reason) => {
        if (reason !== "navigation") navigate("/manager/migrations");
      }}
    >
      <MigrationStages current={0} />
      <div ref={errorRef} tabIndex={-1} className="outline-none">
        {error && (
          <UiInlineMessage tone="error" role="alert">
            {text(error)}
            {savedId && (
              <>
                {" "}
                {text("Draft #")}{savedId} {text("is saved.")}{" "}
                <Link
                  className="underline"
                  to={`/manager/migrations/${savedId}`}
                >
                  {text("Open checks")}
                </Link>
                .
              </>
            )}
          </UiInlineMessage>
        )}
      </div>
      {targetContextCatalog.error && (
        <UiInlineMessage tone="error">{text(targetContextCatalog.error)}</UiInlineMessage>
      )}
      {contextChanged && (
        <UiInlineMessage tone="warning">
          {text("Your draft still uses")} {source?.display_name ?? sourceId}{text(". Switch back\n          to that source context to continue; your entries are preserved.")}
        </UiInlineMessage>
      )}
      <fieldset
        disabled={busy || loading || contextChanged}
        className="min-w-0 space-y-6"
        onChange={() => setDirty(true)}
      >
        <WorkflowSection title={text("Source and destination")}>
          <div className="grid gap-4 md:grid-cols-2">
            <UiInput
              label={text("Source context")}
              value={source?.display_name ?? sourceId}
              readOnly
            />
            <div className="space-y-2">
              <UiInput
                type="search"
                label={text("Search destination contexts")}
                value={targetContextCatalog.search}
                onChange={(event) => targetContextCatalog.setSearch(event.target.value)}
                size="compact"
              />
              <UiSelect
                label={text("Destination context")}
                value={targetId}
                onChange={(event) => setTargetId(event.target.value)}
                disabled={targetContextCatalog.loading || targetContextOptions.length === 0}
              >
                <option value="">{text("Select a destination")}</option>
                {targetContextOptions.map((entry) => (
                  <option key={entry.id} value={entry.id}>
                    {entry.display_name} ({entry.id})
                  </option>
                ))}
              </UiSelect>
              <PaginationControls
                page={targetContextCatalog.page}
                pageSize={targetContextCatalog.pageSize}
                total={targetContextCatalog.total}
                onPageChange={targetContextCatalog.setPage}
                onPageSizeChange={targetContextCatalog.setPageSize}
                disabled={targetContextCatalog.loading}
              />
            </div>
          </div>
        </WorkflowSection>
        <WorkflowSection
          title={text("Buckets and destination names")}
          description={text("Only new destinations are supported. Edit each name here; removing a selection keeps the other mappings.")}
        >
          <div className="flex flex-wrap items-end gap-3">
            <UiInput
              label={text("Filter source buckets")}
              value={filter}
              onChange={(event) => setFilter(event.target.value)}
              size="compact"
            />
            <ListActionButton
              variant="secondary"
              onClick={() => {
                setSelected([
                  ...new Set([
                    ...selected,
                    ...sourceBuckets.map((bucket) => bucket.name),
                  ]),
                ]);
                setDirty(true);
              }}
            >
              {text("Select page")}
            </ListActionButton>
            <ListActionButton
              variant="secondary"
              onClick={() => {
                setSelected([]);
                setDirty(true);
              }}
            >
              {text("Clear selection")}
            </ListActionButton>
            <span className="ui-caption">
              {selected.length} {text("selected /")} {sourceBucketTotal}
            </span>
          </div>
          <UiDetails>
            <summary className="cursor-pointer ui-caption">
              {text("Optional name prefix and suffix")}
            </summary>
            <div className="mt-3 grid gap-3 md:grid-cols-2">
              <UiInput
                label={text("Prefix")}
                value={prefix}
                onChange={(event) => setPrefix(event.target.value)}
              />
              <UiInput
                label={text("Suffix")}
                value={suffix}
                onChange={(event) => setSuffix(event.target.value)}
              />
            </div>
            <p className="ui-caption mt-2">
              {text("Applies to names that have not been individually edited.")}
            </p>
          </UiDetails>
          <DataTableShell
            rows={rows}
            rowKey={(name) => name}
            responsiveCards
            tableLayout="fixed"
            status={resolveListTableStatus({
              loading: bucketsLoading,
              error: bucketsError,
              rowCount: rows.length,
            })}
            loadingMessage={text("Loading buckets…")}
            errorMessage={bucketsError ?? text("Unable to load buckets.")}
            emptyMessage={text("No matching buckets.")}
            columns={[
              {
                id: "source",
                label: text("Source bucket"),
                primary: true,
                render: (name) => (
                  <UiCheckboxField
                    checked={selected.includes(name)}
                    onChange={(event) =>
                      setSelected((current) =>
                        event.target.checked
                          ? [...current, name]
                          : current.filter((entry) => entry !== name),
                      )
                    }
                    aria-label={`Select ${name}`}
                  >
                    {name}
                  </UiCheckboxField>
                ),
              },
              {
                id: "target",
                label: text("New destination"),
                render: (name) => (
                  <UiInput
                    aria-label={`Destination name for ${name}`}
                    value={overrides[name] ?? `${prefix}${name}${suffix}`}
                    disabled={!selected.includes(name)}
                    error={errors.get(name)}
                    size="compact"
                    onChange={(event) =>
                      setOverrides((current) => ({
                        ...current,
                        [name]: event.target.value,
                      }))
                    }
                  />
                ),
              },
            ]}
          />
          <PaginationControls
            page={sourcePage}
            pageSize={sourcePageSize}
            total={sourceBucketTotal}
            onPageChange={setSourcePage}
            onPageSizeChange={setSourcePageSize}
            disabled={bucketsLoading}
          />
        </WorkflowSection>
        <WorkflowSection
          title={text("Transfer plan")}
          description={text("Pre-copy runs while the source stays writable. You trigger cutover later, after reviewing the interruption. The source is kept read-only after verification.")}
        >
          <UiInlineMessage tone="info">
            {text("Read-only checks run first. Tests that temporarily change source\n            protections require a separate confirmation. No copy starts from\n            this screen.")}
          </UiInlineMessage>
          <UiDetails>
            <summary className="cursor-pointer ui-caption">
              {text("Advanced options")}
            </summary>
            <div className="mt-3 space-y-4">
              <fieldset>
                <legend className="ui-caption font-semibold">
                  {text("When to block source writes")}
                </legend>
                <SettingsChoiceRow
                  type="radio"
                  name="mode"
                  value="pre_sync"
                  title={text("Pre-copy, then manual cutover")}
                  checked={mode === "pre_sync"}
                  onChange={() => setMode("pre_sync")}
                />
                <SettingsChoiceRow
                  type="radio"
                  name="mode"
                  value="one_shot"
                  title={text("Immediate migration")}
                  description={text("Blocks source writes from the start. You must confirm the interruption before copying.")}
                  checked={mode === "one_shot"}
                  onChange={() => setMode("one_shot")}
                />
              </fieldset>
              <fieldset>
                <legend className="ui-caption font-semibold">
                  {text("Copy method")}
                </legend>
                <SettingsChoiceRow
                  type="radio"
                  name="copy"
                  value="stream"
                  title={text("Copy via BucketReef")}
                  checked={!storageCopy || !sameEndpoint}
                  onChange={() => setStorageCopy(false)}
                />
                <SettingsChoiceRow
                  type="radio"
                  name="copy"
                  value="storage"
                  title={text("Copy within storage")}
                  description={text("Requires the same endpoint and destination identity access to the source.")}
                  disabled={!sameEndpoint}
                  checked={storageCopy && sameEndpoint}
                  onChange={() => setStorageCopy(true)}
                />
              </fieldset>
              <UiCheckboxField
                checked={copySettings}
                onChange={(event) => setCopySettings(event.target.checked)}
              >
                {text("Copy bucket settings")}
              </UiCheckboxField>
              <p className="ui-caption-token-muted">
                {text("Optional settings: encryption, lifecycle, CORS, policy, bucket\n                tags, public access block and access logging. ACL, website,\n                notifications and replication are not copied. Checks list\n                unsupported configurations. Object history is preserved even\n                when settings copy is off.")}
              </p>
              <UiCheckboxField
                checked={lockTarget}
                onChange={(event) => setLockTarget(event.target.checked)}
              >
                {text("Protect destination writes during copy")}
              </UiCheckboxField>
              <UiCheckboxField
                checked={temporaryGrant}
                disabled={!storageCopy || !sameEndpoint}
                onChange={(event) => setTemporaryGrant(event.target.checked)}
              >
                {text("Allow temporary source read grants for the destination identity")}
              </UiCheckboxField>
            </div>
          </UiDetails>
        </WorkflowSection>
      </fieldset>
    </SettingsWorkflowForm>
  );
}
