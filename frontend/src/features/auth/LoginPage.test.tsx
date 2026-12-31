import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import { LanguageProvider } from "../../components/language";
import { ThemeProvider } from "../../components/theme";
import { PRODUCT_VERSION } from "../../constants/product";
import LoginPage from "./LoginPage";
import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "../../api/featurePolicies";

const mocks = vi.hoisted(() => ({
  fetchLdapProviders: vi.fn(),
  fetchOidcProviders: vi.fn(),
  login: vi.fn(),
  loginWithLdap: vi.fn(),
  fetchGeneralSettings: vi.fn(),
  fetchLoginSettings: vi.fn(),
  getWorkspaceAccess: vi.fn(),
  requestPublicPasswordReset: vi.fn(),
  runtimeSurfaces: {
    admin: true,
    ceph_admin: true,
    storage_ops: true,
    manager: true,
    portal: true,
    browser: true,
  },
  setGeneralSettings: vi.fn(),
}));

vi.mock("../../api/auth", () => ({
  fetchLdapProviders: (...args: unknown[]) => mocks.fetchLdapProviders(...args),
  fetchOidcProviders: (...args: unknown[]) => mocks.fetchOidcProviders(...args),
  login: (...args: unknown[]) => mocks.login(...args),
  loginWithKeys: vi.fn(),
  loginWithLdap: (...args: unknown[]) => mocks.loginWithLdap(...args),
  startOidcLogin: vi.fn(),
}));

vi.mock("../../api/appSettings", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../api/appSettings")>()),
  fetchGeneralSettings: (...args: unknown[]) => mocks.fetchGeneralSettings(...args),
  fetchLoginSettings: (...args: unknown[]) => mocks.fetchLoginSettings(...args),
}));

vi.mock("../../api/executionContexts", () => ({
  getWorkspaceAccess: (...args: unknown[]) => mocks.getWorkspaceAccess(...args),
}));

vi.mock("../../api/userPasswordResets", () => ({
  requestPublicPasswordReset: (...args: unknown[]) => mocks.requestPublicPasswordReset(...args),
}));

vi.mock("../../components/GeneralSettingsContext", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../components/GeneralSettingsContext")>()),
  useGeneralSettings: () => ({
    runtimeSurfaces: mocks.runtimeSurfaces,
    setGeneralSettings: mocks.setGeneralSettings,
  }),
}));

vi.mock("../../utils/routePrefetch", () => ({
  prefetchWorkspaceBranch: vi.fn(),
}));

const generalSettings = {
  project_feature_policies: DEFAULT_PROJECT_FEATURE_POLICIES,
  project_collection_policies: DEFAULT_PROJECT_COLLECTION_POLICIES,
  manager_feature_policies: DEFAULT_MANAGER_FEATURE_POLICIES,
  rgw_account_id_prefix: "80",
  allow_managed_rgw_tenant_creation: false,
  documentation_base_url: "https://docs.bucketreef.ksperis.com",
  manager_enabled: true,
  ceph_admin_enabled: false,
  storage_ops_enabled: false,
  browser_enabled: true,
  browser_root_enabled: true,
  browser_manager_enabled: false,
  browser_ceph_admin_enabled: false,
  cost_enabled: false,
  endpoint_status_enabled: false,
  quota_alerts_enabled: false,
  usage_history_enabled: false,
  allow_login_access_keys: false,
  allow_login_endpoint_list: false,
  allow_login_custom_endpoint: false,
  require_passkey_for_admins: false,
  require_passkey_for_users: false,
  allow_user_profile_name_edit: false,
  allow_user_external_identity_link: false,
  allow_user_external_identity_unlink: false,
};

function renderLoginPage(initialEntry = "/login") {
  return render(
    <LanguageProvider>
      <ThemeProvider>
        <MemoryRouter initialEntries={[initialEntry]}>
          <LoginPage />
        </MemoryRouter>
      </ThemeProvider>
    </LanguageProvider>
  );
}

describe("LoginPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  beforeEach(() => {
    window.history.replaceState({}, "", "/login");
    window.localStorage.clear();
    vi.clearAllMocks();
    mocks.runtimeSurfaces = {
      admin: true,
      ceph_admin: true,
      storage_ops: true,
      manager: true,
      portal: true,
      browser: true,
    };
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    mocks.fetchOidcProviders.mockResolvedValue([]);
    mocks.fetchLdapProviders.mockResolvedValue([{ id: "corp", display_name: "Corporate LDAP" }]);
    mocks.fetchLoginSettings.mockResolvedValue({
      allow_login_access_keys: false,
      allow_login_endpoint_list: false,
      allow_login_custom_endpoint: false,
      default_endpoint_url: null,
      endpoints: [],
      login_logo_url: null,
    });
    mocks.fetchGeneralSettings.mockResolvedValue(generalSettings);
    mocks.getWorkspaceAccess.mockResolvedValue({
      admin: { available: false, context_count: 0 },
      ceph_admin: { available: false, context_count: 0 },
      storage_ops: { available: false, context_count: 0 },
      manager: { available: false, context_count: 0 },
      browser: { available: false, context_count: 0 },
      portal: { available: false, context_count: 0 },
      organization: { available: false, context_count: 0 },
      default_workspace: null,
    });
    mocks.loginWithLdap.mockResolvedValue({
      status: "authenticated",
      user: {
        id: 42,
        email: "jane@example.test",
        role: "ui_none",
        is_admin: false,
        account_links: [],
        s3_user_details: [],
        s3_connection_details: [],
      },
    });
  });

  it("associates password sign-in labels and autocomplete hints", async () => {
    const { container } = renderLoginPage();

    const emailInput = await screen.findByLabelText("Email");
    const passwordInput = screen.getByLabelText("Password");

    expect(screen.getAllByText("BucketReef")).not.toHaveLength(0);
    expect(screen.getByText(`BucketReef v${PRODUCT_VERSION}`)).toBeInTheDocument();
    expect(container.querySelectorAll('img[src="/brand/bucketreef-mark-256.png"]')).toHaveLength(2);
    expect(container.querySelector('img[src="/brand/bucketreef-mark-256.png"]')).toHaveClass("h-7", "w-7");
    expect(container.querySelector('img[src="/brand/bucketreef-mark-256.png"]')).toHaveAttribute("alt", "");
    expect(screen.getByRole("heading", { name: "S3-compatible object storage management" })).toBeInTheDocument();
    expect(emailInput).not.toHaveAttribute("placeholder");
    expect(passwordInput).not.toHaveAttribute("placeholder");
    expect(emailInput).toHaveAttribute("autocomplete", "username");
    expect(passwordInput).toHaveAttribute("autocomplete", "current-password");
  });

  it("lets users reveal and hide the password", async () => {
    const user = userEvent.setup();
    renderLoginPage();

    const passwordInput = await screen.findByLabelText("Password");
    expect(passwordInput).toHaveAttribute("type", "password");

    await user.click(screen.getByRole("button", { name: "Show password" }));
    expect(passwordInput).toHaveAttribute("type", "text");
    expect(screen.getByRole("button", { name: "Hide password" })).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("button", { name: "Hide password" }));
    expect(passwordInput).toHaveAttribute("type", "password");
  });

  it("hides the password reset request when the public setting is disabled", async () => {
    renderLoginPage();

    await screen.findByLabelText("Email");
    expect(screen.queryByRole("button", { name: "Forgot your password?" })).not.toBeInTheDocument();
  });

  it("offers a non-enumerating password reset request when the public setting is enabled", async () => {
    const user = userEvent.setup();
    mocks.fetchLoginSettings.mockResolvedValue({
      allow_login_access_keys: false,
      allow_login_endpoint_list: false,
      allow_login_custom_endpoint: false,
      default_endpoint_url: null,
      endpoints: [],
      login_logo_url: null,
      allow_password_reset_request: true,
    });
    mocks.requestPublicPasswordReset.mockResolvedValue(undefined);
    renderLoginPage();

    const forgotButton = await screen.findByRole("button", { name: "Forgot your password?" });
    await user.type(await screen.findByLabelText("Email"), "jane@example.test");
    await user.click(forgotButton);
    const forgotEmail = document.getElementById("forgot-email") as HTMLInputElement;
    expect(forgotEmail.value).toBe("jane@example.test");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));

    await waitFor(() => expect(mocks.requestPublicPasswordReset).toHaveBeenCalledWith("jane@example.test"));
    expect(await screen.findByText("If a BucketReef account matches this address, a password reset link is on its way.")).toBeInTheDocument();
  });

  it.each([
    [
      "rejected credentials",
      new ApiError("Request failed with status 401", {
        response: { status: 401, data: { detail: "Invalid credentials" }, headers: {} },
      }),
      "Invalid email or password.",
    ],
    [
      "an unreachable backend",
      new ApiError("Failed to fetch"),
      "Unable to reach BucketReef. Check your connection and try again.",
    ],
    [
      "a request timeout",
      new ApiError("Request timeout", { code: "ETIMEDOUT" }),
      "Unable to reach BucketReef. Check your connection and try again.",
    ],
    [
      "rate limiting",
      new ApiError("Request failed with status 429", {
        response: { status: 429, data: { detail: "Too many attempts" }, headers: {} },
      }),
      "Too many sign-in attempts. Try again later.",
    ],
    [
      "an unexpected server failure",
      new ApiError("Request failed with status 500", {
        response: { status: 500, data: { detail: "Internal error" }, headers: {} },
      }),
      "Unable to sign in. Try again.",
    ],
  ])("distinguishes %s during password sign-in", async (_case, loginError, expected) => {
    const user = userEvent.setup();
    mocks.login.mockRejectedValueOnce(loginError);
    renderLoginPage();

    await user.type(await screen.findByLabelText("Email"), "unknown@example.test");
    await user.type(screen.getByLabelText("Password"), "incorrect-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByRole("alert")).toHaveTextContent(expected);
    expect(mocks.login).toHaveBeenCalledWith(
      "unknown@example.test",
      "incorrect-password",
    );
  });

  it.each([401, 403, 429])("does not log an expected password sign-in rejection with %s", async (status) => {
    const user = userEvent.setup();
    const consoleError = vi.spyOn(console, "error").mockImplementation(() => undefined);
    mocks.login.mockRejectedValueOnce(
      new ApiError(`Request failed with status ${status}`, {
        response: { status, data: { detail: "Authentication rejected" }, headers: {} },
      }),
    );
    renderLoginPage();

    await user.type(await screen.findByLabelText("Email"), "unknown@example.test");
    await user.type(screen.getByLabelText("Password"), "incorrect-password");
    await user.click(screen.getByRole("button", { name: "Sign in" }));

    await screen.findByRole("alert");
    expect(consoleError).not.toHaveBeenCalled();
    consoleError.mockRestore();
  });

  it("keeps BucketReef visible when a secondary customer logo is configured", async () => {
    mocks.fetchLoginSettings.mockResolvedValueOnce({
      allow_login_access_keys: false,
      allow_login_endpoint_list: false,
      allow_login_custom_endpoint: false,
      default_endpoint_url: null,
      endpoints: [],
      login_logo_url: "https://cdn.example.test/customer-logo.png",
    });

    const { container } = renderLoginPage();

    expect(await screen.findByAltText("Company logo")).toHaveAttribute(
      "src",
      "https://cdn.example.test/customer-logo.png",
    );
    expect(screen.getAllByText("BucketReef")).not.toHaveLength(0);
    expect(container.querySelectorAll('img[src="/brand/bucketreef-mark-256.png"]')).toHaveLength(2);
  });

  it("gives the standalone MFA mark an accessible name", () => {
    window.history.replaceState({}, "", "/login?mfa=mfa_required");
    mocks.fetchOidcProviders.mockReturnValueOnce(new Promise(() => undefined));
    mocks.fetchLdapProviders.mockReturnValueOnce(new Promise(() => undefined));
    mocks.fetchLoginSettings.mockReturnValueOnce(new Promise(() => undefined));
    renderLoginPage();

    expect(screen.getByRole("img", { name: "BucketReef" })).toHaveAttribute(
      "src",
      "/brand/bucketreef-mark-256.png",
    );
  });

  it("shows directory login without persisting browser credentials", async () => {
    const user = userEvent.setup();
    render(
      <LanguageProvider>
        <ThemeProvider>
          <MemoryRouter initialEntries={["/login"]}>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/no-access" element={<p>No access assigned</p>} />
            </Routes>
          </MemoryRouter>
        </ThemeProvider>
      </LanguageProvider>,
    );

    await user.click(await screen.findByRole("button", { name: "Directory" }));
    expect(screen.getByLabelText("Password")).not.toHaveAttribute("placeholder");
    await user.type(screen.getByLabelText("Username"), "jane");
    await user.type(screen.getByLabelText("Password"), "secret-password");
    await user.click(screen.getByRole("button", { name: "Sign in with directory" }));

    await waitFor(() => {
      expect(mocks.loginWithLdap).toHaveBeenCalledWith("corp", "jane", "secret-password");
      expect(mocks.getWorkspaceAccess).toHaveBeenCalledOnce();
    });
    expect(await screen.findByText("No access assigned")).toBeInTheDocument();
    expect(window.localStorage.getItem("token")).toBeNull();
    expect(window.localStorage.getItem("user")).toBeNull();
  });

  it("does not request workspace access after login on an Admin-only runtime", async () => {
    const user = userEvent.setup();
    mocks.runtimeSurfaces = {
      admin: true,
      ceph_admin: false,
      storage_ops: false,
      manager: false,
      portal: false,
      browser: false,
    };
    mocks.loginWithLdap.mockResolvedValueOnce({
      status: "authenticated",
      user: {
        id: 42,
        email: "admin@example.test",
        role: "ui_admin",
        is_admin: true,
        account_links: [],
        s3_user_details: [],
        s3_connection_details: [],
      },
    });

    render(
      <LanguageProvider>
        <ThemeProvider>
          <MemoryRouter initialEntries={["/login"]}>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/admin" element={<p>Admin destination</p>} />
            </Routes>
          </MemoryRouter>
        </ThemeProvider>
      </LanguageProvider>
    );

    await user.click(await screen.findByRole("button", { name: "Directory" }));
    await user.type(screen.getByLabelText("Username"), "admin");
    await user.type(screen.getByLabelText("Password"), "secret-password");
    await user.click(screen.getByRole("button", { name: "Sign in with directory" }));

    expect(await screen.findByText("Admin destination")).toBeInTheDocument();
    expect(mocks.getWorkspaceAccess).not.toHaveBeenCalled();
  });

  it("continues an LDAP email collision through the external identity link flow", async () => {
    const user = userEvent.setup();
    mocks.loginWithLdap.mockResolvedValueOnce({
      status: "link_reauthentication_required",
      user: null,
      session: null,
      redirect_path: null,
      recovery_codes: null,
      link_attempt_id: "ldap-attempt-123",
    });

    render(
      <LanguageProvider>
        <ThemeProvider>
          <MemoryRouter initialEntries={["/login"]}>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/identity/link/:attemptId" element={<p>Identity link continuation</p>} />
            </Routes>
          </MemoryRouter>
        </ThemeProvider>
      </LanguageProvider>,
    );

    await user.click(await screen.findByRole("button", { name: "Directory" }));
    await user.type(screen.getByLabelText("Username"), "jane");
    await user.type(screen.getByLabelText("Password"), "secret-password");
    await user.click(screen.getByRole("button", { name: "Sign in with directory" }));

    expect(await screen.findByText("Identity link continuation")).toBeInTheDocument();
    expect(mocks.getWorkspaceAccess).not.toHaveBeenCalled();
    expect(window.localStorage.getItem("token")).toBeNull();
    expect(window.localStorage.getItem("user")).toBeNull();
  });

  it("keeps the S3 secret key field visually empty", async () => {
    const user = userEvent.setup();
    mocks.fetchLoginSettings.mockResolvedValueOnce({
      allow_login_access_keys: true,
      allow_login_endpoint_list: false,
      allow_login_custom_endpoint: false,
      default_endpoint_url: null,
      endpoints: [],
      login_logo_url: null,
    });
    renderLoginPage();

    await user.click(await screen.findByRole("button", { name: "S3 access keys" }));

    expect(screen.getByLabelText("Secret key")).not.toHaveAttribute("placeholder");
    expect(screen.getByLabelText("Secret key")).toHaveAttribute("autocomplete", "current-password");
  });
});
