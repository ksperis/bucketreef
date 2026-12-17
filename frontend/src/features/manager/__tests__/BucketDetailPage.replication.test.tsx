import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { transferableAbortController } from "node:util";
import { createMemoryRouter, MemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "../../../api/client";
import { LanguageProvider, type UiLanguage } from "../../../components/language";
import BucketDetailPage from "../BucketDetailPage";
import { buildEffectiveUserAccess } from "../../../test/effectiveAccess";
import { setSessionUserCache } from "../../../utils/workspaces";

type ListManagerObjects = typeof import("../../../api/managerObjects").listManagerObjects;
type ListCephAdminBucketObjects = typeof import("../../../api/cephAdminBucketDetails").listCephAdminBucketObjects;

function structuredApiError(
  status: number,
  detail: string | { code: string; message: string },
): ApiError {
  return new ApiError("Request failed", {
    response: {
      status,
      data: { detail },
      headers: {},
    },
  });
}

function unsupportedFeatureError(): ApiError {
  return structuredApiError(501, {
    code: "feature_not_implemented",
    message: "This bucket feature is not implemented by the endpoint.",
  });
}

const useExecutionContextMock = vi.fn();
const useCephAdminEndpointMock = vi.fn();
const getBucketStatsMock = vi.fn();
const getBucketVersioningMock = vi.fn();
const getBucketObjectLockMock = vi.fn();
const getBucketLifecycleMock = vi.fn();
const getBucketEncryptionMock = vi.fn();
const getBucketNotificationsMock = vi.fn();
const getBucketLoggingMock = vi.fn();
const getBucketWebsiteMock = vi.fn();
const getBucketReplicationMock = vi.fn();
const getBucketPolicyMock = vi.fn();
const getBucketAclMock = vi.fn();
const getBucketCorsMock = vi.fn();
const getBucketTagsMock = vi.fn();
const getBucketPublicAccessBlockMock = vi.fn();
const putBucketLifecycleMock = vi.fn();
const listManagerObjectsMock = vi.fn<ListManagerObjects>();
const listCephAdminBucketObjectsMock = vi.fn<ListCephAdminBucketObjects>();
const listCephAdminBucketsMock = vi.fn();
const getCephAdminBucketMetadataMock = vi.fn();
const getCephAdminBucketPropertiesMock = vi.fn();
const getCephAdminBucketVersioningMock = vi.fn();
const getCephAdminBucketObjectLockMock = vi.fn();
const getCephAdminBucketLifecycleMock = vi.fn();
const getCephAdminBucketEncryptionMock = vi.fn();
const getCephAdminBucketNotificationsMock = vi.fn();
const getCephAdminBucketLoggingMock = vi.fn();
const getCephAdminBucketWebsiteMock = vi.fn();
const getCephAdminBucketReplicationMock = vi.fn();
const getCephAdminBucketPolicyMock = vi.fn();
const getCephAdminBucketAclMock = vi.fn();
const getCephAdminBucketCorsMock = vi.fn();
const getCephAdminBucketTagsMock = vi.fn();
const getCephAdminBucketPublicAccessBlockMock = vi.fn();
const putCephAdminBucketLifecycleMock = vi.fn();
const setCephAdminBucketVersioningMock = vi.fn();
const updateCephAdminBucketObjectLockMock = vi.fn();
const fetchCephAdminClusterTrafficMock = vi.fn();
const deleteCephAdminBucketReplicationMock = vi.fn();
const putCephAdminBucketReplicationMock = vi.fn();
const putBucketCorsMock = vi.fn();
const putCephAdminBucketCorsMock = vi.fn();
const fetchManagerContextMock = vi.fn();
const fetchManagerStatsMock = vi.fn();

vi.mock("../../../api/bucketDetails", async () => {
  const actual = await vi.importActual<typeof import("../../../api/bucketDetails")>("../../../api/bucketDetails");
  return {
    ...actual,
    managerBucketDetails: {
      ...actual.managerBucketDetails,
      getBucketStats: (...args: unknown[]) => getBucketStatsMock(...args),
      getBucketVersioning: (...args: unknown[]) => getBucketVersioningMock(...args),
      getBucketObjectLock: (...args: unknown[]) => getBucketObjectLockMock(...args),
      getBucketLifecycle: (...args: unknown[]) => getBucketLifecycleMock(...args),
      getBucketEncryption: (...args: unknown[]) => getBucketEncryptionMock(...args),
      getBucketNotifications: (...args: unknown[]) => getBucketNotificationsMock(...args),
      getBucketLogging: (...args: unknown[]) => getBucketLoggingMock(...args),
      getBucketWebsite: (...args: unknown[]) => getBucketWebsiteMock(...args),
      getBucketReplication: (...args: unknown[]) => getBucketReplicationMock(...args),
      getBucketPolicy: (...args: unknown[]) => getBucketPolicyMock(...args),
      getBucketAcl: (...args: unknown[]) => getBucketAclMock(...args),
      getBucketCors: (...args: unknown[]) => getBucketCorsMock(...args),
      putBucketCors: (...args: unknown[]) => putBucketCorsMock(...args),
      getBucketTags: (...args: unknown[]) => getBucketTagsMock(...args),
      getBucketPublicAccessBlock: (...args: unknown[]) => getBucketPublicAccessBlockMock(...args),
      putBucketLifecycle: (...args: unknown[]) => putBucketLifecycleMock(...args),
    },
  };
});

vi.mock("../../../api/cephAdminBuckets", async () => {
  const actual = await vi.importActual<typeof import("../../../api/cephAdminBuckets")>("../../../api/cephAdminBuckets");
  return {
    ...actual,
    listCephAdminBuckets: (...args: unknown[]) => listCephAdminBucketsMock(...args),
  };
});

vi.mock("../../../api/cephAdminBucketDetails", async () => {
  const actual = await vi.importActual<typeof import("../../../api/cephAdminBucketDetails")>(
    "../../../api/cephAdminBucketDetails",
  );
  return {
    ...actual,
    listCephAdminBucketObjects: (...args: Parameters<ListCephAdminBucketObjects>) => listCephAdminBucketObjectsMock(...args),
    getCephAdminBucketMetadata: (...args: unknown[]) => getCephAdminBucketMetadataMock(...args),
    getCephAdminBucketProperties: (...args: unknown[]) => getCephAdminBucketPropertiesMock(...args),
    getCephAdminBucketVersioning: (...args: unknown[]) => getCephAdminBucketVersioningMock(...args),
    getCephAdminBucketObjectLock: (...args: unknown[]) => getCephAdminBucketObjectLockMock(...args),
    getCephAdminBucketLifecycle: (...args: unknown[]) => getCephAdminBucketLifecycleMock(...args),
    getCephAdminBucketEncryption: (...args: unknown[]) => getCephAdminBucketEncryptionMock(...args),
    getCephAdminBucketNotifications: (...args: unknown[]) => getCephAdminBucketNotificationsMock(...args),
    getCephAdminBucketLogging: (...args: unknown[]) => getCephAdminBucketLoggingMock(...args),
    getCephAdminBucketWebsite: (...args: unknown[]) => getCephAdminBucketWebsiteMock(...args),
    getCephAdminBucketReplication: (...args: unknown[]) => getCephAdminBucketReplicationMock(...args),
    getCephAdminBucketPolicy: (...args: unknown[]) => getCephAdminBucketPolicyMock(...args),
    getCephAdminBucketAcl: (...args: unknown[]) => getCephAdminBucketAclMock(...args),
    getCephAdminBucketCors: (...args: unknown[]) => getCephAdminBucketCorsMock(...args),
    putCephAdminBucketCors: (...args: unknown[]) => putCephAdminBucketCorsMock(...args),
    getCephAdminBucketTags: (...args: unknown[]) => getCephAdminBucketTagsMock(...args),
    getCephAdminBucketPublicAccessBlock: (...args: unknown[]) => getCephAdminBucketPublicAccessBlockMock(...args),
    putCephAdminBucketLifecycle: (...args: unknown[]) => putCephAdminBucketLifecycleMock(...args),
    setCephAdminBucketVersioning: (...args: unknown[]) => setCephAdminBucketVersioningMock(...args),
    updateCephAdminBucketObjectLock: (...args: unknown[]) => updateCephAdminBucketObjectLockMock(...args),
    deleteCephAdminBucketReplication: (...args: unknown[]) => deleteCephAdminBucketReplicationMock(...args),
    putCephAdminBucketReplication: (...args: unknown[]) => putCephAdminBucketReplicationMock(...args),
  };
});

vi.mock("../../../api/cephAdminMetrics", () => ({
  fetchCephAdminClusterTraffic: (...args: unknown[]) =>
    fetchCephAdminClusterTrafficMock(...args),
}));

vi.mock("../../../api/managerObjects", async () => {
  const actual = await vi.importActual<typeof import("../../../api/managerObjects")>("../../../api/managerObjects");
  return {
    ...actual,
    listManagerObjects: (...args: Parameters<ListManagerObjects>) => listManagerObjectsMock(...args),
  };
});

vi.mock("../../../api/managerContext", async () => {
  const actual = await vi.importActual<typeof import("../../../api/managerContext")>("../../../api/managerContext");
  return {
    ...actual,
    fetchManagerContext: (...args: unknown[]) => fetchManagerContextMock(...args),
  };
});

vi.mock("../../../api/stats", async () => {
  const actual = await vi.importActual<typeof import("../../../api/stats")>("../../../api/stats");
  return {
    ...actual,
    fetchManagerStats: (...args: unknown[]) => fetchManagerStatsMock(...args),
  };
});

vi.mock("../ExecutionContextProvider", () => ({
  useExecutionContext: () => useExecutionContextMock(),
}));

vi.mock("../../cephAdmin/CephAdminEndpointContext", () => ({
  useCephAdminEndpoint: () => useCephAdminEndpointMock(),
}));

function managerCephAccountContext(accountId: string) {
  return {
    contexts: [
      {
        id: accountId,
        endpoint_provider: "ceph",
        storage_endpoint_capabilities: {
          metrics: true,
          replication: true,
          sns: true,
          sse: true,
          static_website: true,
        },
      },
    ],
    selectedContextId: accountId,
    contextIdForApi: accountId,
    requiresContextSelection: true,
    accessMode: "admin",
    managerBucketQuotaEnabled: true,
    managerStatsEnabled: true,
    managerStatsMessage: null,
  };
}

describe("BucketDetailPage replication state", () => {
  afterEach(() => vi.unstubAllGlobals());

  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubGlobal("AbortController", function () { return transferableAbortController(); });
    setSessionUserCache(null);
    window.localStorage.clear();
    useExecutionContextMock.mockReturnValue({
      contexts: [],
      selectedContextId: null,
      contextIdForApi: null,
      requiresContextSelection: false,
      accessMode: "admin",
      managerBucketQuotaEnabled: false,
      managerStatsEnabled: false,
      managerStatsMessage: null,
    });
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: 1,
      selectedEndpoint: {
        name: "endpoint-1",
        capabilities: {
          static_website: true,
          sse: true,
          metrics: true,
          replication: true,
          sns: true,
        },
      },
    });
    getBucketStatsMock.mockResolvedValue({ name: "demo-bucket", used_bytes: null, object_count: null });
    getCephAdminBucketMetadataMock.mockResolvedValue({ creation_date: null });
    getBucketVersioningMock.mockResolvedValue({ status: "Disabled", enabled: false });
    getBucketObjectLockMock.mockResolvedValue({ enabled: false, mode: null, days: null, years: null });
    getBucketLifecycleMock.mockResolvedValue({ rules: [] });
    getBucketEncryptionMock.mockResolvedValue({ rules: [] });
    getBucketNotificationsMock.mockResolvedValue({ configuration: {} });
    getBucketLoggingMock.mockResolvedValue({ enabled: false });
    getBucketWebsiteMock.mockResolvedValue(null);
    getBucketPolicyMock.mockResolvedValue({ policy: null });
    getBucketAclMock.mockResolvedValue({ owner: "owner", grants: [] });
    getBucketCorsMock.mockResolvedValue({ rules: [] });
    getBucketTagsMock.mockResolvedValue({ tags: [] });
    getBucketPublicAccessBlockMock.mockResolvedValue({
      block_public_acls: false,
      ignore_public_acls: false,
      block_public_policy: false,
      restrict_public_buckets: false,
    });
    putBucketLifecycleMock.mockImplementation((_accountId, _bucketName, rules) => Promise.resolve({ rules }));
    getBucketReplicationMock.mockResolvedValue({ configuration: {} });
    listManagerObjectsMock.mockResolvedValue({
      prefix: "",
      objects: [],
      prefixes: [],
      is_truncated: false,
      next_continuation_token: null,
    });
    listCephAdminBucketObjectsMock.mockResolvedValue({
      prefix: "",
      objects: [],
      prefixes: [],
      is_truncated: false,
      next_continuation_token: null,
    });
    listCephAdminBucketsMock.mockResolvedValue({
      items: [{ name: "demo-bucket" }],
    });
    getCephAdminBucketPropertiesMock.mockResolvedValue({
      versioning_status: "Disabled",
      object_lock: { enabled: false, mode: null, days: null, years: null },
      public_access_block: {
        block_public_acls: false,
        ignore_public_acls: false,
        block_public_policy: false,
        restrict_public_buckets: false,
      },
      lifecycle_rules: [],
      cors_rules: [],
    });
    getCephAdminBucketVersioningMock.mockResolvedValue({ status: "Disabled", enabled: false });
    getCephAdminBucketObjectLockMock.mockResolvedValue({ enabled: false, mode: null, days: null, years: null });
    getCephAdminBucketLifecycleMock.mockResolvedValue({ rules: [] });
    getCephAdminBucketEncryptionMock.mockResolvedValue({ rules: [] });
    getCephAdminBucketNotificationsMock.mockResolvedValue({ configuration: {} });
    getCephAdminBucketLoggingMock.mockResolvedValue({ enabled: false });
    getCephAdminBucketWebsiteMock.mockResolvedValue(null);
    getCephAdminBucketPolicyMock.mockResolvedValue({ policy: null });
    getCephAdminBucketAclMock.mockResolvedValue({ owner: "owner", grants: [] });
    getCephAdminBucketCorsMock.mockResolvedValue({ rules: [] });
    getCephAdminBucketTagsMock.mockResolvedValue({ tags: [] });
    getCephAdminBucketPublicAccessBlockMock.mockResolvedValue({
      block_public_acls: false,
      ignore_public_acls: false,
      block_public_policy: false,
      restrict_public_buckets: false,
    });
    putCephAdminBucketLifecycleMock.mockImplementation((_endpointId, _bucketName, rules) => Promise.resolve({ rules }));
    getCephAdminBucketReplicationMock.mockResolvedValue({
      configuration: { Role: "" },
    });
    setCephAdminBucketVersioningMock.mockResolvedValue(undefined);
    updateCephAdminBucketObjectLockMock.mockResolvedValue({
      enabled: true,
      mode: null,
      days: null,
      years: null,
    });
    fetchCephAdminClusterTrafficMock.mockResolvedValue({
      window: "week",
      start: null,
      end: null,
      series: [],
      totals: { bytes_in: 0, bytes_out: 0, ops: 0, success_rate: null },
      bucket_rankings: [],
      user_rankings: [],
      request_breakdown: [],
      category_breakdown: [],
    });
    deleteCephAdminBucketReplicationMock.mockResolvedValue(undefined);
    putBucketCorsMock.mockImplementation((_account, _bucket, rules) => Promise.resolve({ rules }));
    putCephAdminBucketCorsMock.mockImplementation((_endpoint, _bucket, rules) => Promise.resolve({ rules }));
    fetchManagerContextMock.mockResolvedValue({
      access_mode: "admin",
      quota_max_size_bytes: null,
      quota_max_objects: null,
    });
    fetchManagerStatsMock.mockResolvedValue({
      total_buckets: 0,
      total_bytes: 0,
      total_objects: 0,
      bucket_usage: [],
      bucket_overview: {
        bucket_count: 0,
        non_empty_buckets: 0,
        empty_buckets: 0,
      },
    });
  });

  function renderNavigableBucket(
    mode: "manager" | "ceph-admin" = "manager",
    locale?: UiLanguage,
  ) {
    setSessionUserCache({ role: "ui_admin", authType: "password", ui_language: locale });
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    const route = `/${mode}/buckets/demo-bucket?${mode === "manager" ? "ctx=acc-1" : "ep=1"}`;
    const router = createMemoryRouter([
      { path: `/${mode}/buckets/:bucketName`, element: <BucketDetailPage mode={mode} /> },
      { path: `/${mode}/buckets`, element: <p>Bucket inventory</p> },
      { path: "/other", element: <p>Other page</p> },
    ], { initialEntries: ["/other", route] });
    const page = <RouterProvider router={router} />;
    render(locale ? <LanguageProvider>{page}</LanguageProvider> : page);
    return router;
  }

  function warnsBeforeUnload() {
    const event = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(event);
    return event.defaultPrevented;
  }

  it("localizes inactive website and access logging summaries", async () => {
    const user = userEvent.setup();
    const router = renderNavigableBucket("manager", "fr");
    try {
      await user.click(await screen.findByRole("tab", { name: "Propriétés" }));

      expect(await screen.findByText("L’hébergement de site Web statique n’est pas configuré.")).toBeVisible();
      expect(screen.getByText("La journalisation des accès au serveur est désactivée.")).toBeVisible();
      expect(screen.getByText("0 notifications de topic")).toBeVisible();
    } finally {
      router.dispose();
    }
  });

  it("disables CORS saves while JSON is invalid", async () => {
    const user = userEvent.setup();
    const router = renderNavigableBucket();
    try {
      await user.click(screen.getByRole("tab", { name: "Permissions" }));
      const section = screen.getByTestId("bucket-feature-cors");
      await waitFor(() => expect(section).toHaveAttribute("aria-busy", "false"));
      await user.click(within(section).getByRole("button", { name: "JSON" }));
      const dialog = screen.getByRole("dialog", { name: "Edit CORS rules" });

      fireEvent.change(within(dialog).getByLabelText("CORS rules (JSON)"), {
        target: { value: "{invalid" },
      });

      expect(within(dialog).getByText(/Invalid JSON:/)).toBeInTheDocument();
      expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
      expect(putBucketCorsMock).not.toHaveBeenCalled();
    } finally {
      router.dispose();
    }
  });

  it.each(["manager", "ceph-admin"] as const)("guards route, history, context and reload exits from a dirty %s CORS modal", async (mode) => {
    const user = userEvent.setup();
    const router = renderNavigableBucket(mode);
    try {
      await user.click(screen.getByRole("tab", { name: "Permissions" }));
      const section = screen.getByTestId("bucket-feature-cors");
      await waitFor(() => expect(section).toHaveAttribute("aria-busy", "false"));
      expect(warnsBeforeUnload()).toBe(false);
      await user.click(within(section).getByRole("button", { name: "Add rule" }));
      const dialog = screen.getByRole("dialog", { name: "Edit CORS rules" });
      await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
      const editor = within(dialog).getByLabelText("CORS rules (JSON)");
      const draft = '[{"AllowedOrigins":["https://example.org"],"AllowedMethods":["GET"]}]';
      fireEvent.change(editor, { target: { value: draft } });
      expect(putBucketCorsMock).not.toHaveBeenCalled();
      expect(putCephAdminBucketCorsMock).not.toHaveBeenCalled();
      await waitFor(() => expect(warnsBeforeUnload()).toBe(true));

      for (const leave of [
        () => router.navigate(-1),
        () => router.navigate(`?${mode === "manager" ? "ctx=acc-2" : "ep=2"}`),
        () => router.navigate("/other"),
      ]) {
        await act(async () => { void leave(); });
        expect(screen.getAllByRole("dialog", { name: "Discard changes?" })).toHaveLength(1);
        await user.click(screen.getByRole("button", { name: "Keep editing" }));
        expect(router.state.location.pathname).toBe(`/${mode}/buckets/demo-bucket`);
        expect(screen.getByRole("dialog", { name: "Edit CORS rules" })).toBeVisible();
        expect(editor).toHaveValue(draft);
      }

      await act(async () => { void router.navigate(`/${mode}/buckets`); });
      await user.click(screen.getByRole("button", { name: "Discard changes" }));
      expect(await screen.findByText("Bucket inventory")).toBeVisible();
      expect(warnsBeforeUnload()).toBe(false);
    } finally { router.dispose(); }
  }, 15_000); // This combined navigation journey needs headroom on shared CI runners.

  it("preserves unrelated page drafts and protects an open CORS modal from Refresh", async () => {
    const user = userEvent.setup();
    const router = renderNavigableBucket();
    try {
      await user.click(screen.getByRole("tab", { name: "Properties" }));
      const versioning = screen.getByTestId("bucket-feature-versioning");
      await waitFor(() => expect(versioning).toHaveAttribute("aria-busy", "false"));
      await user.click(within(versioning).getByRole("switch", { name: "Enable versioning" }));

      await user.click(screen.getByRole("tab", { name: "Permissions" }));
      const cors = screen.getByTestId("bucket-feature-cors");
      await waitFor(() => expect(cors).toHaveAttribute("aria-busy", "false"));
      await user.click(within(cors).getByRole("button", { name: "Add rule" }));
      const dialog = screen.getByRole("dialog", { name: "Edit CORS rules" });
      await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
      const editor = within(dialog).getByLabelText("CORS rules (JSON)");
      const draft = '[{"AllowedMethods":["GET"],"AllowedOrigins":["https://example.org"]}]';
      fireEvent.change(editor, { target: { value: draft } });
      const corsReads = getBucketCorsMock.mock.calls.length;
      const policyReads = getBucketPolicyMock.mock.calls.length;

      await user.click(screen.getByRole("button", { name: "Refresh" }));
      expect(getBucketCorsMock).toHaveBeenCalledTimes(corsReads);
      expect(getBucketPolicyMock.mock.calls.length).toBeGreaterThan(policyReads);
      expect(editor).toHaveValue(draft);
      expect(putBucketCorsMock).not.toHaveBeenCalled();

      await user.click(within(dialog).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit CORS rules" })).not.toBeInTheDocument());
      expect(putBucketCorsMock).toHaveBeenCalledWith("acc-1", "demo-bucket", JSON.parse(draft));

      await user.click(screen.getByRole("tab", { name: "Properties" }));
      const retainedVersioning = screen.getByTestId("bucket-feature-versioning");
      const retainedVersioningSwitch = within(retainedVersioning).getByRole("switch", { name: "Enable versioning" });
      expect(retainedVersioningSwitch).toBeChecked();
      expect(warnsBeforeUnload()).toBe(true);
      await user.click(retainedVersioningSwitch);
      await waitFor(() => expect(warnsBeforeUnload()).toBe(false));
      await act(async () => { await router.navigate("/other"); });
      expect(screen.getByText("Other page")).toBeVisible();
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    } finally { router.dispose(); }
  });

  it("keeps a failed CORS modal save guarded and releases navigation after a successful retry", async () => {
    const user = userEvent.setup();
    const router = renderNavigableBucket("ceph-admin");
    putCephAdminBucketCorsMock.mockRejectedValueOnce(new Error("Temporary failure"));
    try {
      await user.click(screen.getByRole("tab", { name: "Permissions" }));
      const section = screen.getByTestId("bucket-feature-cors");
      await waitFor(() => expect(section).toHaveAttribute("aria-busy", "false"));
      await user.click(within(section).getByRole("button", { name: "Add rule" }));
      const dialog = screen.getByRole("dialog", { name: "Edit CORS rules" });
      await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
      fireEvent.change(within(dialog).getByLabelText("CORS rules (JSON)"), {
        target: { value: '[{"AllowedMethods":["GET"],"AllowedOrigins":["*"]}]' },
      });
      await user.click(within(dialog).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(putCephAdminBucketCorsMock).toHaveBeenCalledOnce());
      expect(screen.getByRole("dialog", { name: "Edit CORS rules" })).toBeVisible();

      await act(async () => { void router.navigate("/other"); });
      expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeVisible();
      await user.click(screen.getByRole("button", { name: "Keep editing" }));
      await user.click(within(dialog).getByRole("button", { name: "Save" }));
      await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit CORS rules" })).not.toBeInTheDocument());
      await waitFor(() => expect(warnsBeforeUnload()).toBe(false));
      await act(async () => { await router.navigate("/other"); });
      expect(screen.getByText("Other page")).toBeVisible();
    } finally { router.dispose(); }
  });

  it("blocks discarding a CORS modal during a pending write and prevents refresh from overwriting it", async () => {
    const user = userEvent.setup();
    let finishSave!: (value: { rules: Record<string, unknown>[] }) => void;
    putBucketCorsMock.mockReturnValueOnce(new Promise((resolve) => { finishSave = resolve; }));
    const router = renderNavigableBucket();
    try {
      await user.click(screen.getByRole("tab", { name: "Permissions" }));
      const section = screen.getByTestId("bucket-feature-cors");
      await waitFor(() => expect(section).toHaveAttribute("aria-busy", "false"));
      await user.click(within(section).getByRole("button", { name: "Add rule" }));
      const dialog = screen.getByRole("dialog", { name: "Edit CORS rules" });
      await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
      fireEvent.change(within(dialog).getByLabelText("CORS rules (JSON)"), {
        target: { value: '[{"AllowedMethods":["GET"],"AllowedOrigins":["*"]}]' },
      });
      const reads = getBucketCorsMock.mock.calls.length;
      await user.click(within(dialog).getByRole("button", { name: "Save" }));
      await user.click(screen.getByRole("button", { name: "Refresh" }));
      expect(getBucketCorsMock).toHaveBeenCalledTimes(reads);
      await act(async () => { void router.navigate("/other"); });
      expect(screen.getByRole("dialog", { name: "Operation in progress" })).toBeVisible();
      expect(screen.getByRole("button", { name: "Discard changes" })).toBeDisabled();
      expect(warnsBeforeUnload()).toBe(true);
      await user.click(screen.getByRole("button", { name: "Keep editing" }));
      await act(async () => finishSave({ rules: [{ AllowedMethods: ["GET"], AllowedOrigins: ["*"] }] }));
      await waitFor(() => expect(screen.queryByRole("dialog", { name: "Edit CORS rules" })).not.toBeInTheDocument());
      await waitFor(() => expect(warnsBeforeUnload()).toBe(false));
      await act(async () => { await router.navigate("/other"); });
      expect(screen.getByText("Other page")).toBeVisible();
    } finally { router.dispose(); }
  });

  it("renders CORS as a read-only summary and preserves advanced rules in the Visual/JSON modal", async () => {
    const user = userEvent.setup();
    const advancedRule = {
      ID: "advanced-cors",
      AllowedOrigins: ["https://advanced.example"],
      AllowedMethods: ["GET"],
      CustomExtension: { keep: true },
    };
    getCephAdminBucketCorsMock.mockResolvedValue({
      rules: [
        {
          ID: "browser",
          AllowedOrigins: ["https://app.example.com"],
          AllowedMethods: ["GET", "PUT"],
          AllowedHeaders: ["Content-Type"],
          ExposeHeaders: ["ETag"],
          MaxAgeSeconds: 3600,
        },
        advancedRule,
      ],
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("tab", { name: "Permissions" }));
    const section = await screen.findByTestId("bucket-feature-cors");
    await waitFor(() => expect(section).toHaveAttribute("aria-busy", "false"));
    expect(within(section).getByText("2 rules")).toBeInTheDocument();
    expect(within(section).getByRole("table")).toHaveClass("responsive-data-table");
    expect(within(section).getByText("https://app.example.com")).toBeInTheDocument();
    expect(within(section).getByText("GET, PUT")).toBeInTheDocument();
    expect(within(section).queryByRole("textbox")).not.toBeInTheDocument();
    expect(within(section).queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();

    await user.click(within(section).getAllByRole("button", { name: "Edit" })[0]);
    const dialog = screen.getByRole("dialog", { name: "Edit CORS rules" });
    expect(within(dialog).getByRole("tab", { name: "Visual" })).toHaveAttribute("aria-selected", "true");
    expect(within(dialog).getAllByTestId("cors-visual-rule")).toHaveLength(1);
    expect(within(dialog).queryByTestId("cors-advanced-rule")).not.toBeInTheDocument();

    const visualRule = within(dialog).getByTestId("cors-visual-rule");
    const origin = within(visualRule).getByLabelText("Origin 1");
    await user.clear(origin);
    await user.type(origin, "https://new.example.com");
    expect(putCephAdminBucketCorsMock).not.toHaveBeenCalled();

    await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
    const json = within(dialog).getByLabelText("CORS rules (JSON)") as HTMLTextAreaElement;
    const parsed = JSON.parse(json.value);
    expect(parsed[0].AllowedOrigins).toEqual(["https://new.example.com"]);
    expect(parsed[1]).toEqual(advancedRule);

    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
  });

  it("keeps an empty CORS summary editable", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("tab", { name: "Permissions" }));
    const section = await screen.findByTestId("bucket-feature-cors");
    await waitFor(() => expect(section).toHaveAttribute("aria-busy", "false"));
    expect(within(section).getByText("0 rules")).toBeInTheDocument();
    expect(within(section).getByText("No CORS rules configured on this bucket.")).toBeInTheDocument();
    expect(within(section).getByRole("table")).toBeInTheDocument();
    expect(within(section).getByRole("button", { name: "Add rule" })).toBeEnabled();
    expect(within(section).getByRole("button", { name: "JSON" })).toBeEnabled();
  });

  it.each(["manager", "ceph-admin"] as const)("keeps an unchanged configuration save disabled in %s", async (mode) => {
    const user = userEvent.setup();
    setSessionUserCache({ role: "ui_admin" });
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    render(
      <MemoryRouter>
        <BucketDetailPage mode={mode} bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("tab", { name: "Permissions" }));
    const publicAccess = await screen.findByTestId("bucket-feature-block-public-access");
    await waitFor(() => expect(publicAccess).toHaveAttribute("aria-busy", "false"));
    await user.click(within(publicAccess).getByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit block public access" });
    expect(within(dialog).getByRole("button", { name: "Save changes" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
  });

  it("enables only the changed section and treats equivalent JSON as unchanged", async () => {
    const user = userEvent.setup();
    const policy = { Version: "2012-10-17", Statement: [] };
    getCephAdminBucketPolicyMock.mockResolvedValue({ policy });
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>,
    );
    await user.click(screen.getByRole("tab", { name: "Permissions" }));
    const policySection = screen.getByTestId("bucket-feature-policy");
    await user.click(within(policySection).getByRole("button", { name: "JSON" }));
    const dialog = await screen.findByRole("dialog", { name: "Edit bucket policy" });
    await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
    const editor = within(dialog).getByRole("textbox");
    const save = within(dialog).getByRole("button", { name: "Save" });
    await waitFor(() => expect(editor).toHaveValue(JSON.stringify(policy, null, 2)));

    fireEvent.change(editor, { target: { value: '{ "Statement": [], "Version": "2012-10-17" }' } });
    expect(save).toBeDisabled();
    fireEvent.change(editor, { target: { value: '{ "Statement": [{"Effect":"Allow"}], "Version": "2012-10-17" }' } });
    expect(save).toBeEnabled();
    fireEvent.change(editor, { target: { value: JSON.stringify(policy) } });
    expect(save).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));

    const publicAccess = screen.getByTestId("bucket-feature-block-public-access");
    await user.click(within(publicAccess).getByRole("button", { name: "Edit" }));
    const publicAccessDialog = screen.getByRole("dialog", { name: "Edit block public access" });
    const publicAccessSave = within(publicAccessDialog).getByRole("button", { name: "Save changes" });
    expect(publicAccessSave).toBeDisabled();
    const toggle = within(publicAccessDialog).getAllByRole("switch")[0];
    await user.click(toggle);
    expect(publicAccessSave).toBeEnabled();
    await user.click(toggle);
    expect(publicAccessSave).toBeDisabled();
  });

  it("keeps literal tag edits saveable and ignores an empty new row", async () => {
    const user = userEvent.setup();
    getCephAdminBucketTagsMock.mockResolvedValue({ tags: [{ key: "environment", value: "test" }] });
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>,
    );
    await user.click(screen.getByRole("tab", { name: "Properties" }));
    const section = screen.getByTestId("bucket-feature-tags");
    await user.click(within(section).getByRole("button", { name: "Edit" }));
    const dialog = screen.getByRole("dialog", { name: "Edit bucket tags" });
    const value = await within(dialog).findByDisplayValue("test");
    const save = within(dialog).getByRole("button", { name: "Save changes" });
    await user.click(within(dialog).getByRole("button", { name: "Add tag" }));
    expect(save).toBeDisabled();
    fireEvent.change(value, { target: { value: "test " } });
    expect(save).toBeEnabled();
    fireEvent.change(value, { target: { value: "test" } });
    expect(save).toBeDisabled();
  });

  it("retains an Object Lock draft after failure and becomes clean after retry", async () => {
    const user = userEvent.setup();
    updateCephAdminBucketObjectLockMock.mockRejectedValueOnce(new Error("Temporary failure"));
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>,
    );
    await user.click(screen.getByRole("tab", { name: "Properties" }));
    const section = screen.getByTestId("bucket-feature-object-lock");
    await waitFor(() => expect(section).toHaveAttribute("aria-busy", "false"));
    await user.click(within(section).getByRole("button", { name: "Configure" }));
    const dialog = screen.getByRole("dialog", { name: "Configure Object Lock" });
    const save = within(dialog).getByRole("button", { name: "Save changes" });
    const toggle = within(dialog).getByRole("switch", { name: "Enable object lock" });
    expect(save).toBeDisabled();
    expect(updateCephAdminBucketObjectLockMock).not.toHaveBeenCalled();
    await user.click(toggle);
    expect(save).toBeEnabled();
    await user.click(save);
    expect(await within(dialog).findByText("Temporary failure")).toBeVisible();
    expect(toggle).toBeChecked();
    expect(save).toBeEnabled();
    await user.click(save);
    await waitFor(() => expect(within(section).getByRole("status")).toHaveTextContent("Enabled"));
    expect(save).toBeDisabled();
    expect(updateCephAdminBucketObjectLockMock).toHaveBeenCalledTimes(2);
  });

  it("renders the Manager bucket detail header with a working buckets return action", () => {
    useExecutionContextMock.mockReturnValue({
      contexts: [],
      selectedContextId: null,
      contextIdForApi: null,
      requiresContextSelection: true,
      accessMode: "admin",
      managerBucketQuotaEnabled: false,
    });

    render(
      <MemoryRouter initialEntries={["/manager/buckets/demo-bucket"]}>
        <BucketDetailPage bucketNameOverride="demo-bucket" />
      </MemoryRouter>
    );

    expect(screen.getByRole("link", { name: /Back to buckets/i })).toHaveAttribute("href", "/manager/buckets");
  });

  it("supports a history-aware Ceph Admin return action and endpoint-scoped breadcrumb", () => {
    const onBack = vi.fn();
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: null,
      selectedEndpoint: null,
    });

    render(
      <MemoryRouter>
        <BucketDetailPage
          mode="ceph-admin"
          bucketNameOverride="demo-bucket"
          bucketListPathOverride="/ceph-admin/buckets?ep=7"
          onBackToBuckets={onBack}
        />
      </MemoryRouter>
    );

    expect(screen.getByRole("link", { name: "Buckets" })).toHaveAttribute("href", "/ceph-admin/buckets?ep=7");
    fireEvent.click(screen.getByRole("button", { name: /Back to buckets/i }));
    expect(onBack).toHaveBeenCalledOnce();
  });

  it("renders a compact bucket overview using the shared settings-section layout", async () => {
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const dataManagementLabel = await screen.findByRole("heading", { name: "Data management" });
    const overviewSection = dataManagementLabel.closest("[role=tabpanel]") ?? dataManagementLabel.closest("section")?.parentElement;

    expect(overviewSection).not.toBeNull();
    expect(within(overviewSection as HTMLElement).queryByRole("heading", { name: "Bucket demo-bucket" })).not.toBeInTheDocument();
    const expectedHeadings = [
      "Bucket details",
      "Usage",
      "Data protection",
      "Access & exposure",
      "Data management",
    ];
    const overviewHeadings = expectedHeadings.map((heading) =>
      within(overviewSection as HTMLElement).getByRole("heading", { name: heading }),
    );
    for (const heading of expectedHeadings) {
      expect(within(overviewSection as HTMLElement).getByRole("heading", { name: heading })).toBeInTheDocument();
    }
    for (let index = 1; index < overviewHeadings.length; index += 1) {
      expect(
        overviewHeadings[index - 1].compareDocumentPosition(overviewHeadings[index]) & Node.DOCUMENT_POSITION_FOLLOWING,
      ).toBeTruthy();
    }
    expect(within(overviewSection as HTMLElement).queryByRole("heading", { name: "Quotas" })).not.toBeInTheDocument();
    expect(within(overviewSection as HTMLElement).queryByRole("heading", { name: "Active features" })).not.toBeInTheDocument();
    expect(within(overviewSection as HTMLElement).queryByText("Tenant")).not.toBeInTheDocument();
    expect(within(overviewSection as HTMLElement).queryByRole("heading", { name: "Bucket properties" })).not.toBeInTheDocument();
    expect(await within(overviewSection as HTMLElement).findByText("Unavailable")).toBeInTheDocument();
  });

  it("renders feature-state cards and navigates each overview category to its configuration tab", async () => {
    const user = userEvent.setup();
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    getBucketPolicyMock.mockResolvedValue({
      policy: {
        Version: "2012-10-17",
        Statement: [{
          Effect: "Allow",
          Principal: "*",
          Action: "s3:GetObject",
          Resource: "arn:aws:s3:::demo-bucket/*",
        }],
      },
    });
    getBucketLifecycleMock.mockResolvedValue({
      rules: [{ ID: "expire", Status: "Enabled", Filter: { Prefix: "" }, Expiration: { Days: 30 } }],
    });
    getBucketTagsMock.mockResolvedValue({
      tags: [
        { key: "environment", value: "prod" },
        { key: "team", value: "storage" },
      ],
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const policyCard = await screen.findByRole("button", { name: /Bucket policy.*Configured/i });
    expect(policyCard).toHaveAttribute("data-feature-state", "active");

    const publicAccessCard = screen.getByRole("button", { name: /Block public access.*Not blocked/i });
    expect(publicAccessCard).toHaveAttribute("data-feature-state", "warning");

    const lifecycleCard = screen.getByRole("button", { name: /Lifecycle.*1 rule/i });
    expect(lifecycleCard).toHaveAttribute("data-feature-state", "active");

    expect(screen.getByText("environment=prod")).toBeInTheDocument();
    expect(screen.getByText("team=storage")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Storage — Usage & Metrics" }));
    expect(screen.getByRole("tab", { name: "Usage & Metrics" })).toHaveAttribute("aria-selected", "true");

    await user.click(screen.getByRole("tab", { name: "Overview" }));

    await user.click(screen.getByRole("button", { name: /Versioning.*Disabled/i }));
    expect(screen.getByRole("tab", { name: "Properties" })).toHaveAttribute("aria-selected", "true");

    await user.click(screen.getByRole("tab", { name: "Overview" }));
    await user.click(screen.getByRole("button", { name: /Bucket policy.*Configured/i }));
    expect(screen.getByRole("tab", { name: "Permissions" })).toHaveAttribute("aria-selected", "true");

    await user.click(screen.getByRole("tab", { name: "Overview" }));
    await user.click(screen.getByRole("button", { name: /Lifecycle.*1 rule/i }));
    expect(screen.getByRole("tab", { name: "Data management" })).toHaveAttribute("aria-selected", "true");
  });

  it("shows the bucket tenant in details only when it is present", async () => {
    listCephAdminBucketsMock.mockResolvedValueOnce({
      items: [{ name: "demo-bucket", tenant: "tenant-a" }],
    });

    render(
      <MemoryRouter>
        <BucketDetailPage
          mode="ceph-admin"
          bucketNameOverride="demo-bucket"
          cephAdminTenantOverride="tenant-a"
          embedded
        />
      </MemoryRouter>
    );

    const detailsHeading = await screen.findByRole("heading", { name: "Bucket details" });
    const detailsSection = detailsHeading.closest("section");
    expect(detailsSection).not.toBeNull();
    expect(await within(detailsSection as HTMLElement).findByText("Tenant")).toBeInTheDocument();
    expect(within(detailsSection as HTMLElement).getByText("tenant-a")).toBeInTheDocument();
  });

  it("uses remaining account headroom as the effective Manager bucket limit", async () => {
    const gib = 1024 ** 3;
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    getBucketStatsMock.mockResolvedValueOnce({
      name: "demo-bucket",
      used_bytes: gib,
      object_count: 100,
      quota_max_size_bytes: 5 * gib,
      quota_max_objects: 500,
    });
    fetchManagerContextMock.mockResolvedValueOnce({
      access_mode: "admin",
      quota_max_size_bytes: 10 * 1024 ** 3,
      quota_max_objects: 1000,
    });
    fetchManagerStatsMock.mockResolvedValueOnce({
      total_buckets: 4,
      total_bytes: 8 * gib,
      total_objects: 800,
      bucket_usage: [],
      bucket_overview: {
        bucket_count: 4,
        non_empty_buckets: 4,
        empty_buckets: 0,
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const usageHeading = await screen.findByRole("heading", { name: "Usage" });
    const usageSection = usageHeading.closest("section");
    expect(usageSection).not.toBeNull();
    await waitFor(() => expect(fetchManagerStatsMock).toHaveBeenCalledWith("acc-1"));
    expect(within(usageSection as HTMLElement).getAllByText("Bucket quota")).toHaveLength(2);
    expect(within(usageSection as HTMLElement).getAllByText("Account quota")).toHaveLength(2);
    expect(within(usageSection as HTMLElement).getByText("5.0 GB")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("10 GB")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("500")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("1,000")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuetext", "33%");
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Objects quota usage" })).toHaveAttribute("aria-valuetext", "33%");
  });

  it("preserves byte-level account headroom when calculating Manager bucket usage", async () => {
    const gib = 1024 ** 3;
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    getBucketStatsMock.mockResolvedValueOnce({
      name: "demo-bucket",
      used_bytes: 1024,
      object_count: 100,
      quota_max_size_bytes: 5 * gib,
      quota_max_objects: 500,
    });
    fetchManagerContextMock.mockResolvedValueOnce({
      access_mode: "admin",
      quota_max_size_bytes: 8 * gib + 1024,
      quota_max_objects: 1000,
    });
    fetchManagerStatsMock.mockResolvedValueOnce({
      total_buckets: 4,
      total_bytes: 8 * gib,
      total_objects: 800,
      bucket_usage: [],
      bucket_overview: {
        bucket_count: 4,
        non_empty_buckets: 4,
        empty_buckets: 0,
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const usageHeading = await screen.findByRole("heading", { name: "Usage" });
    const usageSection = within(usageHeading.closest("section") as HTMLElement);
    await waitFor(() => {
      expect(usageSection.getByRole("meter", { name: "Storage quota usage" }))
        .toHaveAttribute("aria-valuetext", "50%");
    });
  });

  it("uses Ceph Admin owner quota metadata for the effective bucket limit", async () => {
    listCephAdminBucketsMock.mockResolvedValueOnce({
      items: [{
        name: "demo-bucket",
        tenant: null,
        used_bytes: 100,
        object_count: 100,
        quota_max_size_bytes: 500,
        quota_max_objects: 500,
        owner_used_bytes: 800,
        owner_object_count: 800,
        owner_quota_max_size_bytes: 1000,
        owner_quota_max_objects: 1000,
      }],
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const usageHeading = await screen.findByRole("heading", { name: "Usage" });
    const usageSection = usageHeading.closest("section");
    expect(usageSection).not.toBeNull();
    await waitFor(() => expect(listCephAdminBucketsMock).toHaveBeenCalledWith(1, expect.objectContaining({
      include: ["owner_quota", "owner_quota_usage"],
      with_stats: true,
    })));
    expect(within(usageSection as HTMLElement).getAllByText("Bucket quota")).toHaveLength(2);
    expect(within(usageSection as HTMLElement).getAllByText("Owner quota")).toHaveLength(2);
    expect(within(usageSection as HTMLElement).getByText("500 B")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("500")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("1000 B")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("1,000")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuetext", "33%");
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Objects quota usage" })).toHaveAttribute("aria-valuetext", "33%");
  });

  it("shows only bucket quota lines when no account quota is configured", async () => {
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    getBucketStatsMock.mockResolvedValueOnce({
      name: "demo-bucket",
      used_bytes: 100,
      object_count: 100,
      quota_max_size_bytes: 500,
      quota_max_objects: 500,
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const usageHeading = await screen.findByRole("heading", { name: "Usage" });
    const usageSection = usageHeading.closest("section");
    expect(usageSection).not.toBeNull();
    await waitFor(() => expect(fetchManagerContextMock).toHaveBeenCalled());
    expect(within(usageSection as HTMLElement).getAllByText("Bucket quota")).toHaveLength(2);
    expect(within(usageSection as HTMLElement).queryByText("Account quota")).not.toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuetext", "20%");
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Objects quota usage" })).toHaveAttribute("aria-valuetext", "20%");
  });

  it.each(["admin", "session"] as const)("shows account quota lines in %s mode when no bucket quota is configured", async (accessMode) => {
    const gib = 1024 ** 3;
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    getBucketStatsMock.mockResolvedValueOnce({
      name: "demo-bucket",
      used_bytes: gib,
      object_count: 100,
    });
    fetchManagerContextMock.mockResolvedValueOnce({
      access_mode: accessMode,
      quota_max_size_bytes: 10 * 1024 ** 3,
      quota_max_objects: 1000,
    });
    fetchManagerStatsMock.mockResolvedValueOnce({
      total_buckets: 4,
      total_bytes: 8 * gib,
      total_objects: 800,
      bucket_usage: [],
      bucket_overview: {
        bucket_count: 4,
        non_empty_buckets: 4,
        empty_buckets: 0,
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const usageHeading = await screen.findByRole("heading", { name: "Usage" });
    const usageSection = usageHeading.closest("section");
    expect(usageSection).not.toBeNull();
    await waitFor(() => expect(fetchManagerStatsMock).toHaveBeenCalledWith("acc-1"));
    expect(within(usageSection as HTMLElement).queryByText("Bucket quota")).not.toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getAllByText("Account quota")).toHaveLength(2);
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Storage quota usage" })).toHaveAttribute("aria-valuetext", "33%");
    expect(within(usageSection as HTMLElement).getByRole("meter", { name: "Objects quota usage" })).toHaveAttribute("aria-valuetext", "33%");
  });

  it("keeps the no-quota state when neither bucket nor account quota is configured", async () => {
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("acc-1"));
    getBucketStatsMock.mockResolvedValueOnce({
      name: "demo-bucket",
      used_bytes: 100,
      object_count: 100,
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const usageHeading = await screen.findByRole("heading", { name: "Usage" });
    const usageSection = usageHeading.closest("section");
    expect(usageSection).not.toBeNull();
    await waitFor(() => expect(fetchManagerContextMock).toHaveBeenCalled());
    expect(within(usageSection as HTMLElement).queryByText("Bucket quota")).not.toBeInTheDocument();
    expect(within(usageSection as HTMLElement).queryByText("Account quota")).not.toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("No storage quota configured.")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getByText("No object quota configured.")).toBeInTheDocument();
    expect(within(usageSection as HTMLElement).getAllByText("N/A")).toHaveLength(2);
  });

  it("labels an S3 user owner limit as User quota", async () => {
    const gib = 1024 ** 3;
    useExecutionContextMock.mockReturnValue(managerCephAccountContext("s3u-1"));
    getBucketStatsMock.mockResolvedValueOnce({
      name: "demo-bucket",
      used_bytes: gib,
      object_count: 100,
    });
    fetchManagerContextMock.mockResolvedValueOnce({
      access_mode: "s3_user",
      quota_max_size_bytes: 10 * 1024 ** 3,
      quota_max_objects: 1000,
    });
    fetchManagerStatsMock.mockResolvedValueOnce({
      total_buckets: 4,
      total_bytes: 8 * gib,
      total_objects: 800,
      bucket_usage: [],
      bucket_overview: {
        bucket_count: 4,
        non_empty_buckets: 4,
        empty_buckets: 0,
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const usageHeading = await screen.findByRole("heading", { name: "Usage" });
    const usageSection = usageHeading.closest("section");
    expect(usageSection).not.toBeNull();
    await waitFor(() => expect(fetchManagerStatsMock).toHaveBeenCalledWith("s3u-1"));
    expect(within(usageSection as HTMLElement).getAllByText("User quota")).toHaveLength(2);
    expect(within(usageSection as HTMLElement).queryByText("Account quota")).not.toBeInTheDocument();
  });

  it("shows a read-only object browser for Ceph Admin buckets", async () => {
    const user = userEvent.setup();
    listCephAdminBucketObjectsMock.mockResolvedValue({
      prefix: "",
      objects: [
        {
          key: "reports/summary.csv",
          size: 2048,
          last_modified: "2026-07-16T08:00:00Z",
          storage_class: "STANDARD",
        },
      ],
      prefixes: ["reports/"],
      is_truncated: false,
      next_continuation_token: null,
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Objects" }));

    await waitFor(() =>
      expect(listCephAdminBucketObjectsMock).toHaveBeenCalledWith(1, "demo-bucket", "", null)
    );
    expect(screen.getAllByText("reports/")).not.toHaveLength(0);
    expect(screen.getByText("reports/summary.csv")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "(root)" })).toHaveClass("ui-list-action", "ui-list-action-active");
    expect(screen.getByRole("button", { name: "(root)" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "reports/" })).toHaveClass("ui-list-action");
    expect(screen.getAllByRole("button", { name: "Refresh" })).toHaveLength(1);
    expect(
      screen.getByText("Read-only preview using the selected endpoint's Ceph Admin credentials.")
    ).toBeInTheDocument();
  });

  it("loads the Manager overview contract once and isolates object-tab loading", async () => {
    const user = userEvent.setup();
    useExecutionContextMock.mockReturnValue(
      managerCephAccountContext("acc-ceph"),
    );

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getBucketNotificationsMock).toHaveBeenCalledOnce();
    });

    expect(getBucketStatsMock).toHaveBeenCalledOnce();
    expect(getBucketVersioningMock).toHaveBeenCalledOnce();
    expect(getBucketObjectLockMock).toHaveBeenCalledOnce();
    expect(getBucketLifecycleMock).toHaveBeenCalledOnce();
    expect(getBucketPolicyMock).toHaveBeenCalledOnce();
    expect(getBucketAclMock).toHaveBeenCalledOnce();
    expect(getBucketCorsMock).toHaveBeenCalledOnce();
    expect(getBucketReplicationMock).toHaveBeenCalledOnce();
    expect(getBucketEncryptionMock).toHaveBeenCalledOnce();
    expect(getBucketPublicAccessBlockMock).toHaveBeenCalledOnce();
    expect(getBucketWebsiteMock).toHaveBeenCalledOnce();
    expect(getBucketLoggingMock).toHaveBeenCalledOnce();

    vi.clearAllMocks();
    await user.click(screen.getByRole("tab", { name: "Objects" }));

    await waitFor(() => {
      expect(listManagerObjectsMock).toHaveBeenCalledOnce();
    });
    expect(getBucketStatsMock).not.toHaveBeenCalled();
    expect(getBucketVersioningMock).not.toHaveBeenCalled();
    expect(getBucketLifecycleMock).not.toHaveBeenCalled();
    expect(getBucketNotificationsMock).not.toHaveBeenCalled();
  });

  it("keeps the active tab while isolating late responses from an old account", async () => {
    const user = userEvent.setup();
    let accountId = "acc-old";
    const accountContext = () => managerCephAccountContext(accountId);
    useExecutionContextMock.mockImplementation(accountContext);

    let resolveOldLogging!: (value: {
      enabled: boolean;
      target_bucket: string;
      target_prefix: string;
    }) => void;
    const oldLogging = new Promise<{
      enabled: boolean;
      target_bucket: string;
      target_prefix: string;
    }>((resolve) => {
      resolveOldLogging = resolve;
    });
    getBucketLoggingMock.mockImplementation((requestedAccountId: string) =>
      requestedAccountId === "acc-old"
        ? oldLogging
        : Promise.resolve({
            enabled: true,
            target_bucket: "new-logs",
            target_prefix: "new/",
          })
    );

    const renderPage = () => (
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );
    const view = render(renderPage());

    await waitFor(() => {
      expect(getBucketLoggingMock).toHaveBeenCalledWith("acc-old", "demo-bucket");
    });
    await user.click(screen.getByRole("tab", { name: "Properties" }));

    accountId = "acc-new";
    view.rerender(renderPage());

    const accessLoggingCard = await screen.findByTestId("bucket-feature-access-logging");
    await waitFor(() => {
      expect(within(accessLoggingCard).getByText("new-logs")).toBeInTheDocument();
    });

    await act(async () => {
      resolveOldLogging({
        enabled: true,
        target_bucket: "old-logs",
        target_prefix: "old/",
      });
      await oldLogging;
    });

    expect(within(accessLoggingCard).getByText("new-logs")).toBeInTheDocument();
    expect(within(accessLoggingCard).queryByText("old-logs")).not.toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Properties" })).toHaveAttribute("aria-selected", "true");
  });

  it("uses the shared warning banner when Ceph Admin bucket context is missing", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: null,
      selectedEndpoint: null,
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const endpointWarning = await screen.findByText("Select a Ceph endpoint before managing this bucket.");
    expect(endpointWarning).toHaveClass("ui-caption");
    expect(endpointWarning).toHaveClass("border-amber-200");
  });

  it("hides Manager quota configuration without bucket quota access", async () => {
    useExecutionContextMock.mockReturnValue({
      contexts: [{ id: "ceph-account", name: "Ceph account", endpoint_provider: "ceph" }],
      selectedContextId: "ceph-account",
      contextIdForApi: "ceph-account",
      requiresContextSelection: true,
      accessMode: "admin",
      managerBucketQuotaEnabled: false,
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded hideObjectsTab />
      </MemoryRouter>
    );

    await userEvent.setup().click(await screen.findByRole("tab", { name: "Usage & Metrics" }));
    expect(screen.queryByTestId("bucket-feature-quota")).not.toBeInTheDocument();
  });

  it("shows Manager quota configuration with bucket quota access", async () => {
    const user = userEvent.setup();
    setSessionUserCache({
      role: "ui_user",
      effective_access: buildEffectiveUserAccess({
        manager_tool_access: {
          bucket_compare: false,
          bucket_integrity_check: false,
          bucket_migration: false,
          bucket_purge: false,
          feature_rules: false,
        },
      }),
    });
    useExecutionContextMock.mockReturnValue({
      contexts: [{ id: "ceph-account", name: "Ceph account", endpoint_provider: "ceph" }],
      selectedContextId: "ceph-account",
      contextIdForApi: "ceph-account",
      requiresContextSelection: true,
      accessMode: "admin",
      managerBucketQuotaEnabled: true,
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded hideObjectsTab />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole("tab", { name: "Usage & Metrics" }));
    const currentUsageTitle = screen.getByText("Current usage and quota");
    const quotaFeature = await screen.findByTestId("bucket-feature-quota");
    expect(quotaFeature).toBeInTheDocument();
    expect(currentUsageTitle.compareDocumentPosition(quotaFeature) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("hides Storage Ops quota configuration when the context is not quota eligible", async () => {
    const user = userEvent.setup();
    setSessionUserCache({
      role: "ui_user",
      effective_access: buildEffectiveUserAccess({
        manager_tool_access: {
          bucket_compare: false,
          bucket_integrity_check: false,
          bucket_migration: false,
          bucket_purge: false,
          feature_rules: false,
        },
      }),
    });

    render(
      <MemoryRouter>
        <BucketDetailPage
          bucketNameOverride="demo-bucket"
          contextIdOverride="conn-aws"
          hideQuotaTab
          embedded
          hideObjectsTab
        />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole("tab", { name: "Usage & Metrics" }));
    expect(screen.queryByTestId("bucket-feature-quota")).not.toBeInTheDocument();
  });

  it("treats replication payload with empty role and no rules as not configured", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketReplicationMock).toHaveBeenCalled();
    });

    expect(screen.getByText("Replication")).toBeInTheDocument();
    expect((await screen.findAllByText("Not configured")).length).toBeGreaterThan(0);

    await user.click(screen.getByRole("tab", { name: "Data management" }));
    const replicationCard = await screen.findByTestId("bucket-feature-replication");
    expect(replicationCard).toHaveAttribute("data-feature-state", "neutral");
    expect(within(replicationCard).getByText("0 rules")).toBeInTheDocument();
    expect(within(replicationCard).getByRole("table")).toBeInTheDocument();
    expect(within(replicationCard).getByText("No replication rules configured on this bucket.")).toBeInTheDocument();
    expect(within(replicationCard).getByRole("button", { name: "JSON" })).toBeEnabled();
    expect(within(replicationCard).getByRole("button", { name: "Add rule" })).toBeEnabled();
    expect(within(replicationCard).queryByLabelText("Role ARN")).not.toBeInTheDocument();
    expect(
      screen.getByText("Configure Ceph RGW multisite bucket replication across zones within this bucket's zonegroup.")
    ).toBeInTheDocument();
    expect(screen.queryByText(/cross-zonegroup/i)).not.toBeInTheDocument();
  });

  it("keeps the replication summary read-only and edits rules inside the modal", async () => {
    const user = userEvent.setup();
    getCephAdminBucketReplicationMock.mockResolvedValue({
      configuration: {
        Role: "arn:aws:iam::123456789012:role/replication",
        Rules: [
          {
            ID: "rule-1",
            Status: "Enabled",
            Destination: { Bucket: "arn:aws:s3:::target-bucket" },
          },
        ],
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => expect(getCephAdminBucketReplicationMock).toHaveBeenCalled());
    await user.click(screen.getByRole("tab", { name: "Data management" }));

    const replicationCard = await screen.findByTestId("bucket-feature-replication");
    expect(within(replicationCard).getByText("rule-1")).toBeInTheDocument();
    expect(within(replicationCard).queryByRole("textbox", { name: "ID" })).not.toBeInTheDocument();

    await user.click(within(replicationCard).getByRole("button", { name: "Edit" }));
    const editor = await screen.findByRole("dialog", { name: "Edit replication configuration" });
    const ruleIdInput = within(editor).getByRole("textbox", { name: "ID" });
    expect(ruleIdInput).toHaveValue("rule-1");
    await user.type(ruleIdInput, "-updated");

    expect(ruleIdInput).toHaveFocus();
    expect(within(editor).getByRole("textbox", { name: "ID" })).toBe(ruleIdInput);
    expect(ruleIdInput).toHaveValue("rule-1-updated");
    expect(putCephAdminBucketReplicationMock).not.toHaveBeenCalled();
  });

  it("uses contextual shared confirmations for destructive bucket configuration actions", async () => {
    const user = userEvent.setup();
    getCephAdminBucketEncryptionMock.mockResolvedValue({ rules: [{ ApplyServerSideEncryptionByDefault: { SSEAlgorithm: "AES256" } }] });
    getCephAdminBucketTagsMock.mockResolvedValue({ tags: [{ key: "environment", value: "test" }] });
    getCephAdminBucketPolicyMock.mockResolvedValue({ policy: { Version: "2012-10-17", Statement: [] } });
    getCephAdminBucketCorsMock.mockResolvedValue({ rules: [{ AllowedMethods: ["GET"], AllowedOrigins: ["*"] }] });
    getCephAdminBucketWebsiteMock.mockResolvedValue({
      index_document: "index.html",
      error_document: null,
      redirect_all_requests_to: null,
      routing_rules: [],
    });
    getCephAdminBucketReplicationMock.mockResolvedValue({
      configuration: {
        Role: "arn:aws:iam::123456789012:role/replication",
        Rules: [{ ID: "rule-1", Status: "Enabled", Destination: { Bucket: "arn:aws:s3:::target" } }],
      },
    });
    getCephAdminBucketLoggingMock.mockResolvedValue({ enabled: true, target_bucket: "logs", target_prefix: "demo/" });
    getCephAdminBucketNotificationsMock.mockResolvedValue({
      configuration: { TopicConfigurations: [{ Id: "topic-1", TopicArn: "arn:aws:sns:::events", Events: ["s3:ObjectCreated:*"] }] },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const assertConfirmation = async (
      cardTestId: string,
      editorTitle: string,
      destructiveAction: string,
      confirmationTitle: string,
    ) => {
      const card = await screen.findByTestId(cardTestId);
      await user.click(within(card).getByRole("button", { name: "Edit" }));
      const editor = screen.getByRole("dialog", { name: editorTitle });
      const button = within(editor).getByRole("button", { name: destructiveAction });
      await waitFor(() => expect(button).toBeEnabled());
      await user.click(button);
      const confirmation = screen.getByRole("dialog", { name: confirmationTitle });
      expect(within(confirmation).getByText("demo-bucket")).toBeInTheDocument();
      await user.click(within(confirmation).getByRole("button", { name: "Cancel" }));
      await user.click(within(editor).getByRole("button", { name: "Cancel" }));
    };

    await user.click(screen.getByRole("tab", { name: "Properties" }));
    await assertConfirmation("bucket-feature-tags", "Edit bucket tags", "Clear", "Clear all bucket tags?");

    await user.click(screen.getByRole("tab", { name: "Permissions" }));
    const policyCard = await screen.findByTestId("bucket-feature-policy");
    expect(within(policyCard).getByRole("button", { name: "JSON" })).toBeEnabled();

    await user.click(screen.getByRole("tab", { name: "Properties" }));
    await assertConfirmation("bucket-feature-website", "Edit static website", "Delete", "Delete static website configuration?");
    await assertConfirmation("bucket-feature-access-logging", "Edit server access logging", "Disable", "Disable server access logging?");

    const notificationsCard = await screen.findByTestId("bucket-feature-notifications");
    expect(within(notificationsCard).getByRole("button", { name: "JSON" })).toBeEnabled();

    await user.click(screen.getByRole("tab", { name: "Data management" }));
    const replicationCard = await screen.findByTestId("bucket-feature-replication");
    expect(within(replicationCard).getByRole("button", { name: "JSON" })).toBeEnabled();
    expect(within(replicationCard).queryByRole("button", { name: "Clear" })).not.toBeInTheDocument();
  }, 15_000);

  it("preserves bucket tag row identity when removing another draft", async () => {
    const user = userEvent.setup();
    getCephAdminBucketTagsMock.mockResolvedValue({
      tags: [
        { key: "environment", value: "test" },
        { key: "owner", value: "platform" },
      ],
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Properties" }));
    const tagsCard = await screen.findByTestId("bucket-feature-tags");
    await user.click(within(tagsCard).getByRole("button", { name: "Edit" }));
    const tagsDialog = screen.getByRole("dialog", { name: "Edit bucket tags" });
    const tagKeyInputs = within(tagsDialog).getAllByPlaceholderText("Tag key");
    const ownerInput = tagKeyInputs[1];
    const firstTagRow = tagKeyInputs[0].closest<HTMLElement>("[data-tag-row]");
    if (!firstTagRow) throw new Error("Expected first bucket tag row");

    await user.click(within(firstTagRow).getByRole("button", { name: "Remove" }));

    expect(within(tagsDialog).getAllByPlaceholderText("Tag key")[0]).toBe(ownerInput);
    expect(ownerInput).toHaveValue("owner");
  });

  it("disables replication when the endpoint capability is disabled", async () => {
    const user = userEvent.setup();
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: 1,
      selectedEndpoint: {
        name: "endpoint-1",
        capabilities: {
          static_website: true,
          sse: true,
          metrics: true,
          replication: false,
        },
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    expect(screen.queryByText("Replication")).not.toBeInTheDocument();

    await user.click(screen.getByRole("tab", { name: "Data management" }));

    expect(getCephAdminBucketReplicationMock).not.toHaveBeenCalled();
    const replicationCard = await screen.findByTestId("bucket-feature-replication");
    expect(replicationCard).toHaveAttribute("data-feature-state", "disabled");
    expect(within(replicationCard).getByText("Bucket replication is disabled on this endpoint.")).toBeInTheDocument();
    expect(within(replicationCard).getByRole("button", { name: "JSON" })).toBeDisabled();
    expect(within(replicationCard).getByRole("button", { name: "Add rule" })).toBeDisabled();
    expect(within(replicationCard).queryByRole("button", { name: "Clear" })).not.toBeInTheDocument();
    expect(within(replicationCard).queryByLabelText("Role ARN")).not.toBeInTheDocument();
  });

  it("shows the Notifications overview count when SNS is enabled", async () => {
    getCephAdminBucketNotificationsMock.mockResolvedValueOnce({
      configuration: {
        TopicConfigurations: [
          {
            Id: "topic-1",
            TopicArn: "arn:aws:sns:us-east-1:123456789012:bucket-events",
            Events: ["s3:ObjectCreated:*"],
          },
        ],
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketNotificationsMock).toHaveBeenCalled();
    });

    expect(screen.getAllByText("Notifications")).toHaveLength(1);
    expect(screen.getAllByText("1 notification")).toHaveLength(1);
  });

  it("hides the Notifications overview item when SNS is disabled", async () => {
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: 1,
      selectedEndpoint: {
        name: "endpoint-1",
        capabilities: {
          static_website: true,
          sse: true,
          metrics: true,
          replication: true,
          sns: false,
        },
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(listCephAdminBucketsMock).toHaveBeenCalled();
    });

    expect(screen.queryByText("Notifications")).not.toBeInTheDocument();
  });

  it("keeps notifications card neutral for TopicConfigurations empty draft-equivalent payload", async () => {
    const user = userEvent.setup();
    getCephAdminBucketNotificationsMock.mockResolvedValueOnce({
      configuration: { TopicConfigurations: [] },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketNotificationsMock).toHaveBeenCalled();
    });

    await user.click(screen.getByRole("tab", { name: "Properties" }));
    const notificationsCard = await screen.findByTestId("bucket-feature-notifications");
    expect(notificationsCard).toHaveAttribute("data-feature-state", "neutral");
  });

  it("automatically enables versioning before saving object lock", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Properties" }));

    const objectLockCard = await screen.findByTestId("bucket-feature-object-lock");
    await user.click(within(objectLockCard).getByRole("button", { name: "Configure" }));
    const objectLockDialog = screen.getByRole("dialog", { name: "Configure Object Lock" });
    const objectLockSwitch = within(objectLockDialog).getByLabelText("Enable object lock");
    await user.click(objectLockSwitch);

    const objectLockSaveButton = within(objectLockDialog).getByRole("button", { name: "Save changes" });
    expect(objectLockSaveButton).toBeEnabled();
    await user.click(objectLockSaveButton);

    await waitFor(() => {
      expect(setCephAdminBucketVersioningMock).toHaveBeenCalledWith(1, "demo-bucket", true, null);
      expect(updateCephAdminBucketObjectLockMock).toHaveBeenCalled();
    });

    const versioningCallOrder = setCephAdminBucketVersioningMock.mock.invocationCallOrder[0];
    const objectLockCallOrder = updateCephAdminBucketObjectLockMock.mock.invocationCallOrder[0];
    expect(versioningCallOrder).toBeLessThan(objectLockCallOrder);
  });

  it("does not render replication info card in Usage & Metrics", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketReplicationMock).toHaveBeenCalled();
    });

    await user.click(screen.getByRole("tab", { name: "Usage & Metrics" }));
    expect(screen.queryByText("Replication / multisite")).not.toBeInTheDocument();
  });

  it("keeps Properties cards visible when public access block is unavailable", async () => {
    const user = userEvent.setup();
    getCephAdminBucketPublicAccessBlockMock.mockRejectedValueOnce(unsupportedFeatureError());

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketPublicAccessBlockMock).toHaveBeenCalled();
    });

    await user.click(screen.getByRole("tab", { name: "Properties" }));

    expect(await screen.findByTestId("bucket-feature-versioning")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-object-lock")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-tags")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-encryption")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-website")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-access-logging")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-notifications")).toBeInTheDocument();
  });

  it("keeps non-versioning Properties cards visible when versioning is unavailable", async () => {
    const user = userEvent.setup();
    getCephAdminBucketVersioningMock.mockRejectedValue(new Error("versioning unavailable"));

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Properties" }));

    expect(await screen.findByText("versioning unavailable")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-object-lock")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-tags")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-website")).toBeInTheDocument();
  });

  it("keeps non-object-lock Properties cards visible when Object Lock is unavailable", async () => {
    const user = userEvent.setup();
    getCephAdminBucketObjectLockMock.mockRejectedValue(new Error("object lock unavailable"));

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Properties" }));

    expect(await screen.findByText("object lock unavailable")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-versioning")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-tags")).toBeInTheDocument();
    expect(screen.getByTestId("bucket-feature-access-logging")).toBeInTheDocument();
  });

  it("renders Lifecycle as a read-only collection with row and advanced edit actions", async () => {
    const user = userEvent.setup();
    getCephAdminBucketLifecycleMock.mockResolvedValue({
      rules: [
        {
          ID: "expire-old-versions",
          Status: "Enabled",
          Filter: { Prefix: "archive/" },
          NoncurrentVersionExpiration: { NoncurrentDays: 90 },
          AbortIncompleteMultipartUpload: { DaysAfterInitiation: 30 },
        },
      ],
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Data management" }));

    const lifecycle = await screen.findByTestId("bucket-feature-lifecycle");
    expect(lifecycle).toHaveAttribute("data-feature-presentation", "collection");
    expect(within(lifecycle).getByText("1 rule")).toBeInTheDocument();
    const table = within(lifecycle).getByRole("table");
    expect(table).toHaveClass("responsive-data-table");
    expect(within(table).getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
    expect(within(table).getByRole("columnheader", { name: "Manage" })).toBeInTheDocument();
    expect(within(table).getByRole("button", { name: "Edit" })).toBeEnabled();
    expect(within(table).getByRole("button", { name: "Remove" })).toBeEnabled();
    expect(within(table).getByRole("switch", { name: "expire-old-versions enabled" })).toBeChecked();
    expect(within(lifecycle).getByRole("button", { name: "Advanced editor" })).toBeEnabled();
  });

  it("edits Lifecycle transactionally in the Visual/JSON dialog and saves only on Save", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketLifecycleMock).toHaveBeenCalled();
    });

    await user.click(screen.getByRole("tab", { name: "Data management" }));
    const lifecycle = await screen.findByTestId("bucket-feature-lifecycle");
    expect(within(lifecycle).getByText("0 rules")).toBeInTheDocument();
    expect(within(lifecycle).getByRole("table")).toBeInTheDocument();
    await user.click(within(lifecycle).getByRole("button", { name: "Add rule" }));

    const dialog = screen.getByRole("dialog", { name: "Edit lifecycle rules" });
    expect(within(dialog).getByRole("tab", { name: "Visual" })).toHaveAttribute("aria-selected", "true");
    expect(putCephAdminBucketLifecycleMock).not.toHaveBeenCalled();

    const visualRule = within(dialog).getByTestId("lifecycle-visual-rule");
    await user.click(within(visualRule).getByText("Expiration and cleanup"));
    await user.type(within(visualRule).getByLabelText("Expire noncurrent versions after (days)"), "90");
    expect(putCephAdminBucketLifecycleMock).not.toHaveBeenCalled();

    await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
    const jsonEditor = within(dialog).getByLabelText("Lifecycle rules (JSON)") as HTMLTextAreaElement;
    expect(JSON.parse(jsonEditor.value)[0]).toMatchObject({
      Status: "Enabled",
      NoncurrentVersionExpiration: { NoncurrentDays: 90 },
    });

    fireEvent.change(jsonEditor, { target: { value: "{invalid" } });
    expect(within(dialog).getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.change(jsonEditor, {
      target: {
        value: JSON.stringify([
          {
            Status: "Enabled",
            NoncurrentVersionExpiration: { NoncurrentDays: 90 },
          },
        ]),
      },
    });

    await user.click(within(dialog).getByRole("tab", { name: "Visual" }));
    expect(within(dialog).getByLabelText("Expire noncurrent versions after (days)")).toHaveValue(90);
    expect(putCephAdminBucketLifecycleMock).not.toHaveBeenCalled();

    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() => {
      expect(putCephAdminBucketLifecycleMock).toHaveBeenCalled();
    });

    const savedRules = putCephAdminBucketLifecycleMock.mock.calls[0][2] as Record<string, unknown>[];
    expect(savedRules).toHaveLength(1);
    expect(savedRules[0]).toMatchObject({
      Status: "Enabled",
      NoncurrentVersionExpiration: { NoncurrentDays: 90 },
    });
    expect(savedRules[0]).not.toHaveProperty("Expiration");
    expect(screen.queryByRole("dialog", { name: "Edit lifecycle rules" })).not.toBeInTheDocument();
    expect(within(lifecycle).getByText("1 rule")).toBeInTheDocument();
  });

  it("keeps advanced Lifecycle rules read-only in Visual mode and fully available in JSON", async () => {
    const user = userEvent.setup();
    const advancedRule = {
      ID: "advanced-rule",
      Status: "Enabled",
      Filter: { And: { Prefix: "archive/", Tags: [{ Key: "tier", Value: "cold" }] } },
      Expiration: { Date: "2030-01-01T00:00:00Z" },
      CustomCephField: { keep: true },
    };
    getCephAdminBucketLifecycleMock.mockResolvedValue({ rules: [advancedRule] });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Data management" }));
    const lifecycle = await screen.findByTestId("bucket-feature-lifecycle");
    await user.click(within(lifecycle).getByRole("button", { name: "Edit" }));

    const dialog = screen.getByRole("dialog", { name: "Edit lifecycle rules" });
    const advanced = within(dialog).getByTestId("lifecycle-advanced-rule");
    expect(within(advanced).getByText("Advanced rule — edit in JSON")).toBeInTheDocument();
    expect(within(advanced).getByRole("button", { name: "Remove rule" })).toBeEnabled();

    await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
    const jsonEditor = within(dialog).getByLabelText("Lifecycle rules (JSON)") as HTMLTextAreaElement;
    expect(JSON.parse(jsonEditor.value)).toEqual([advancedRule]);
  });

  it("guards dirty Lifecycle dismissal with Escape and restores focus to Edit after discard", async () => {
    const user = userEvent.setup();
    getCephAdminBucketLifecycleMock.mockResolvedValue({
      rules: [
        {
          ID: "focus-rule",
          Status: "Enabled",
          Filter: { Prefix: "logs/" },
          Expiration: { Days: 30 },
        },
      ],
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await user.click(screen.getByRole("tab", { name: "Data management" }));
    const lifecycle = await screen.findByTestId("bucket-feature-lifecycle");
    const editButton = within(lifecycle).getByRole("button", { name: "Edit" });
    await user.click(editButton);

    const dialog = screen.getByRole("dialog", { name: "Edit lifecycle rules" });
    const idInput = within(dialog).getByLabelText("ID (optional)");
    await waitFor(() => expect(idInput).toHaveFocus());
    await user.clear(idInput);
    await user.type(idInput, "changed-rule");

    await user.keyboard("{Escape}");
    expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeVisible();
    expect(screen.getByRole("dialog", { name: "Edit lifecycle rules" })).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(within(dialog).getByLabelText("ID (optional)")).toHaveValue("changed-rule");

    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(screen.queryByRole("dialog", { name: "Edit lifecycle rules" })).not.toBeInTheDocument();
    await waitFor(() => expect(editButton).toHaveFocus());
    expect(putCephAdminBucketLifecycleMock).not.toHaveBeenCalled();
  });

  it("disables server access logging when the endpoint does not implement it", async () => {
    const user = userEvent.setup();
    getCephAdminBucketLoggingMock.mockRejectedValue(unsupportedFeatureError());

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketLoggingMock).toHaveBeenCalled();
    });

    await user.click(screen.getByRole("tab", { name: "Properties" }));

    const accessLoggingCard = await screen.findByTestId("bucket-feature-access-logging");
    expect(accessLoggingCard).toHaveAttribute("data-feature-state", "disabled");
    expect(within(accessLoggingCard).getByRole("button", { name: "Configure" })).toBeDisabled();
    expect(within(accessLoggingCard).queryByLabelText("Enable server access logging")).not.toBeInTheDocument();
    expect(within(accessLoggingCard).queryByLabelText("Target bucket")).not.toBeInTheDocument();
    expect(within(accessLoggingCard).queryByLabelText("Target prefix (optional)")).not.toBeInTheDocument();
  });

  it("disables JSON feature cards when the endpoint reports the feature as unsupported", async () => {
    const user = userEvent.setup();
    getCephAdminBucketNotificationsMock.mockRejectedValue(unsupportedFeatureError());

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketNotificationsMock).toHaveBeenCalled();
    });

    await user.click(screen.getByRole("tab", { name: "Properties" }));

    const notificationsCard = await screen.findByTestId("bucket-feature-notifications");
    expect(notificationsCard).toHaveAttribute("data-feature-state", "disabled");
    expect(within(notificationsCard).getByRole("button", { name: "JSON" })).toBeDisabled();
    expect(within(notificationsCard).getByRole("button", { name: "Add notification" })).toBeDisabled();
    expect(within(notificationsCard).queryByRole("textbox")).not.toBeInTheDocument();
  });

  it("does not disable feature cards for non-implementation-unrelated errors", async () => {
    const user = userEvent.setup();
    getCephAdminBucketLoggingMock.mockRejectedValue(
      structuredApiError(403, "Access denied"),
    );

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getCephAdminBucketLoggingMock).toHaveBeenCalled();
    });

    await user.click(screen.getByRole("tab", { name: "Properties" }));

    const accessLoggingCard = await screen.findByTestId("bucket-feature-access-logging");
    const accessDeniedMessage = within(accessLoggingCard).getByText("Access denied");
    expect(accessDeniedMessage).toBeInTheDocument();
    expect(accessDeniedMessage).toHaveClass("ui-caption");
    expect(accessLoggingCard).toHaveAttribute("data-feature-state", "neutral");
    const configure = within(accessLoggingCard).getByRole("button", { name: "Configure" });
    expect(configure).toBeEnabled();
    await user.click(configure);
    const dialog = screen.getByRole("dialog", { name: "Edit server access logging" });
    const save = within(dialog).getByRole("button", { name: "Save changes" });
    expect(save).toBeDisabled();
    const toggle = within(dialog).getByLabelText("Enable server access logging");
    expect(toggle).toBeEnabled();
    await user.click(toggle);
    expect(save).toBeEnabled();
  });

  it("keeps bucket Metrics available for non-Ceph manager endpoints", async () => {
    const user = userEvent.setup();
    useExecutionContextMock.mockReturnValue({
      contexts: [
        {
          kind: "connection",
          id: "conn-aws",
          display_name: "AWS connection",
          tags: [],
          endpoint_tags: [],
          endpoint_provider: "aws",
          storage_endpoint_capabilities: { metrics: true, usage: true },
          capabilities: { can_manage_iam: false, sts_capable: false, admin_api_capable: false },
        },
      ],
      selectedContextId: "conn-aws",
      contextIdForApi: "conn-aws",
      requiresContextSelection: true,
      accessMode: "connection",
      managerBucketQuotaEnabled: false,
      managerStatsEnabled: false,
      managerStatsMessage: "Supervision credentials are not configured for this endpoint.",
    });

    render(
      <MemoryRouter>
        <BucketDetailPage bucketNameOverride="demo-bucket" embedded hideObjectsTab />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(getBucketStatsMock).toHaveBeenCalledWith("conn-aws", "demo-bucket", { with_stats: false });
    });

    const metricsTab = screen.getByRole("tab", { name: "Usage & Metrics" });

    await user.click(metricsTab);

    expect(screen.getByText("Current usage and quota")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Traffic" })).not.toBeInTheDocument();
    expect(
      screen.getByText("Supervision credentials are not configured for this endpoint.")
    ).toBeInTheDocument();
  });

  it("keeps bucket Metrics clickable for Ceph endpoints with metrics enabled", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    const metricsTab = screen.getByRole("tab", { name: "Usage & Metrics" });

    await user.click(metricsTab);

    expect(await screen.findByText("Current usage and quota")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Refresh" })).toHaveLength(1);
    const trafficTitle = screen.getByRole("heading", { name: "Traffic" });
    const inventoryTitle = screen.getByRole("heading", { name: "Inventory statistics" });
    expect(trafficTitle).toHaveClass("ui-section");
    expect(trafficTitle.compareDocumentPosition(inventoryTitle) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.queryByText("Bucket: demo-bucket")).not.toBeInTheDocument();
  });

  it("keeps bucket Metrics available for Ceph endpoints when metrics capability is disabled", async () => {
    const user = userEvent.setup();
    useCephAdminEndpointMock.mockReturnValue({
      selectedEndpointId: 1,
      selectedEndpoint: {
        name: "endpoint-1",
        capabilities: {
          static_website: true,
          sse: true,
          metrics: false,
        },
      },
    });

    render(
      <MemoryRouter>
        <BucketDetailPage mode="ceph-admin" bucketNameOverride="demo-bucket" embedded />
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(listCephAdminBucketsMock).toHaveBeenCalled();
    });

    const metricsTab = screen.getByRole("tab", { name: "Usage & Metrics" });

    await user.click(metricsTab);

    expect(screen.getByText("Current usage and quota")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Traffic" })).not.toBeInTheDocument();
    expect(screen.getByText(/BucketReef usage stats calculated from bucket listings/)).toBeInTheDocument();
  });
});
