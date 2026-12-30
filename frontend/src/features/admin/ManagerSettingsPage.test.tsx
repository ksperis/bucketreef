import { createAppSettings } from "./settings/settingsTestFixtures";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AppSettings, AppSettingsSnapshot } from "../../api/appSettings";
import { ApiError } from "../../api/client";
import { LanguageProvider } from "../../components/language";
import { setSessionUserCache } from "../../utils/workspaces";
import ManagerSettingsPage from "./ManagerSettingsPage";

const fetchAppSettingsMock = vi.fn<() => Promise<AppSettingsSnapshot>>();
const fetchDefaultAppSettingsMock = vi.fn<() => Promise<AppSettings>>();
const updateAppSettingsMock = vi.fn<(payload: AppSettings, expectedRevision?: number) => Promise<AppSettings>>();

vi.mock("../../api/appSettings", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/appSettings")>()),
  fetchAppSettings: () => fetchAppSettingsMock(),
  fetchDefaultAppSettings: () => fetchDefaultAppSettingsMock(),
  updateAppSettings: (payload: AppSettings, expectedRevision?: number) => updateAppSettingsMock(payload, expectedRevision),
}));

function buildSettings(): AppSettings {
  const settings = createAppSettings();
  settings.manager.feature_policies.ceph_s3_user_keys = "disabled";
  settings.manager.feature_policies.bucket_integrity_check = "disabled";
  return settings;
}

function staleRevisionError(): ApiError {
  return new ApiError("Request failed with status 409", {
    response: { status: 409, data: { detail: { code: "stale_revision" } }, headers: {} },
  });
}

async function policyGroup(label: string) {
  return screen.findByRole("radiogroup", { name: label });
}

function expectPolicy(group: HTMLElement, label: "Disabled" | "Targeted activation" | "Enabled by default") {
  expect(within(group).getByRole("radio", { name: label })).toHaveAttribute("aria-checked", "true");
}

describe("ManagerSettingsPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    setSessionUserCache(null);
    fetchAppSettingsMock.mockResolvedValue({ settings: buildSettings(), revision: 1 });
    fetchDefaultAppSettingsMock.mockResolvedValue(buildSettings());
    updateAppSettingsMock.mockImplementation(async (payload: AppSettings) => payload);
  });

  it("renders Ceph access-key management and sends its kill switch in the save payload", async () => {
    const user = userEvent.setup();
    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Ceph S3 User access-key management");
    expectPolicy(toggle, "Disabled");
    await user.click(within(toggle).getByRole("radio", { name: "Targeted activation" }));
    expectPolicy(toggle, "Targeted activation");

    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.manager.feature_policies.ceph_s3_user_keys).toBe("targeted");
  });

  it("saves with the loaded revision and keeps the draft after a server-side conflict", async () => {
    const user = userEvent.setup();
    fetchAppSettingsMock.mockResolvedValue({ settings: buildSettings(), revision: 7 });
    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Bucket purge tool");
    await user.click(within(toggle).getByRole("radio", { name: "Targeted activation" }));
    updateAppSettingsMock.mockRejectedValueOnce(staleRevisionError());
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    expect(updateAppSettingsMock.mock.calls[0][1]).toBe(7);
    expect(
      await screen.findByText(
        "Settings changed on the server while saving. Your changes are kept; review them and save again to apply them on the latest settings.",
      ),
    ).toBeInTheDocument();
    expect(
      within(toggle).getByRole("radio", { name: "Targeted activation" }),
    ).toHaveAttribute("aria-checked", "true");

    // Retrying re-fetches the settings, so the save uses the new server revision.
    fetchAppSettingsMock.mockResolvedValue({ settings: buildSettings(), revision: 8 });
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(2);
    });
    expect(updateAppSettingsMock.mock.calls[1][1]).toBe(8);
  });

  it("renders Manager activity history as enabled by default", async () => {
    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Manager activity history");

    expectPolicy(toggle, "Enabled by default");
  });

  it("renders and saves Manager Browser data access with explicit audit guidance", async () => {
    const user = userEvent.setup();
    render(<ManagerSettingsPage />);

    const policy = await policyGroup("Manager Browser data access");
    expectPolicy(policy, "Disabled");
    expect(screen.queryByText(/Controls automatic embedded Browser data-plane access/)).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Audit limitation" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Manager Browser data access: information" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent("Controls automatic embedded Browser data-plane access for all eligible administrators of RGW Accounts and RGW Users. Explicit per-association grants remain independent.");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Disabled: no automatic access. Explicit Allow Manager Browser data access grants on associations remain effective.");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Targeted activation: automatic access is enabled only for RGW Accounts or RGW Users explicitly enabled in their Manager features.");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Enabled by default: automatic access applies to eligible RGW Accounts and RGW Users unless the resource explicitly disables it.");
    expect(screen.getByRole("tooltip")).toHaveTextContent("account root identity");
    expect(screen.getByRole("tooltip")).toHaveTextContent("same access key stored for Manager administration");
    expect(screen.getByRole("tooltip")).toHaveTextContent("does not record these data-plane operations in its application audit logs");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Browser personal access");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Explicit association grants");
    expect(screen.getByRole("tooltip")).toHaveTextContent("Allow Manager Browser data access");
    expect(screen.getByRole("tooltip")).toHaveTextContent("configure data-plane auditing in RGW");

    await user.click(within(policy).getByRole("radio", { name: "Enabled by default" }));
    const auditWarning = screen.getByRole("button", { name: "Audit limitation" });
    expect(auditWarning).toHaveTextContent("Audit limitation");
    await user.click(auditWarning);
    const auditTooltip = screen.getByRole("tooltip", { name: "Audit limitation" });
    expect(auditTooltip).toHaveTextContent("does not record these data-plane operations in its application audit logs");
    expect(auditTooltip).toHaveTextContent("Browser personal access");
    expect(auditTooltip.parentElement).toHaveClass("settings-info-tooltip");
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledTimes(1));
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.manager.feature_policies.manager_browser_data_access).toBe("default_on");
  });

  it("renders Cost estimation as targeted by default", async () => {
    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Cost estimation");

    expectPolicy(toggle, "Targeted activation");
  });

  it("renders and saves the shared RGW multisite resource policy", async () => {
    const user = userEvent.setup();
    render(<ManagerSettingsPage />);

    const policy = await policyGroup("RGW Account and User endpoint switching");
    expectPolicy(policy, "Targeted activation");

    await user.click(within(policy).getByRole("radio", { name: "Enabled by default" }));
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => expect(updateAppSettingsMock).toHaveBeenCalledTimes(1));
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.manager.feature_policies.rgw_multisite_endpoint_switching).toBe("default_on");
  });

  it("does not offer Manager private provisioning", async () => {
    render(<ManagerSettingsPage />);
    await policyGroup("RGW traffic and usage metrics");
    expect(screen.queryByText("Provision managed private connections")).not.toBeInTheDocument();
  });

  it("saves RGW metrics policy", async () => {
    const user = userEvent.setup();
    render(<ManagerSettingsPage />);

    const rgwMetricsPolicy = await policyGroup("RGW traffic and usage metrics");
    expectPolicy(rgwMetricsPolicy, "Enabled by default");

    await user.click(within(rgwMetricsPolicy).getByRole("radio", { name: "Disabled" }));
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.manager.feature_policies.rgw_usage_metrics).toBe("disabled");
  });

  it("renders bucket quota kill switch and sends it in save payload", async () => {
    const user = userEvent.setup();
    render(<ManagerSettingsPage />);

    await user.click(await screen.findByRole("button", { name: "Bucket quota management: information" }));
    expect(screen.getByRole("tooltip")).toHaveTextContent("buckets=write");
    const toggle = await policyGroup("Bucket quota management");
    expectPolicy(toggle, "Targeted activation");
    await user.click(within(toggle).getByRole("radio", { name: "Disabled" }));
    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.manager.feature_policies.bucket_quota_management).toBe("disabled");
  });

  it("renders bucket integrity toggle and sends it in save payload", async () => {
    const user = userEvent.setup();
    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Bucket integrity check tool");
    expectPolicy(toggle, "Disabled");
    await user.click(within(toggle).getByRole("radio", { name: "Targeted activation" }));
    expectPolicy(toggle, "Targeted activation");

    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.manager.feature_policies.bucket_integrity_check).toBe("targeted");
  });

  it("keeps shared feature-policy guidance at section level and only shows option-specific help", async () => {
    render(<ManagerSettingsPage />);

    await policyGroup("Bucket compare tool");
    expect(screen.getAllByText(/Choose whether features are blocked/)).toHaveLength(3);
    expect(screen.queryByRole("button", { name: "Bucket compare tool: information" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Bucket quota management: information" })).toBeInTheDocument();
  });

  it("localizes shared feature-policy guidance in French", async () => {
    setSessionUserCache({ id: 1, role: "ui_superadmin", ui_language: "fr" });

    render(<LanguageProvider><ManagerSettingsPage /></LanguageProvider>);

    await policyGroup("Comparaison de buckets");
    expect(
      screen.getAllByText(/Choisissez si les fonctionnalités sont bloquées/),
    ).toHaveLength(3);
  });

  it("renders bucket purge toggle and sends it in save payload", async () => {
    const user = userEvent.setup();
    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Bucket purge tool");
    expectPolicy(toggle, "Disabled");
    await user.click(within(toggle).getByRole("radio", { name: "Targeted activation" }));
    expectPolicy(toggle, "Targeted activation");

    await user.click(screen.getByRole("button", { name: /save changes/i }));

    await waitFor(() => {
      expect(updateAppSettingsMock).toHaveBeenCalledTimes(1);
    });
    const payload = updateAppSettingsMock.mock.calls[0][0] as AppSettings;
    expect(payload.manager.feature_policies.bucket_purge).toBe("targeted");
  });

  it("resets Ceph access-key management from defaults", async () => {
    const user = userEvent.setup();
    const defaults = buildSettings();
    defaults.manager.feature_policies.ceph_s3_user_keys = "targeted";
    fetchDefaultAppSettingsMock.mockResolvedValue(defaults);

    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Ceph S3 User access-key management");
    expectPolicy(toggle, "Disabled");

    await user.click(screen.getByRole("button", { name: /reset to defaults/i }));
    await user.click(screen.getByRole("button", { name: "Load defaults" }));

    await waitFor(() => {
      expectPolicy(toggle, "Targeted activation");
    });
  });


  it("resets RGW metrics from defaults", async () => {
    const user = userEvent.setup();
    const current = buildSettings();
    current.manager.feature_policies.rgw_usage_metrics = "default_on";
    fetchAppSettingsMock.mockResolvedValue({ settings: current, revision: 1 });
    const defaults = buildSettings();
    defaults.manager.feature_policies.rgw_usage_metrics = "disabled";
    fetchDefaultAppSettingsMock.mockResolvedValue(defaults);

    render(<ManagerSettingsPage />);

    const rgwMetricsPolicy = await policyGroup("RGW traffic and usage metrics");
    expectPolicy(rgwMetricsPolicy, "Enabled by default");

    await user.click(screen.getByRole("button", { name: /reset to defaults/i }));
    await user.click(screen.getByRole("button", { name: "Load defaults" }));

    await waitFor(() => {
      expectPolicy(rgwMetricsPolicy, "Disabled");
    });
  });

  it("resets bucket integrity toggle from defaults", async () => {
    const user = userEvent.setup();
    const defaults = buildSettings();
    defaults.manager.feature_policies.bucket_integrity_check = "targeted";
    fetchDefaultAppSettingsMock.mockResolvedValue(defaults);

    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Bucket integrity check tool");
    expectPolicy(toggle, "Disabled");

    await user.click(screen.getByRole("button", { name: /reset to defaults/i }));
    await user.click(screen.getByRole("button", { name: "Load defaults" }));

    await waitFor(() => {
      expectPolicy(toggle, "Targeted activation");
    });
  });

  it("resets bucket purge toggle from defaults", async () => {
    const user = userEvent.setup();
    const defaults = buildSettings();
    defaults.manager.feature_policies.bucket_purge = "targeted";
    fetchDefaultAppSettingsMock.mockResolvedValue(defaults);

    render(<ManagerSettingsPage />);

    const toggle = await policyGroup("Bucket purge tool");
    expectPolicy(toggle, "Disabled");

    await user.click(screen.getByRole("button", { name: /reset to defaults/i }));
    await user.click(screen.getByRole("button", { name: "Load defaults" }));

    await waitFor(() => {
      expectPolicy(toggle, "Targeted activation");
    });
  });


  it("shows Experimental badge on bucket migration tool toggle", async () => {
    render(<ManagerSettingsPage />);

    await policyGroup("Bucket migration tool");
    const badges = screen.getAllByText("Experimental");
    expect(badges).toHaveLength(1);
    badges.forEach((badge) => expect(badge).toHaveClass("ui-badge-base"));
  });

  it("groups Manager usage and tools without workspace policy wording", async () => {
    render(<ManagerSettingsPage />);

    await screen.findByLabelText("RGW traffic and usage metrics");
    expect(screen.getByText("Usage and metrics")).toBeInTheDocument();
    expect(screen.getByText("Manager tools")).toBeInTheDocument();
    expect(screen.queryByText("Optional administrative and operational tools available in Manager.")).not.toBeInTheDocument();
    expect(screen.queryByText(/Workspace access/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/non-admin/i)).not.toBeInTheDocument();
    expect(screen.getAllByRole("radiogroup").map(group => group.getAttribute("aria-label"))).toEqual(
      expect.arrayContaining(["RGW traffic and usage metrics"]),
    );
    expect(screen.getAllByRole("radiogroup")).toHaveLength(14);
  });
});
