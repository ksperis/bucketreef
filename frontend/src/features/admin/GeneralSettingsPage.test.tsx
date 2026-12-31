import { createAppSettings } from "./settings/settingsTestFixtures";
import { ThemeProvider } from "../../components/theme";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AppSettings, AppSettingsSnapshot, GeneralFeatureLocks, QuotaNotificationSettings } from "../../api/appSettings";
import { ApiError } from "../../api/client";
import { LanguageProvider } from "../../components/language";
import GeneralSettingsPage from "./GeneralSettingsPage";
import { CLIENT_STORAGE_KEYS } from "../../utils/clientStorage";

const setGeneralSettingsMock = vi.fn();
const fetchAppSettingsMock = vi.fn<() => Promise<AppSettingsSnapshot>>();
const fetchDefaultAppSettingsMock = vi.fn<() => Promise<AppSettings>>();
const fetchGeneralFeatureLocksMock = vi.fn<() => Promise<GeneralFeatureLocks>>();
const updateAppSettingsMock = vi.fn<(payload: AppSettings, expectedRevision?: number) => Promise<AppSettings>>();
const sendQuotaNotificationTestEmailMock = vi.fn<
  (payload: QuotaNotificationSettings) => Promise<{ recipient: string }>
>();
const applyBrandingMock = vi.fn();
const fetchOnboardingStatusMock = vi.fn();
const resumeOnboardingMock = vi.fn();

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    setGeneralSettings: setGeneralSettingsMock,
    refresh: async () => {},
  }),
}));

vi.mock("../../api/onboarding", () => ({
  ONBOARDING_STATUS_EVENT: "bucketreef:onboarding-status",
  fetchOnboardingStatus: () => fetchOnboardingStatusMock(),
  resumeOnboarding: () => resumeOnboardingMock(),
}));

vi.mock("../../api/appSettings", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/appSettings")>()),
  fetchAppSettings: () => fetchAppSettingsMock(),
  fetchDefaultAppSettings: () => fetchDefaultAppSettingsMock(),
  fetchGeneralFeatureLocks: () => fetchGeneralFeatureLocksMock(),
  updateAppSettings: (payload: AppSettings, expectedRevision?: number) => updateAppSettingsMock(payload, expectedRevision),
  sendQuotaNotificationTestEmail: (payload: QuotaNotificationSettings) => sendQuotaNotificationTestEmailMock(payload),
}));

vi.mock("../../components/ui/brandingRuntime", async () => {
  const actual = await vi.importActual<typeof import("../../components/ui/brandingRuntime")>(
    "../../components/ui/brandingRuntime"
  );
  return {
    ...actual,
    applyBranding: (primaryColor: string) => applyBrandingMock(primaryColor),
  };
});

function buildSettings(): AppSettings { return createAppSettings(); }

function unlockedFeatureLocks(): GeneralFeatureLocks {
  return {
    manager_enabled: { forced: false, value: null, source: null },
    managed_rgw_accounts_enabled: { forced: false, value: null, source: null },
    managed_rgw_users_enabled: { forced: false, value: null, source: null },
    shared_s3_connections_enabled: { forced: false, value: null, source: null },
    private_s3_connections_enabled: { forced: false, value: null, source: null },
    openstack_enabled: { forced: false, value: null, source: null },
    ceph_admin_enabled: { forced: false, value: null, source: null },
    storage_ops_enabled: { forced: false, value: null, source: null },
    browser_enabled: { forced: false, value: null, source: null },
    portal_enabled: { forced: false, value: null, source: null },
    cost_enabled: { forced: false, value: null, source: null },
    endpoint_status_enabled: { forced: false, value: null, source: null },
  };
}

function renderPage() {
  return render(
    <LanguageProvider>
      <MemoryRouter>
        <ThemeProvider>
          <GeneralSettingsPage />
        </ThemeProvider>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("GeneralSettingsPage branding", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    localStorage.removeItem(CLIENT_STORAGE_KEYS.languagePreference);
    const initialSettings = buildSettings();
    fetchAppSettingsMock.mockResolvedValue({ settings: initialSettings, revision: 1 });
    fetchGeneralFeatureLocksMock.mockResolvedValue(unlockedFeatureLocks());
    fetchDefaultAppSettingsMock.mockResolvedValue(buildSettings());
    updateAppSettingsMock.mockImplementation(async (payload: AppSettings) => payload);
    fetchOnboardingStatusMock.mockResolvedValue({
      dismissed: false,
      complete: false,
      journeys: [],
      can_configure: true,
      source: "standard",
    });
    resumeOnboardingMock.mockResolvedValue({
      dismissed: false,
      complete: false,
      journeys: [],
      can_configure: true,
      source: "standard",
    });
    sendQuotaNotificationTestEmailMock.mockResolvedValue({
      recipient: "superadmin@example.com",
    });
  });

  it("only shows color picker (no hex input)", async () => {
    renderPage();
    expect(await screen.findByLabelText("Primary color picker")).toBeInTheDocument();
    expect(screen.queryByLabelText("Primary color hex")).not.toBeInTheDocument();
    expect(screen.getByText(/BucketReef branding always remains visible/i)).toBeInTheDocument();
  });

  it("offers presets that avoid semantic success, warning, and danger colors", async () => {
    renderPage();
    await screen.findByLabelText("Primary color picker");

    const presetLabels = screen
      .getAllByRole("button", { name: /Use preset color/i })
      .map((button) => button.getAttribute("aria-label"));
    expect(presetLabels).toEqual([
      "Use preset color #0569f8",
      "Use preset color #2563eb",
      "Use preset color #0369a1",
      "Use preset color #0e7490",
      "Use preset color #4f46e5",
      "Use preset color #4338ca",
      "Use preset color #7c3aed",
      "Use preset color #9333ea",
    ]);
  });

  it("warns without blocking a custom accent color that overlaps semantic status colors", async () => {
    renderPage();
    const picker = await screen.findByLabelText("Primary color picker");

    fireEvent.change(picker, { target: { value: "#dc2626" } });
    expect(screen.getByText(/close to a semantic status color/i)).toBeInTheDocument();

    fireEvent.change(picker, { target: { value: "#7c3aed" } });
    expect(screen.queryByText(/close to a semantic status color/i)).not.toBeInTheDocument();
  });

  it("saves branding color and applies it immediately", async () => {
    const user = userEvent.setup();
    renderPage();

    const picker = (await screen.findByLabelText("Primary color picker")) as HTMLInputElement;
    fireEvent.change(picker, { target: { value: "#0057b8" } });

    expect(applyBrandingMock).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.branding.primary_color).toBe("#0057b8");
    expect(applyBrandingMock).toHaveBeenCalledWith("#0057b8");
  });

  it("saves a valid RGW account ID prefix", async () => {
    const user = userEvent.setup();
    renderPage();

    const input = await screen.findByLabelText("RGW account ID prefix");
    await user.clear(input);
    await user.type(input, "123");
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledTimes(1));
    expect(updateAppSettingsMock.mock.calls[0][0].general.rgw_account_id_prefix).toBe("123");
  });

  it("keeps managed RGW tenant creation disabled by default and saves an explicit opt-in", async () => {
    const user = userEvent.setup();
    renderPage();

    const toggle = await screen.findByRole("switch", {
      name: "Managed RGW tenant creation",
    });
    expect(toggle).not.toBeChecked();
    await user.click(toggle);
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledTimes(1));
    expect(
      updateAppSettingsMock.mock.calls[0][0].general.allow_managed_rgw_tenant_creation
    ).toBe(true);
  });

  it("configures bucket composition availability and automatic collection independently", async () => {
    const user = userEvent.setup();
    renderPage();

    const statistics = await screen.findByRole("radiogroup", { name: "Bucket composition statistics" });
    const collection = screen.getByRole("radiogroup", { name: "Automatic bucket composition collection" });
    expect(
      screen.getByText(
        "Controls whether Manager and Portal can read snapshots and request manual recalculation.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.getByText(
        "Controls scheduled refreshes. Targeted activation requires an explicit RGW Account opt-in; statistics must also be enabled.",
      ),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Bucket composition statistics: information" }),
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", {
        name: "Automatic bucket composition collection: information",
      }),
    ).not.toBeInTheDocument();
    expect(within(statistics).getByRole("radio", { name: "Enabled by default" })).toBeChecked();
    expect(within(collection).getByRole("radio", { name: "Targeted activation" })).toBeChecked();

    await user.click(within(statistics).getByRole("radio", { name: "Disabled" }));
    await user.click(within(collection).getByRole("radio", { name: "Enabled by default" }));
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledTimes(1));
    const payload = updateAppSettingsMock.mock.calls[0][0];
    expect(payload.general.project_feature_policies.bucket_usage_stats).toBe("disabled");
    expect(payload.general.project_collection_policies.bucket_usage_stats).toBe("default_on");
  });

  it("saves a custom documentation base URL", async () => {
    const user = userEvent.setup();
    renderPage();

    const input = await screen.findByLabelText("Documentation base URL");
    await user.clear(input);
    await user.type(input, "https://docs.example.com/bucketreef");
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledTimes(1));
    expect(updateAppSettingsMock.mock.calls[0][0].general.documentation_base_url).toBe(
      "https://docs.example.com/bucketreef",
    );
  });

  it("saves an empty documentation base URL to disable links", async () => {
    const user = userEvent.setup();
    renderPage();

    const input = await screen.findByLabelText("Documentation base URL");
    await user.clear(input);
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledTimes(1));
    expect(updateAppSettingsMock.mock.calls[0][0].general.documentation_base_url).toBe("");
  });

  it("rejects a documentation base URL with a query string", async () => {
    const user = userEvent.setup();
    renderPage();

    const input = await screen.findByLabelText("Documentation base URL");
    await user.clear(input);
    await user.type(input, "https://docs.example.com/bucketreef?tenant=1");
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    expect(
      await screen.findByText(
        "Use an HTTP(S) or root-relative URL without a query string or fragment.",
      ),
    ).toBeInTheDocument();
    expect(updateAppSettingsMock).not.toHaveBeenCalled();
  });

  it("rejects an invalid RGW account ID prefix", async () => {
    const user = userEvent.setup();
    renderPage();

    const input = await screen.findByLabelText("RGW account ID prefix");
    await user.clear(input);
    await user.type(input, "ab");
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    expect(await screen.findByText("RGW account ID prefix must contain 1 to 3 digits.")).toBeInTheDocument();
    expect(updateAppSettingsMock).not.toHaveBeenCalled();
  });

  it("does not render authentication options", async () => {
    renderPage();

    await screen.findByLabelText("Primary color picker");
    expect(screen.queryByLabelText("Access-key login")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Access-key endpoint list")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Custom login endpoint")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Private S3 connections for UI users")).not.toBeInTheDocument();
  });

  it("links the setup assistant to production readiness", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/admin/settings/general"]}>
        <ThemeProvider>
          <Routes>
            <Route path="/admin/settings/general" element={<GeneralSettingsPage />} />
            <Route path="/admin/production-readiness" element={<div>Production readiness destination</div>} />
          </Routes>
        </ThemeProvider>
      </MemoryRouter>,
    );

    await screen.findByText("Production hardening");
    await user.click(screen.getByRole("button", { name: "Review production readiness" }));

    expect(await screen.findByText("Production readiness destination")).toBeInTheDocument();
  });

  it("does not render manager extra tools toggles", async () => {
    renderPage();

    await screen.findByLabelText("Primary color picker");
    expect(screen.queryByLabelText("Bucket migration tool")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Bucket compare tool")).not.toBeInTheDocument();
  });

  it("shows Experimental badges on Organizations, OpenStack, Portal, and Cost feature toggles", async () => {
    renderPage();

    const organizationsToggle = await screen.findByLabelText("Organizations feature");
    const openStackToggle = screen.getByLabelText("OpenStack Clouds feature");
    const portalToggle = screen.getByLabelText("Portal feature");
    const costToggle = screen.getByLabelText("Cost feature");
    const organizationsRow = organizationsToggle.closest(".settings-item-compact");
    const openStackRow = openStackToggle.closest(".settings-item-compact");
    const portalRow = portalToggle.closest(".settings-item-compact");
    const costRow = costToggle.closest(".settings-item-compact");

    expect(organizationsRow).not.toBeNull();
    expect(openStackRow).not.toBeNull();
    expect(portalRow).not.toBeNull();
    expect(costRow).not.toBeNull();
    expect(within(organizationsRow as HTMLElement).getByText("Experimental")).toBeInTheDocument();
    expect(within(openStackRow as HTMLElement).getByText("Experimental")).toBeInTheDocument();
    expect(within(portalRow as HTMLElement).getByText("Experimental")).toBeInTheDocument();
    expect(within(costRow as HTMLElement).getByText("Experimental")).toBeInTheDocument();
  });

  it("groups managed tenants and connections with their descriptions", async () => {
    renderPage();

    await screen.findByLabelText("RGW Accounts feature");
    expect(screen.getByText("Managed Tenants")).toBeInTheDocument();
    expect(screen.getByText("Connections")).toBeInTheDocument();
    expect(screen.getByLabelText("RGW Users feature")).toBeInTheDocument();
    expect(screen.getByLabelText("S3 Connections feature")).toBeInTheDocument();
    expect(screen.getByLabelText("Private S3 Connections feature")).toBeInTheDocument();
    expect(screen.getByLabelText("OpenStack Clouds feature")).toBeInTheDocument();
    expect(screen.getByText("Enable shared, Admin-managed S3 connections that can be assigned to users and groups.")).toBeInTheDocument();
    expect(screen.getByText("Enable user-owned S3 connections managed from Profile and used in personal Browser and Manager contexts.")).toBeInTheDocument();
  });

  it("localizes general settings feature copy and policies in French", async () => {
    localStorage.setItem(CLIENT_STORAGE_KEYS.languagePreference, "fr");
    fetchOnboardingStatusMock.mockResolvedValueOnce({
      dismissed: false,
      complete: true,
      journeys: [],
      can_configure: true,
      source: "standard",
    });

    renderPage();

    expect(await screen.findByText("Durcissement pour la production")).toBeInTheDocument();
    expect(screen.getByText("La configuration initiale est terminée. Relancez l’assistant pour préparer un autre endpoint ou chemin d’accès.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Relancer l’assistant de configuration" })).toBeInTheDocument();
    expect(screen.getByText("Espace d’administration du stockage.")).toBeInTheDocument();
    expect(screen.getByText("Exploration des objets et des Buckets.")).toBeInTheDocument();
    expect(screen.getByText("SMTP n’est pas configuré.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Utiliser la couleur prédéfinie #0569f8" })).toBeInTheDocument();
    expect(screen.getByRole("switch", { name: "Fonctionnalité Clouds OpenStack" })).toBeInTheDocument();

    const statistics = screen.getByRole("radiogroup", { name: "Composition des buckets" });
    expect(within(statistics).getByRole("radio", { name: "Activé par défaut" })).toBeChecked();
    const collection = screen.getByRole("radiogroup", { name: "Collecte automatique de la composition des Buckets" });
    expect(within(collection).getByRole("radio", { name: "Activation ciblée" })).toBeChecked();
  });

  it("sends a quota SMTP test email with current quota notification settings", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findByLabelText("Primary color picker");
    await user.click(screen.getByRole("button", { name: "Configure SMTP" }));
    await user.click(screen.getByRole("button", { name: /send test email/i }));

    await waitFor(() => {
      expect(sendQuotaNotificationTestEmailMock).toHaveBeenCalledTimes(1);
    });
    expect(sendQuotaNotificationTestEmailMock.mock.calls[0][0]).toEqual(buildSettings().quota_notifications);
    expect(await screen.findByText(/test email sent to superadmin@example.com/i)).toBeInTheDocument();
  });

  it("keeps SMTP configuration in its own email delivery section", async () => {
    renderPage();
    await screen.findByLabelText("Primary color picker");

    const emailSection = screen.getByRole("region", { name: "Email delivery" });
    const quotaSection = screen.getByRole("region", { name: "Quota alerts" });

    expect(within(emailSection).getByRole("button", { name: "Configure SMTP" })).toBeInTheDocument();
    expect(within(emailSection).getByText("SMTP is not configured.")).toBeInTheDocument();
    expect(within(quotaSection).queryByRole("button", { name: "Configure SMTP" })).toBeNull();
  });

  it("preserves authentication fields when resetting general settings", async () => {
    const user = userEvent.setup();
    const initialSettings = buildSettings();
    initialSettings.branding.primary_color = "#0057b8";
    initialSettings.general.allow_login_access_keys = true;
    initialSettings.general.allow_login_endpoint_list = true;
    initialSettings.general.allow_login_custom_endpoint = true;
    initialSettings.general.rgw_account_id_prefix = "123";
    const defaultSettings = buildSettings();
    defaultSettings.general.allow_login_access_keys = false;
    defaultSettings.general.allow_login_endpoint_list = false;
    defaultSettings.general.allow_login_custom_endpoint = false;
    fetchAppSettingsMock.mockResolvedValue({ settings: initialSettings, revision: 1 });
    fetchDefaultAppSettingsMock.mockResolvedValueOnce(defaultSettings);

    renderPage();

    await screen.findByLabelText("Primary color picker");
    await user.click(screen.getByRole("button", { name: /reset to defaults/i }));
    expect(screen.getByRole("heading", { name: "Reset general settings draft?" })).toBeInTheDocument();
    expect(fetchDefaultAppSettingsMock).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Load defaults" }));
    await waitFor(() => {
      expect(fetchDefaultAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    expect(applyBrandingMock).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.general.allow_login_access_keys).toBe(true);
    expect(payload.general.allow_login_endpoint_list).toBe(true);
    expect(payload.general.allow_login_custom_endpoint).toBe(true);
    expect(payload.general.rgw_account_id_prefix).toBe("80");
    expect(payload.general).not.toHaveProperty("allow_user_private_connections");
    expect(payload.branding.primary_color).toBe("#0569f8");
  });

  it("shows backend detail when initial settings load fails with detail", async () => {
    fetchAppSettingsMock.mockRejectedValueOnce(new ApiError("Request failed", {
      response: { status: 403, data: { detail: "Forbidden by policy" }, headers: {} },
    }));

    renderPage();

    expect(await screen.findByText("Forbidden by policy")).toBeInTheDocument();
  });

  it("shows a public fallback when initial settings load fails without detail", async () => {
    fetchAppSettingsMock.mockRejectedValueOnce(new ApiError("Network Error"));

    renderPage();

    expect(await screen.findByText("Unable to load settings.")).toBeInTheDocument();
    expect(screen.queryByText("Network Error")).not.toBeInTheDocument();
  });
  it("keeps forced workspace values when loading defaults", async () => {
    const current = buildSettings(); current.general.portal_enabled = false;
    fetchAppSettingsMock.mockResolvedValue({ settings: current, revision: 1 });
    const locks = unlockedFeatureLocks(); locks.portal_enabled = { forced: true, value: false, source: "deployment" };
    fetchGeneralFeatureLocksMock.mockResolvedValue(locks);
    renderPage();
    const toggle = await screen.findByRole("switch", { name: "Portal feature" });
    expect(toggle).toBeDisabled(); expect(toggle).not.toBeChecked();
    expect(screen.getByText("Managed by the deployment")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Reset to defaults" }));
    fireEvent.click(screen.getByRole("button", { name: "Load defaults" }));
    await waitFor(() => expect(fetchDefaultAppSettingsMock).toHaveBeenCalledOnce());
    expect(toggle).not.toBeChecked(); expect(updateAppSettingsMock).not.toHaveBeenCalled();
  });
  it("validates SMTP before testing and keeps SMTP edits inside its draft", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("button", { name: "Configure SMTP" }));
    const port = screen.getByRole("spinbutton", { name: "SMTP port" });
    fireEvent.change(port, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Send test email" }));
    await waitFor(() => expect(port).toHaveFocus());
    expect(port).toHaveAttribute("aria-invalid", "true"); expect(sendQuotaNotificationTestEmailMock).not.toHaveBeenCalled();
    fireEvent.change(port, { target: { value: "2525" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(updateAppSettingsMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledOnce());
    expect(updateAppSettingsMock.mock.calls[0][0].quota_notifications.smtp_port).toBe(2525);
  });
  it("does not apply global branding on a failed save", async () => {
    updateAppSettingsMock.mockRejectedValueOnce(new ApiError("Network Error"));
    renderPage();
    const picker = await screen.findByLabelText("Primary color picker");
    fireEvent.change(picker, { target: { value: "#0057b8" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await screen.findByText("Unable to save settings.");
    expect(picker).toHaveValue("#0057b8"); expect(applyBrandingMock).not.toHaveBeenCalled();
  });

  it("saves Ceph Admin availability through the standard settings form without an activation dialog", async () => {
    renderPage();
    const toggle = await screen.findByRole("switch", { name: "Ceph Admin feature" });
    fireEvent.click(toggle);
    expect(toggle).toBeChecked();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Manage endpoints" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledWith(expect.objectContaining({
      general: expect.objectContaining({ ceph_admin_enabled: true }),
    }), expect.any(Number)));
  });

});
