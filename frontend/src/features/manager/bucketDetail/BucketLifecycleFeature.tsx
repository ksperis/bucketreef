/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { useMemo, useState, type ReactNode } from "react";
import DataTableShell, { type DataTableColumn } from "../../../components/list/DataTableShell";
import {
  SettingsButton,
  SettingsInput,
  SettingsSelect,
} from "../../../components/settings/SettingsControls";
import { SettingsAutocomplete } from "../../../components/settings/SettingsAutocomplete";
import { SettingsSwitch } from "../../../components/settings/SettingsLayout";
import UiBadge from "../../../components/ui/UiBadge";
import UiInlineMessage from "../../../components/ui/UiInlineMessage";
import {
  describeLifecycleActions,
  lifecycleFilterLabel,
  lifecycleRuleId,
  lifecycleRulePrefix,
  lifecycleRuleStatus,
  type LifecycleRuleRecord,
} from "../bucketLifecycle";
import BucketFeatureEditorDialog from "./BucketFeatureEditorDialog";
import {
  BucketFeatureEditorEmpty,
  BucketFeatureEditorItem,
  BucketFeatureEditorList,
  BucketFeatureEditorToolbar,
  BucketFeatureJsonPane,
} from "./BucketFeatureEditorLayout";
import { createBucketFeatureManageColumn } from "./BucketFeatureManageColumn";
import BucketFeatureSummarySection from "./BucketFeatureSummarySection";
import { useBucketFeatureSuggestions } from "./BucketFeatureSuggestions";
import { resolveFeatureVisualState } from "./bucketFeatureState";
import {
  isLifecycleRuleVisuallyEditable,
  lifecycleVisualRuleValidationError,
  parseLifecycleRulesJson,
  readLifecycleVisualRule,
  validateLifecycleVisualRules,
  type LifecycleVisualRuleDraft,
} from "./lifecycleEditorModel";
import type { useBucketLifecycleController } from "./useBucketLifecycleController";
import { useManagerI18n } from "../managerI18n";

type BucketLifecycleController = ReturnType<typeof useBucketLifecycleController>;

type BucketLifecycleFeatureProps = {
  controller: BucketLifecycleController;
  managed?: boolean;
  readOnly?: boolean;
};

type LifecycleTableRow = {
  index: number;
  key: string;
  rule: LifecycleRuleRecord;
};

function LifecycleActionGroup({
  title,
  configured,
  children,
}: {
  title: string;
  configured: boolean;
  children: ReactNode;
}) {
  const { text } = useManagerI18n();
  const [open, setOpen] = useState(configured);
  return (
    <details
      className="border-t border-[color:var(--ui-border-soft)] pt-1"
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="flex cursor-pointer items-center justify-between gap-3 py-2 settings-label">
        <span>{title}</span>
        <span className="settings-description font-normal">
          {text(configured ? "Configured" : "Optional")}
        </span>
      </summary>
      <div className="pb-1 pt-2">{children}</div>
    </details>
  );
}

function LifecycleRuleEditor({
  index,
  rule,
  disabled,
  onChange,
  onRemove,
}: {
  index: number;
  rule: LifecycleRuleRecord;
  disabled: boolean;
  onChange: (patch: Partial<LifecycleVisualRuleDraft>) => void;
  onRemove: () => void;
}) {
  const { text } = useManagerI18n();
  const editable = isLifecycleRuleVisuallyEditable(rule);
  const draft = readLifecycleVisualRule(rule);
  const ruleLabel = lifecycleRuleId(rule) ?? `Rule ${index + 1}`;
  const validationError = lifecycleVisualRuleValidationError(rule);
  const { prefixes, storageClasses } = useBucketFeatureSuggestions();

  if (!editable) {
    return (
      <BucketFeatureEditorItem testId="lifecycle-advanced-rule">
        <div className="ui-wrap-between">
          <div className="min-w-0">
            <p className="settings-label break-all">{ruleLabel}</p>
            <p className="settings-description mt-1">
              {lifecycleFilterLabel(rule.Filter)} · {describeLifecycleActions(rule)}
            </p>
          </div>
          <UiBadge tone="warning">{text("Advanced rule — edit in JSON")}</UiBadge>
          <SettingsButton type="button" variant="danger" onClick={onRemove} disabled={disabled}>
            {text("Remove rule")}
          </SettingsButton>
        </div>
      </BucketFeatureEditorItem>
    );
  }

  return (
    <BucketFeatureEditorItem testId="lifecycle-visual-rule">
      <div className="ui-wrap-between">
        <div className="min-w-0">
          <p className="settings-label break-all">{ruleLabel}</p>
        </div>
        <SettingsButton type="button" variant="danger" onClick={onRemove} disabled={disabled}>
          {text("Remove rule")}
        </SettingsButton>
      </div>

      {validationError ? <UiInlineMessage tone="warning">{validationError}</UiInlineMessage> : null}

      <div className="grid gap-3 md:grid-cols-3">
        <SettingsInput
          label={text("ID (optional)")}
          value={draft.id}
          onChange={(event) => onChange({ id: event.target.value })}
          disabled={disabled}
        />
        <SettingsSelect
          label={text("Status")}
          value={draft.status}
          onChange={(event) => onChange({ status: event.target.value as LifecycleVisualRuleDraft["status"] })}
          disabled={disabled}
        >
          <option value="Enabled">{text("Enabled")}</option>
          <option value="Disabled">{text("Disabled")}</option>
        </SettingsSelect>
        <SettingsAutocomplete
          label={text("Prefix")}
          value={draft.prefix}
          placeholder={text("logs/")}
          onChange={(value) => onChange({ prefix: value })}
          disabled={disabled}
          {...prefixes}
        />
      </div>

      <div className="space-y-2">
        <LifecycleActionGroup
          title={text("Expiration and cleanup")}
          configured={Boolean(
            draft.expirationDays ||
              draft.noncurrentExpirationDays ||
              draft.abortMultipartDays ||
              draft.expiredObjectDeleteMarker,
          )}
        >
          <div className="grid gap-3 md:grid-cols-3">
            <SettingsInput
              label={text("Expire current objects after (days)")}
              type="number"
              min={0}
              value={draft.expirationDays}
              onChange={(event) => onChange({ expirationDays: event.target.value })}
              disabled={disabled}
            />
            <SettingsInput
              label={text("Expire noncurrent versions after (days)")}
              type="number"
              min={0}
              value={draft.noncurrentExpirationDays}
              onChange={(event) => onChange({ noncurrentExpirationDays: event.target.value })}
              disabled={disabled}
            />
            <SettingsInput
              label={text("Abort incomplete multipart after (days)")}
              type="number"
              min={0}
              value={draft.abortMultipartDays}
              onChange={(event) => onChange({ abortMultipartDays: event.target.value })}
              disabled={disabled}
            />
          </div>
          <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-[color:var(--ui-border-soft)] pt-3">
            <div>
              <p className="settings-label">{text("Expired object delete marker")}</p>
              <p className="settings-description">{text("Remove expired delete markers when S3 considers them eligible.")}</p>
            </div>
            <SettingsSwitch
              checked={draft.expiredObjectDeleteMarker}
              ariaLabel={`Expired object delete marker for ${ruleLabel}`}
              onChange={(checked) => onChange({ expiredObjectDeleteMarker: checked })}
              disabled={disabled}
            />
          </div>
        </LifecycleActionGroup>

        <LifecycleActionGroup
          title={text("Current version transition")}
          configured={Boolean(draft.transitionDays || draft.transitionStorageClass)}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <SettingsInput
              label={text("Days")}
              type="number"
              min={0}
              value={draft.transitionDays}
              onChange={(event) => onChange({ transitionDays: event.target.value })}
              disabled={disabled}
            />
            <SettingsAutocomplete
              label={text("Storage class")}
              value={draft.transitionStorageClass}
              required={Boolean(draft.transitionDays)}
              onChange={(value) => onChange({ transitionStorageClass: value })}
              disabled={disabled}
              {...storageClasses}
            />
          </div>
        </LifecycleActionGroup>

        <LifecycleActionGroup
          title={text("Noncurrent version transition")}
          configured={Boolean(
            draft.noncurrentTransitionDays || draft.noncurrentTransitionStorageClass,
          )}
        >
          <div className="grid gap-3 sm:grid-cols-2">
            <SettingsInput
              label={text("Noncurrent days")}
              type="number"
              min={0}
              value={draft.noncurrentTransitionDays}
              onChange={(event) => onChange({ noncurrentTransitionDays: event.target.value })}
              disabled={disabled}
            />
            <SettingsAutocomplete
              label={text("Storage class")}
              value={draft.noncurrentTransitionStorageClass}
              required={Boolean(draft.noncurrentTransitionDays)}
              onChange={(value) => onChange({ noncurrentTransitionStorageClass: value })}
              disabled={disabled}
              {...storageClasses}
            />
          </div>
        </LifecycleActionGroup>
      </div>
    </BucketFeatureEditorItem>
  );
}

export default function BucketLifecycleFeature({ controller, managed = false, readOnly = false }: BucketLifecycleFeatureProps) {
  const { text } = useManagerI18n();
  const {
    addDraftRule,
    closeEditor,
    draftRules,
    draftSignature,
    dirty,
    editorError,
    editorMode,
    editorOpen,
    editorTargetIndex,
    error,
    hasRules,
    jsonText,
    lastRemovedRule,
    loading,
    openEditor,
    openEditorFor,
    openEditorWithNew,
    removeDraftRule,
    removeRuleDirect,
    restoreLastRemovedRule,
    ruleCount,
    rules,
    saveDraft,
    saving,
    setRuleEnabled,
    status,
    updateDraftRule,
    updateEditorMode,
    updateJsonText,
  } = controller;
  const notImplemented = controller.featureUnsupported;
  const visualState = resolveFeatureVisualState({
    disabled: notImplemented,
    configured: hasRules,
    unsaved: false,
  });
  const visualValidationError =
    editorMode === "visual" ? validateLifecycleVisualRules(draftRules) : null;
  const jsonValidationError =
    editorMode === "json" ? parseLifecycleRulesJson(jsonText).error : null;
  const rows = useMemo<LifecycleTableRow[]>(
    () =>
      rules.map((rule, index) => {
        const ruleId = lifecycleRuleId(rule);
        return {
          index,
          key: `${ruleId ?? lifecycleRulePrefix(rule) ?? "rule"}-${index}`,
          rule,
        };
      }),
    [rules],
  );
  const protectedRule = (rule: LifecycleRuleRecord | undefined) => managed && (rule?.ID === "BucketReefPortalExpireDeleteMarkers" || rule?.ID === "BucketReefPortalExpireOldVersions");
  const columns: Array<DataTableColumn<LifecycleTableRow>> = [
    {
      id: "id",
      label: text("Rule"),
      primary: true,
      headerClassName: "min-w-32",
      cellClassName: "min-w-32 max-w-48 break-all",
      render: ({ rule }) => <div className="ui-wrap-row"><span>{lifecycleRuleId(rule) ?? "(no ID)"}</span>{protectedRule(rule) && <UiBadge tone="neutral">{text("Managed by Portal")}</UiBadge>}</div>,
    },
    {
      id: "filter",
      label: text("Scope"),
      headerClassName: "min-w-32 whitespace-nowrap",
      cellClassName: "min-w-32",
      render: ({ rule }) => lifecycleFilterLabel(rule.Filter),
    },
    {
      id: "actions",
      label: text("Actions"),
      mobileLabel: text("Actions"),
      headerClassName: "min-w-48",
      cellClassName: "min-w-48 whitespace-normal break-words",
      render: ({ rule }) => describeLifecycleActions(rule),
    },
    {
      id: "status",
      label: text("Status"),
      headerClassName: "w-px whitespace-nowrap",
      cellClassName: "w-px whitespace-nowrap",
      render: ({ rule, index }) => {
        const ruleStatus = lifecycleRuleStatus(rule);
        return (
          <div className="flex items-center gap-2">
            <SettingsSwitch
              checked={ruleStatus === "Enabled"}
              ariaLabel={`${lifecycleRuleId(rule) ?? `Rule ${index + 1}`} enabled`}
              onChange={(checked) => setRuleEnabled(index, checked)}
              disabled={readOnly || saving || notImplemented || protectedRule(rule)}
            />
            <span>{ruleStatus}</span>
          </div>
        );
      },
    },
    createBucketFeatureManageColumn<LifecycleTableRow>({
      label: text("Manage"),
      editLabel: text("Edit"),
      removeLabel: text("Remove"),
      disabled: readOnly || saving || notImplemented,
      isRowProtected: (index) => protectedRule(rules[index]),
      onEdit: openEditorFor,
      onRemove: removeRuleDirect,
    }),
  ];

  const visibleDraftRules = draftRules
    .map((rule, index) => ({
      rule,
      index,
      uiId: controller.draftRuleIds[index] ?? `lifecycle-rule-${index}`,
    }))
    .filter(({ index }) => editorTargetIndex === null || index === editorTargetIndex);

  const visualEditor = (
    <div className="space-y-3">
      <BucketFeatureEditorToolbar
        action={
          <SettingsButton type="button" variant="secondary" onClick={addDraftRule} disabled={saving}>
            {text("Add rule")}
          </SettingsButton>
        }
      >
        <p>
          {text("Supported rules can be edited here. Advanced S3 constructs remain read-only in Visual mode.")}
        </p>
      </BucketFeatureEditorToolbar>
      {lastRemovedRule ? (
        <UiInlineMessage>
          <span className="ui-wrap-row">
            <span>{text("Rule removed from this draft.")}</span>
            <SettingsButton
              type="button"
              variant="secondary"
              onClick={restoreLastRemovedRule}
              disabled={saving}
            >
              {text("Undo")}
            </SettingsButton>
          </span>
        </UiInlineMessage>
      ) : null}
      {draftRules.length === 0 ? (
        <div className="space-y-2">
          {hasRules ? (
            <UiInlineMessage tone="warning">
              {text("Saving will remove the Lifecycle configuration from this bucket.")}
            </UiInlineMessage>
          ) : null}
          <BucketFeatureEditorEmpty>
            {text("No lifecycle rules. Add a rule or switch to JSON.")}
          </BucketFeatureEditorEmpty>
        </div>
      ) : (
        <BucketFeatureEditorList>
          {visibleDraftRules.map(({ rule, index, uiId }) => (
            <LifecycleRuleEditor
              key={uiId}
              index={index}
              rule={rule}
              disabled={saving || protectedRule(rule)}
              onChange={(patch) => updateDraftRule(index, patch)}
              onRemove={() => removeDraftRule(index)}
            />
          ))}
        </BucketFeatureEditorList>
      )}
    </div>
  );

  const jsonEditor = (
    <BucketFeatureJsonPane
      description={
        <>
        {text("Edit the complete S3 Lifecycle")} <code>{text("Rules")}</code> {text("array. Switching back to Visual validates this JSON first.")}
        </>
      }
      label={text("Lifecycle rules (JSON)")}
      value={jsonText}
      onChange={updateJsonText}
      disabled={saving}
    />
  );

  return (
    <>
      <BucketFeatureSummarySection
        title={text("Lifecycle rules")}
        description={text("S3-side expiration/clean-up.")}
        visualState={visualState}
        metadata={`${ruleCount} ${text(ruleCount === 1 ? "rule" : "rules")}`}
        loading={loading}
        error={error}
        successMessage={status}
        editDisabled={readOnly || notImplemented || saving}
        editLabel={text("Advanced editor")}
        onEdit={openEditor}
        primaryAction={
          <SettingsButton
            type="button"
            variant="primary"
            onClick={openEditorWithNew}
            disabled={readOnly || notImplemented || loading || saving}
          >
            {text("Add rule")}
          </SettingsButton>
        }
        testId="bucket-feature-lifecycle"
      >
        <DataTableShell
          columns={columns}
          rows={rows}
          rowKey={(row) => row.key}
          status={rows.length === 0 ? "empty" : "ready"}
          loadingMessage={text("Loading lifecycle rules...")}
          errorMessage={text("Unable to load lifecycle rules.")}
          emptyMessage={text("No rules configured on this bucket.")}
          primaryColumnId="id"
          responsiveCards
          containerClassName="bucket-feature-collection-table"
        />
        <div className="bucket-feature-add-row">
          <span>{text("Add a rule here, then use the editor for its complete S3 configuration.")}</span>
          <SettingsButton
            type="button"
            variant="secondary"
            onClick={openEditorWithNew}
            disabled={readOnly || notImplemented || loading || saving}
          >
            {text("+ Add rule")}
          </SettingsButton>
        </div>
      </BucketFeatureSummarySection>

      {editorOpen && !readOnly ? (
        <BucketFeatureEditorDialog
          title={text("Edit lifecycle rules")}
          mode={editorMode}
          onModeChange={updateEditorMode}
          draftKey={draftSignature}
          dirty={dirty}
          busy={saving}
          error={editorError}
          saveDisabled={Boolean(visualValidationError || jsonValidationError)}
          visualContent={visualEditor}
          jsonContent={jsonEditor}
          onSave={saveDraft}
          onClose={closeEditor}
        />
      ) : null}
    </>
  );
}
