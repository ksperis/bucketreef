import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, MemoryRouter, RouterProvider, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BucketIndexCheckProgress } from "../../api/bucketIndexCheck";
import { setSessionUserCache } from "../../utils/workspaces";

const mocks = vi.hoisted(() => ({
  streamCephAdminBucketIndexChecks: vi.fn(),
}));

vi.mock("../../api/bucketIndexCheck", async () => {
  const actual = await vi.importActual<typeof import("../../api/bucketIndexCheck")>("../../api/bucketIndexCheck");
  return { ...actual, streamCephAdminBucketIndexChecks: mocks.streamCephAdminBucketIndexChecks };
});

import CephAdminBucketIndexCheckPage from "./CephAdminBucketIndexCheckPage";

describe("CephAdminBucketIndexCheckPage", () => {
  it("runs read-only tenant-aware index checks and renders partial failures", async () => {
    mocks.streamCephAdminBucketIndexChecks.mockResolvedValue({
      status: "completed_with_errors",
      total_buckets: 2,
      completed_buckets: 2,
      failed_buckets: 1,
      started_at: "2026-01-01T00:00:00Z",
      finished_at: "2026-01-01T00:00:01Z",
      buckets: [
        { name: "bucket-a", tenant: "tenant_a", status: "completed", duration_seconds: 0.1, operation: "check_bucket_index", message: "index clean" },
        { name: "bucket-b", status: "failed", duration_seconds: 0.2, operation: "check_bucket_index", message: "index mismatch" },
      ],
    });

    render(
      <MemoryRouter>
        <CephAdminBucketIndexCheckPage
          endpointId={7}
          endpointName="Lab"
          targets={[{ name: "bucket-a", tenant: "tenant_a" }, { name: "bucket-b" }]}
          onClose={vi.fn()}
        />
      </MemoryRouter>
    );

    expect(screen.getByText(/bulk action is read-only/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Run index checks" }));

    await waitFor(() => expect(mocks.streamCephAdminBucketIndexChecks).toHaveBeenCalledTimes(1));
    expect(mocks.streamCephAdminBucketIndexChecks).toHaveBeenCalledWith(
      7,
      { targets: [{ name: "bucket-a", tenant: "tenant_a" }, { name: "bucket-b" }], parallelism: 4 },
      expect.objectContaining({ signal: expect.any(AbortSignal), onProgress: expect.any(Function) })
    );
    expect(await screen.findByText("index mismatch")).toBeInTheDocument();
    expect(screen.getByText("1 bucket index check failed.")).toBeInTheDocument();
  });
});

describe("CephAdminBucketIndexCheckPage running operation", () => {
  function mockPendingChecks() {
    mocks.streamCephAdminBucketIndexChecks.mockImplementationOnce((_endpointId, _payload, options) =>
      new Promise((_resolve, reject) => {
        const progressEvent: BucketIndexCheckProgress = {
          request_id: null,
          stage: "prepare",
          bucket_name: "bucket-a",
          tenant: "tenant_a",
          total_buckets: 2,
          completed_buckets: 0,
          failed_buckets: 0,
          message: "Checking bucket-a",
        };
        options?.onProgress?.(progressEvent);
        options.signal.addEventListener("abort", () => {
          reject(new DOMException("This operation was aborted.", "AbortError"));
        });
      }),
    );
  }

  function NavigationProbe() {
    const navigate = useNavigate();
    return (
      <button type="button" onClick={() => navigate("/buckets?endpoint=9")}>
        Switch endpoint
      </button>
    );
  }

  function renderGuardedWorkspace() {
    const router = createMemoryRouter(
      [
        {
          path: "/",
          element: (
            <>
              <CephAdminBucketIndexCheckPage
                endpointId={7}
                endpointName="Lab"
                targets={[{ name: "bucket-a", tenant: "tenant_a" }, { name: "bucket-b" }]}
                onClose={() => undefined}
              />
              <NavigationProbe />
            </>
          ),
        },
        { path: "/buckets", element: <div>Bucket selection</div> },
      ],
      { initialEntries: ["/"] },
    );
    render(<RouterProvider router={router} />);
    return router;
  }

  beforeEach(() => {
    vi.clearAllMocks();
    setSessionUserCache({ role: "ui_user", authType: "password" });
  });

  afterEach(() => {
    setSessionUserCache(null);
  });

  it("closes the flow before the checks start", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(
      <MemoryRouter>
        <CephAdminBucketIndexCheckPage
          endpointId={7}
          endpointName="Lab"
          targets={[{ name: "bucket-a", tenant: "tenant_a" }]}
          onClose={onClose}
        />
      </MemoryRouter>,
    );

    expect(screen.getByRole("button", { name: "Back to bucket selection" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Back to bucket selection" }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(mocks.streamCephAdminBucketIndexChecks).not.toHaveBeenCalled();
  });

  it("stops running checks in place, keeps the last state and never relaunches", async () => {
    const user = userEvent.setup();
    mockPendingChecks();
    render(
      <MemoryRouter>
        <CephAdminBucketIndexCheckPage
          endpointId={7}
          endpointName="Lab"
          targets={[{ name: "bucket-a", tenant: "tenant_a" }, { name: "bucket-b" }]}
          onClose={() => undefined}
        />
      </MemoryRouter>,
    );

    await user.click(screen.getByRole("button", { name: "Run index checks" }));
    await screen.findByText("Checking bucket-a");

    // Returning is locked while the checks run; stopping is the dedicated control.
    expect(screen.getByRole("button", { name: "Back to bucket selection" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Stop" }));

    expect(await screen.findByText("Bucket index checks stopped.")).toBeInTheDocument();
    // The last reported progress stays visible after the stop.
    expect(screen.getByText("Checking bucket-a")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back to bucket selection" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Run index checks" })).toBeInTheDocument();
    expect(mocks.streamCephAdminBucketIndexChecks).toHaveBeenCalledTimes(1);
  });

  it("guards page and endpoint navigation while the checks run", async () => {
    const user = userEvent.setup();
    mockPendingChecks();
    renderGuardedWorkspace();

    await user.click(screen.getByRole("button", { name: "Run index checks" }));
    await screen.findByText("Checking bucket-a");

    await user.click(screen.getByRole("button", { name: "Switch endpoint" }));
    const dialog = await screen.findByRole("dialog", { name: "Operation in progress" });
    expect(within(dialog).getByRole("button", { name: "Leave page" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Stay here" }));

    // The refused navigation left the running operation untouched.
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(mocks.streamCephAdminBucketIndexChecks).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText("Bucket index checks stopped.");
    await user.click(screen.getByRole("button", { name: "Switch endpoint" }));
    expect(await screen.findByText("Bucket selection")).toBeInTheDocument();
  });
});
