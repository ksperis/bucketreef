/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  fetchGeneralFeatureLocks,
  sendQuotaNotificationTestEmail,
  type GeneralFeatureLocks,
  type QuotaNotificationSettings,
} from "../../api/appSettings";
import { resumeOnboarding } from "../../api/onboarding";
import { applyBranding } from "../../components/ui/brandingRuntime";
import {
  SettingsItem,
  SettingsSection,
  SettingsSwitch,
} from "../../components/settings/SettingsLayout";
import {
  SettingsButton,
  SettingsField,
} from "../../components/settings/SettingsControls";
import SettingsDraftDialog from "../../components/settings/SettingsDraftDialog";
import UiInlineMessage from "../../components/ui/UiInlineMessage";
import { extractApiError } from "../../utils/apiError";
import AdminSettingsFrame from "./settings/AdminSettingsFrame";
import BrandingPreview from "./settings/BrandingPreview";
import {
  AppSettingsNumber,
  AppSettingsPolicy,
  AppSettingsToggle,
} from "./settings/AppSettingsFields";
import { useAppSettingsDraft } from "./settings/useAppSettingsDraft";
import { useOnboardingStatus } from "./useOnboardingStatus";
import {
  validateInteger,
  type AppSettingsValues,
  type FieldErrors,
  type SettingsPath,
} from "./settings/appSettingsDraft";
import { useAdminI18n } from "./adminI18n";
import { useSharedI18n } from "../shared/sharedI18n";

const featureFields = [
  "organizations_enabled",
  "manager_enabled",
  "managed_rgw_accounts_enabled",
  "managed_rgw_users_enabled",
  "shared_s3_connections_enabled",
  "private_s3_connections_enabled",
  "openstack_enabled",
  "browser_enabled",
  "portal_enabled",
  "ceph_admin_enabled",
  "storage_ops_enabled",
  "cost_enabled",
  "endpoint_status_enabled",
] as const;
const smtpFields = [
  { key: "smtp_host", label: "SMTP host" },
  { key: "smtp_port", label: "SMTP port", max: 65535 },
  { key: "smtp_username", label: "SMTP username" },
  { key: "smtp_from_email", label: "SMTP from email" },
  { key: "smtp_from_name", label: "SMTP from name" },
  { key: "smtp_timeout_seconds", label: "SMTP timeout (seconds)", max: 300 },
] as const;
const paths = [
  ...featureFields.map((field) => `general.${field}` as const),
  "general.rgw_account_id_prefix",
  "general.allow_managed_rgw_tenant_creation",
  "general.documentation_base_url",
  "general.project_feature_policies.bucket_usage_stats",
  "general.project_collection_policies.bucket_usage_stats",
  "general.quota_alerts_enabled",
  "general.usage_history_enabled",
  "quota_notifications.threshold_percent",
  "quota_notifications.include_subject_contact_email",
  ...smtpFields.map((field) => `quota_notifications.${field.key}` as const),
  "quota_notifications.smtp_starttls",
  "branding.primary_color",
  "branding.login_logo_url",
] as const satisfies readonly SettingsPath[];
const colors = [
  "#0569f8",
  "#2563eb",
  "#0369a1",
  "#0e7490",
  "#4f46e5",
  "#4338ca",
  "#7c3aed",
  "#9333ea",
];

function isSemanticAccentColor(value: string): boolean {
  const normalized = value.trim().toLowerCase();
  if (!/^#[0-9a-f]{6}$/.test(normalized)) return false;

  const red = Number.parseInt(normalized.slice(1, 3), 16) / 255;
  const green = Number.parseInt(normalized.slice(3, 5), 16) / 255;
  const blue = Number.parseInt(normalized.slice(5, 7), 16) / 255;
  const max = Math.max(red, green, blue);
  const min = Math.min(red, green, blue);
  const delta = max - min;
  if (delta === 0 || (max > 0 && delta / max < 0.3)) return false;

  let hue = 0;
  if (max === red) hue = 60 * (((green - blue) / delta) % 6);
  else if (max === green) hue = 60 * ((blue - red) / delta + 2);
  else hue = 60 * ((red - green) / delta + 4);
  if (hue < 0) hue += 360;

  return hue <= 180 || hue >= 330;
}

function validLogo(value: string) {
  if (!value || value.startsWith("/") || value.startsWith("data:image/"))
    return true;
  try {
    return ["http:", "https:"].includes(new URL(value).protocol);
  } catch {
    return false;
  }
}
function validDocumentationBaseUrl(value: string) {
  const normalized = value.trim();
  if (!normalized) return true;
  if (normalized.startsWith("//")) return false;
  if (normalized.startsWith("/")) {
    const parsed = new URL(normalized, "https://bucketreef.local");
    return !parsed.search && !parsed.hash;
  }
  try {
    const parsed = new URL(normalized);
    return (
      ["http:", "https:"].includes(parsed.protocol) &&
      Boolean(parsed.host) &&
      !parsed.search &&
      !parsed.hash
    );
  } catch {
    return false;
  }
}
function validateSmtp(values: AppSettingsValues): FieldErrors {
  return {
    "quota_notifications.smtp_port": validateInteger(
      values["quota_notifications.smtp_port"],
      "SMTP port",
      1,
      65535,
    ),
    "quota_notifications.smtp_timeout_seconds": validateInteger(
      values["quota_notifications.smtp_timeout_seconds"],
      "SMTP timeout",
      1,
      300,
    ),
  };
}
function validate(values: AppSettingsValues): FieldErrors {
  const rgwAccountIdPrefix = String(
    values["general.rgw_account_id_prefix"] ?? "",
  );
  return {
    ...validateSmtp(values),
    "general.rgw_account_id_prefix": /^\d{1,3}$/.test(rgwAccountIdPrefix)
      ? undefined
      : "RGW account ID prefix must contain 1 to 3 digits.",
    "general.documentation_base_url": validDocumentationBaseUrl(
      String(values["general.documentation_base_url"] ?? ""),
    )
      ? undefined
      : "Use an HTTP(S) or root-relative URL without a query string or fragment.",
    "quota_notifications.threshold_percent": validateInteger(
      values["quota_notifications.threshold_percent"],
      "Threshold percent",
      1,
      100,
    ),
    "branding.primary_color": /^#[0-9a-f]{6}$/i.test(
      String(values["branding.primary_color"]),
    )
      ? undefined
      : "Choose a valid color.",
    "branding.login_logo_url": validLogo(
      String(values["branding.login_logo_url"] ?? "").trim(),
    )
      ? undefined
      : "Use an HTTP(S), relative, or image data URL.",
  };
}

export default function GeneralSettingsPage() {
  const { text: adminText } = useAdminI18n();
  const { text: sharedText } = useSharedI18n();
  const navigate = useNavigate();
  const { status: onboardingStatus } = useOnboardingStatus();
  const [locks, setLocks] = useState<GeneralFeatureLocks | null>(null);
  const form = useAppSettingsDraft(
    paths,
    validate,
    (saved) => applyBranding(saved.branding.primary_color),
    (defaults, current) => ({
      ...defaults,
      ...Object.fromEntries(
        featureFields
          .filter((field) => !locks || locks[field]?.forced)
          .map((field) => [`general.${field}`, current[`general.${field}`]]),
      ),
    }),
  );
  const [lockError, setLockError] = useState<string | null>(null);
  const [smtpOpen, setSmtpOpen] = useState(false);
  const [dialogDirty, setDialogDirty] = useState(false);
  const [sending, setSending] = useState(false);
  const [testError, setTestError] = useState<string | null>(null);
  const [testMessage, setTestMessage] = useState<string | null>(null);
  const [onboardingBusy, setOnboardingBusy] = useState(false);
  const [onboardingError, setOnboardingError] = useState<string | null>(null);
  const color = String(form.draft["branding.primary_color"] ?? "#0569f8");
  const semanticAccentWarning = isSemanticAccentColor(color);
  useEffect(() => {
    let active = true;
    fetchGeneralFeatureLocks()
      .then((value) => {
        if (active) setLocks(value);
      })
      .catch((err) => {
        if (active)
          setLockError(
            extractApiError(err, adminText("Unable to load environment locks.")),
          );
      });
    return () => {
      active = false;
    };
  }, [adminText]);
  const feature = (
    key: (typeof featureFields)[number],
    title: string,
    description: string,
    experimental = false,
  ) => {
    const lock = locks?.[key];
    return (
      <AppSettingsToggle
        key={key}
        form={form}
        field={`general.${key}`}
        title={adminText(title)}
        ariaLabel={adminText("{feature} feature", { feature: adminText(title) })}
        disabled={!locks || lock?.forced}
        experimental={experimental}
        description={
          <>
            {adminText(description)}
            {lock?.forced && (
              <span className="block">
                {adminText("Managed by the deployment")}</span>
            )}
          </>
        }
      />
    );
  };
  const testSmtp = async (values: AppSettingsValues) => {
    if (sending || Object.values(validateSmtp(values)).some(Boolean)) return;
    setSending(true);
    setTestError(null);
    setTestMessage(null);
    const settings: QuotaNotificationSettings = {
      threshold_percent: Number(
        form.draft["quota_notifications.threshold_percent"],
      ),
      include_subject_contact_email: Boolean(
        form.draft["quota_notifications.include_subject_contact_email"],
      ),
      smtp_host: String(values["quota_notifications.smtp_host"] ?? "") || null,
      smtp_port: Number(values["quota_notifications.smtp_port"]),
      smtp_username:
        String(values["quota_notifications.smtp_username"] ?? "") || null,
      smtp_from_email:
        String(values["quota_notifications.smtp_from_email"] ?? "") || null,
      smtp_from_name:
        String(values["quota_notifications.smtp_from_name"] ?? "") || null,
      smtp_starttls: Boolean(values["quota_notifications.smtp_starttls"]),
      smtp_timeout_seconds: Number(
        values["quota_notifications.smtp_timeout_seconds"],
      ),
    };
    try {
      const result = await sendQuotaNotificationTestEmail(settings);
      setTestMessage(`Test email sent to ${result.recipient}.`);
    } catch (err) {
      setTestError(extractApiError(err, adminText("Unable to send test email.")));
    } finally {
      setSending(false);
    }
  };
  const openOnboarding = async () => {
    if (!onboardingStatus || onboardingBusy) return;
    setOnboardingBusy(true);
    setOnboardingError(null);
    try {
      if (onboardingStatus.dismissed) await resumeOnboarding();
      navigate("/admin/onboarding");
    } catch (err) {
      setOnboardingError(extractApiError(err, adminText("Unable to open the setup assistant.")));
    } finally {
      setOnboardingBusy(false);
    }
  };
  return (
    <AdminSettingsFrame
      title={adminText("General settings")}
      description={adminText("Workspace availability, platform services, documentation and branding.")}
      page="general-settings"
      resetTitle={adminText("Reset general settings draft?")}
      form={form}
      dialogDirty={dialogDirty}
      dialogs={
        <>
        {smtpOpen && (
          <SettingsDraftDialog
            title={adminText("Email delivery")}
            maxWidthClass="max-w-xl"
            initialValue={{ ...form.draft }}
            validate={validateSmtp}
            onDirtyChange={setDialogDirty}
            onClose={() => setSmtpOpen(false)}
            onApply={(values) => {
              for (const field of smtpFields)
                form.setValue(
                  `quota_notifications.${field.key}`,
                  values[`quota_notifications.${field.key}`],
                );
              form.setValue(
                "quota_notifications.smtp_starttls",
                values["quota_notifications.smtp_starttls"],
              );
            }}
          >
            {(values, setValues, errors, validateDraft) => (
              <>
                {smtpFields.map((field) => {
                  const path = `quota_notifications.${field.key}` as const;
                  return (
                    <div key={path} className="grid gap-1">
                      <span className="settings-label">{field.label}</span>
                      <SettingsField
                        label={field.label}
                        type={"max" in field ? "number" : "text"}
                        min={1}
                        max={"max" in field ? field.max : undefined}
                        value={String(values[path] ?? "")}
                        error={errors[path]}
                        onChange={(event) =>
                          setValues((current) => ({
                            ...current,
                            [path]: event.target.value,
                          }))
                        }
                      />
                    </div>
                  );
                })}
                <div className="flex items-center justify-between gap-3">
                  <span>SMTP STARTTLS</span>
                  <SettingsSwitch
                    ariaLabel="SMTP STARTTLS"
                    checked={Boolean(
                      values["quota_notifications.smtp_starttls"],
                    )}
                    onChange={(value) =>
                      setValues((current) => ({
                        ...current,
                        "quota_notifications.smtp_starttls": value,
                      }))
                    }
                  />
                </div>
                <p className="text-xs text-[var(--ui-text-muted)]">
                  {sharedText("This SMTP relay sends UI account invitations and quota notifications. Invitations work even when quota notifications are disabled.")}</p>
                <p className="text-xs text-[var(--ui-text-muted)]">
                  {adminText("SMTP_PASSWORD is managed by the environment. A test uses this draft without saving it.")}</p>
                <SettingsButton
                  variant="secondary"
                  disabled={sending}
                  onClick={() => {
                    if (validateDraft()) void testSmtp(values);
                  }}
                >
                  {sending ? "Sending..." : "Send test email"}
                </SettingsButton>
                {testError && (
                  <UiInlineMessage tone="error">{testError}</UiInlineMessage>
                )}
                {testMessage && <p role="status">{testMessage}</p>}
              </>
            )}
          </SettingsDraftDialog>
        )}
        </>
      }
    >
      {lockError && <UiInlineMessage tone="error">{lockError}</UiInlineMessage>}
      <SettingsSection
        presentation="compact"
        title={adminText("Setup assistant")}
        description={adminText("Return to the guided setup whenever you need it.")}
      >
        <SettingsItem
          compact
          title={adminText("Guided setup")}
          description={
            !onboardingStatus
              ? adminText("Loading setup status…")
              : onboardingStatus.complete
                ? adminText("Initial setup is complete. Run the assistant again to prepare another endpoint or access path.")
                : onboardingStatus.dismissed
                  ? adminText("The assistant is hidden. You can show it again without changing the current configuration.")
                  : adminText("Connect storage, choose Manager, Portal, private Browser access, monitoring or Ceph Admin, then provide only the required credentials.")
          }
          action={
            <SettingsButton
              variant="secondary"
              disabled={!onboardingStatus || onboardingBusy}
              onClick={() => void openOnboarding()}
            >
              {onboardingBusy
                ? adminText("Opening…")
                : onboardingStatus?.complete
                  ? adminText("Run setup assistant again")
                  : onboardingStatus?.dismissed
                    ? adminText("Show setup assistant")
                    : adminText("Open setup assistant")}
            </SettingsButton>
          }
        />
        <SettingsItem
          compact
          title={adminText("Production hardening")}
          description={adminText("Review the deployment, authentication and operational recommendations before exposing this instance in production.")}
          action={
            <SettingsButton
              variant="secondary"
              onClick={() => navigate("/admin/production-readiness")}
            >
              {adminText("Review production readiness")}</SettingsButton>
          }
        />
        {onboardingError && <UiInlineMessage tone="error">{onboardingError}</UiInlineMessage>}
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Available workspaces")}
        description={adminText("Availability does not grant storage permissions.")}
      >
        {feature(
          "manager_enabled",
          "Manager",
          "Storage administration workspace.",
        )}
        {feature(
          "browser_enabled",
          "Browser",
          "Object and bucket exploration.",
        )}
        {feature(
          "portal_enabled",
          "Portal",
          "Self-service Storage Spaces, governed by project roles.",
          true,
        )}
        {feature(
          "ceph_admin_enabled",
          "Ceph Admin",
          "Advanced operations on authorized Ceph endpoints. Configure dedicated keys in each endpoint's credentials.",
        )}
        {feature(
          "storage_ops_enabled",
          "Storage Ops",
          "Cross-account and cross-connection bucket operations.",
        )}
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Managed Tenants")}
      >
        {feature(
          "organizations_enabled",
          "Organizations",
          "Enable delegated organization administration. Existing isolation and storage allocations stay in effect when disabled.",
          true,
        )}
        {feature(
          "managed_rgw_accounts_enabled",
          "RGW Accounts",
          "Enable direct RGW Account management in Admin and expose accounts as Manager and Storage Ops contexts. Portal account access remains available when Portal is enabled.",
        )}
        {feature(
          "managed_rgw_users_enabled",
          "RGW Users",
          "Enable standalone RGW Users managed in Admin and exposed as Manager contexts.",
        )}
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Connections")}
      >
        {feature(
          "shared_s3_connections_enabled",
          "S3 Connections",
          "Enable shared, Admin-managed S3 connections that can be assigned to users and groups.",
        )}
        {feature(
          "private_s3_connections_enabled",
          "Private S3 Connections",
          "Enable user-owned S3 connections managed from Profile and used in personal Browser and Manager contexts.",
        )}
        {feature(
          "openstack_enabled",
          "OpenStack Clouds",
          "Connect authorized users to OpenStack projects and their S3 regions.",
          true,
        )}
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("RGW accounts")}
        description={adminText("Defaults used when BucketReef generates a Ceph RGW Account ID.")}
      >
        <SettingsItem
          compact
          title={adminText("Account ID prefix")}
          description={adminText(
            "Generated IDs keep the RGW + 17 digits format. Current pattern: RGW{prefix}…",
            { prefix: String(form.draft["general.rgw_account_id_prefix"] ?? "") },
          )}
          action={
            <SettingsField
              name="general.rgw_account_id_prefix"
              label={adminText("RGW account ID prefix")}
              inputMode="numeric"
              maxLength={3}
              value={String(form.draft["general.rgw_account_id_prefix"] ?? "")}
              error={form.errors["general.rgw_account_id_prefix"]}
              disabled={form.busy}
              onChange={(event) =>
                form.setValue("general.rgw_account_id_prefix", event.target.value)
              }
              className="w-28"
            />
          }
        />
        <SettingsItem
          compact
          title={adminText("Managed RGW tenant creation")}
          description={adminText("Allow Admin managed RGW Accounts and Users to be created in an explicit Ceph tenant. Ceph Admin is unaffected.")}
          action={
            <SettingsSwitch
              ariaLabel={adminText("Managed RGW tenant creation")}
              checked={Boolean(form.draft["general.allow_managed_rgw_tenant_creation"])}
              disabled={form.busy}
              onChange={(value) =>
                form.setValue("general.allow_managed_rgw_tenant_creation", value)
              }
            />
          }
        />
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Services and monitoring")}
        description={adminText("Optional platform capabilities.")}
      >
        <AppSettingsPolicy
          form={form}
          field="general.project_feature_policies.bucket_usage_stats"
          title={adminText("Bucket composition statistics")}
          summary={adminText("Controls whether Manager and Portal can read snapshots and request manual recalculation.")}
        />
        <AppSettingsPolicy
          form={form}
          field="general.project_collection_policies.bucket_usage_stats"
          title={adminText("Automatic bucket composition collection")}
          summary={adminText("Controls scheduled refreshes. Targeted activation requires an explicit RGW Account opt-in; statistics must also be enabled.")}
        />
        {feature(
          "cost_enabled",
          "Cost",
          form.draft["general.cost_enabled"]
            ? "Cost dashboards. Enable the cost collection cron job separately."
            : "Cost dashboards.",
          true,
        )}
        {feature(
          "endpoint_status_enabled",
          "Endpoint Status",
          "Endpoint healthchecks.",
        )}
        <AppSettingsToggle
          form={form}
          field="general.usage_history_enabled"
          title={adminText("Usage history")}
          ariaLabel={adminText("Usage history feature")}
          description={adminText("Collect usage snapshots for historical metrics.")}
        />
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Documentation")}
        description={adminText("Choose where contextual help links open.")}
      >
        <SettingsItem
          compact
          title={adminText("Documentation base URL")}
          description={adminText("The hosted copy must preserve BucketReef guide paths such as /admin/en/, /manager/en/, /browser/en/ and /portal/en/. Leave empty to hide documentation links.")}
          action={
            <SettingsField
              name="general.documentation_base_url"
              label={adminText("Documentation base URL")}
              value={String(form.draft["general.documentation_base_url"] ?? "")}
              error={form.errors["general.documentation_base_url"]}
              disabled={form.busy}
              onChange={(event) =>
                form.setValue("general.documentation_base_url", event.target.value)
              }
              className="w-80"
            />
          }
        />
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Email delivery")}
        description={adminText("SMTP relay used for UI account invitations and quota notifications.")}
      >
        <SettingsItem
          compact
          title={adminText("SMTP server")}
          description={
            form.draft["quota_notifications.smtp_host"]
              ? `${form.draft["quota_notifications.smtp_host"]}:${form.draft["quota_notifications.smtp_port"]}`
              : adminText("SMTP is not configured.")
          }
          action={
            <SettingsButton
              variant="secondary"
              onClick={() => {
                setTestError(null);
                setTestMessage(null);
                setSmtpOpen(true);
              }}
            >
              {adminText("Configure SMTP")}
            </SettingsButton>
          }
        />
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Quota alerts")}
        description={adminText("Email notifications for S3 Accounts and S3 Users.")}
      >
        <AppSettingsToggle
          form={form}
          field="general.quota_alerts_enabled"
          title={adminText("Quota alerts")}
          ariaLabel={adminText("Quota alerts feature")}
        />
        <AppSettingsNumber
          form={form}
          field="quota_notifications.threshold_percent"
          title={adminText("Threshold percent")}
          min={1}
          max={100}
          description={adminText("Full-quota alerts are always sent at 100%.")}
        />
        <AppSettingsToggle
          form={form}
          field="quota_notifications.include_subject_contact_email"
          title={adminText("Include subject contact email")}
          description={adminText("Also notify the account or S3 user's contact address when defined.")}
        />
      </SettingsSection>
      <SettingsSection
        presentation="compact"
        title={adminText("Branding")}
        description={adminText("Preview your changes here. The application updates after saving.")}
      >
        <SettingsItem
          compact
          title={adminText("Primary accent color")}
          action={
            <div className="ui-wrap-row">
              {colors.map((value) => (
                <button
                  key={value}
                  type="button"
                  className="h-11 w-11 lg:h-8 lg:w-8 rounded border border-[var(--ui-border)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
                  style={{ backgroundColor: value }}
                  aria-label={adminText("Use preset color {color}", { color: value })}
                  onClick={() => form.setValue("branding.primary_color", value)}
                />
              ))}
              <SettingsField
                label={adminText("Primary color picker")}
                type="color"
                value={color}
                onChange={(event) =>
                  form.setValue("branding.primary_color", event.target.value)
                }
                error={form.errors["branding.primary_color"]}
                className="w-12"
              />
            </div>
          }
        >
          {semanticAccentWarning && (
            <UiInlineMessage tone="warning">
              {adminText("This color is close to a semantic status color (success, warning, or danger) and may make actions or states harder to distinguish.")}
            </UiInlineMessage>
          )}
        </SettingsItem>
        <SettingsItem
          compact
          title={adminText("Login logo")}
          description={adminText("Leave empty to use the default logo. BucketReef branding always remains visible.")}
          action={
            <SettingsField
              label={adminText("Login logo URL")}
              value={String(form.draft["branding.login_logo_url"] ?? "")}
              onChange={(event) =>
                form.setValue("branding.login_logo_url", event.target.value)
              }
              error={form.errors["branding.login_logo_url"]}
              className="w-80"
            />
          }
        />
        <div className="py-3">
          <BrandingPreview color={color} />
        </div>
      </SettingsSection>
    </AdminSettingsFrame>
  );
}
