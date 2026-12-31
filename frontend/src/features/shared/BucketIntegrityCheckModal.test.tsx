import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BucketIntegrityPayload, BucketIntegrityProgress, BucketIntegrityResult } from "../../api/bucketIntegrity";
import { setSessionUserCache } from "../../utils/workspaces";
import BucketIntegrityCheckModal from "./BucketIntegrityCheckModal";

const streamManagerBucketIntegrityCheckMock = vi.fn();
const streamCephAdminBucketIntegrityCheckMock = vi.fn();
const streamStorageOpsBucketIntegrityCheckMock = vi.fn();

vi.mock("../../api/bucketIntegrity", async () => {
  const actual = await vi.importActual<typeof import("../../api/bucketIntegrity")>("../../api/bucketIntegrity");
  return {
    ...actual,
    streamManagerBucketIntegrityCheck: (...args: unknown[]) => streamManagerBucketIntegrityCheckMock(...args),
    streamCephAdminBucketIntegrityCheck: (...args: unknown[]) => streamCephAdminBucketIntegrityCheckMock(...args),
    streamStorageOpsBucketIntegrityCheck: (...args: unknown[]) => streamStorageOpsBucketIntegrityCheckMock(...args),
  };
});

function buildIntegrityResult(): BucketIntegrityResult {
  return {
    status: "completed_with_errors",
    total_buckets: 2,
    completed_buckets: 2,
    listed_count: 3,
    checked_count: 3,
    failed_count: 1,
    bytes_read: 3072,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: "2026-01-01T00:00:03Z",
    buckets: [
      {
        bucket_name: "bucket-a",
        context_id: "ctx-1",
        context_name: "Context 1",
        status: "completed_with_errors",
        listed_count: 2,
        checked_count: 2,
        failed_count: 1,
        bytes_read: 1024,
        duration_seconds: 1.2,
        failures_sample: [
          {
            bucket_name: "bucket-a",
            stage: "get",
            key: "broken.txt",
            version_id: "v1",
            message: "AccessDenied: denied",
          },
        ],
      },
      {
        bucket_name: "bucket-b",
        context_id: "ctx-1",
        context_name: "Context 1",
        status: "passed",
        listed_count: 1,
        checked_count: 1,
        failed_count: 0,
        bytes_read: 2048,
        duration_seconds: 0.6,
        failures_sample: [],
      },
    ],
  };
}

async function runIntegrityCheck() {
  const user = userEvent.setup();
  render(
    <BucketIntegrityCheckModal
      mode="manager"
      contextId="ctx-1"
      contextName="Context 1"
      targets={[{ bucketName: "bucket-a" }, { bucketName: "bucket-b" }]}
      onClose={() => undefined}
    />
  );
  await user.click(screen.getByRole("button", { name: "Run check" }));
  await waitFor(() => {
    expect(streamManagerBucketIntegrityCheckMock).toHaveBeenCalledTimes(1);
  });
  expect(await screen.findByText("Showing 2 / 2 bucket results.")).toBeInTheDocument();
  return user;
}

function closestDetails(element: HTMLElement): HTMLDetailsElement {
  const details = element.closest("details");
  if (!(details instanceof HTMLDetailsElement)) {
    throw new Error("Expected element to be inside a details element.");
  }
  return details;
}

describe("BucketIntegrityCheckModal results", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    streamManagerBucketIntegrityCheckMock.mockResolvedValue(buildIntegrityResult());
    streamCephAdminBucketIntegrityCheckMock.mockResolvedValue(buildIntegrityResult());
    streamStorageOpsBucketIntegrityCheckMock.mockResolvedValue(buildIntegrityResult());
  });

  it("renders expandable bucket details with affected object rows", async () => {
    const user = await runIntegrityCheck();

    const bucketDetails = closestDetails(screen.getByText("bucket-a"));
    expect(bucketDetails).not.toHaveAttribute("open");

    await user.click(within(bucketDetails).getByText("bucket-a"));

    expect(bucketDetails).toHaveAttribute("open");
    expect(within(bucketDetails).getByText("Affected objects")).toBeInTheDocument();
    expect(within(bucketDetails).getByText("broken.txt")).toBeInTheDocument();
    expect(within(bucketDetails).getByText("v1")).toBeInTheDocument();
    expect(within(bucketDetails).getByText("AccessDenied: denied")).toBeInTheDocument();
  });

  it("distinguishes missing error details from an error-free bucket", async () => {
    const result = buildIntegrityResult();
    result.buckets[0].failures_sample = [];
    streamManagerBucketIntegrityCheckMock.mockResolvedValueOnce(result);
    const user = await runIntegrityCheck();
    const failedBucket = closestDetails(screen.getByText("bucket-a"));
    await user.click(within(failedBucket).getByText("bucket-a"));
    expect(within(failedBucket).getByText("Only 0 of 1 error is visible.")).toBeInTheDocument();
    expect(within(failedBucket).getByText("Error details are unavailable for this bucket.")).toBeInTheDocument();
    expect(within(failedBucket).queryByText("No affected objects reported for this bucket.")).not.toBeInTheDocument();

    const passedBucket = closestDetails(screen.getByText("bucket-b"));
    await user.click(within(passedBucket).getByText("bucket-b"));
    expect(within(passedBucket).getByText("No affected objects reported for this bucket.")).toBeInTheDocument();
  });

  it("runs HEAD mode by default and GET mode when selected", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <BucketIntegrityCheckModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />
    );

    const maxMbInput = screen.getByLabelText("Max MB per object") as HTMLInputElement;
    expect(maxMbInput).toBeDisabled();
    const modeGroup = screen.getByRole("group", { name: "Bucket integrity check mode" });
    expect(within(modeGroup).getByRole("button", { name: "HEAD only" })).toHaveAttribute("aria-pressed", "true");

    const runButton = screen.getByRole("button", { name: "Run check" });
    expect(runButton).toHaveClass("ui-button-base");
    await user.click(runButton);
    await waitFor(() => {
      expect(streamManagerBucketIntegrityCheckMock).toHaveBeenCalledTimes(1);
    });
    let payload = streamManagerBucketIntegrityCheckMock.mock.calls[0][1] as BucketIntegrityPayload;
    expect(payload.check_mode).toBe("head");
    expect(payload.max_mb_per_object).toBeUndefined();

    vi.clearAllMocks();
    streamManagerBucketIntegrityCheckMock.mockResolvedValue(buildIntegrityResult());
    rerender(
      <BucketIntegrityCheckModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />
    );

    await user.click(within(modeGroup).getByRole("button", { name: "GET body" }));
    expect(within(modeGroup).getByRole("button", { name: "GET body" })).toHaveAttribute("aria-pressed", "true");
    const enabledMaxMbInput = screen.getByLabelText("Max MB per object") as HTMLInputElement;
    expect(enabledMaxMbInput).not.toBeDisabled();
    await user.type(enabledMaxMbInput, "1.5");
    await user.click(screen.getByRole("button", { name: "Run check" }));
    await waitFor(() => {
      expect(streamManagerBucketIntegrityCheckMock).toHaveBeenCalledTimes(1);
    });
    payload = streamManagerBucketIntegrityCheckMock.mock.calls[0][1] as BucketIntegrityPayload;
    expect(payload.check_mode).toBe("get");
    expect(payload.max_mb_per_object).toBe(1.5);
  });

  it.each([10, 0])("keeps the integrity bar indeterminate while the listed total keeps growing (listed: %s)", async (listed) => {
    const progressEvent: BucketIntegrityProgress = {
      request_id: "progress-1",
      stage: "verify",
      bucket_name: "bucket-a",
      context_id: "ctx-1",
      context_name: "Context 1",
      total_buckets: 2,
      completed_buckets: 1,
      listed_count: listed,
      checked_count: 5,
      failed_count: 1,
      bytes_read: 2048,
      message: "Checking bucket-a",
    };
    streamManagerBucketIntegrityCheckMock.mockImplementationOnce(async (...args: unknown[]) => {
      const options = args[2] as { onProgress?: (event: BucketIntegrityProgress) => void };
      options.onProgress?.(progressEvent);
      return buildIntegrityResult();
    });

    const user = userEvent.setup();
    render(
      <BucketIntegrityCheckModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }, { bucketName: "bucket-b" }]}
        onClose={() => undefined}
      />
    );

    await user.click(screen.getByRole("button", { name: "Run check" }));

    expect(await screen.findByText("bucket-a - verify")).toBeInTheDocument();
    expect(screen.getByText(`Objects: 5 / ${listed} · Read: 2.0 KB`)).toBeInTheDocument();
    expect(screen.getByText("Buckets: 1 / 2 · Errors: 1")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Bucket integrity progress" });
    // The listed total is not a stable denominator: the announced progress
    // stays indeterminate and the pulse respects reduced motion.
    expect(bar).not.toHaveAttribute("aria-valuenow");
    expect(bar.firstElementChild).toHaveClass("animate-pulse", "motion-reduce:animate-none");
  });

  it("does not announce a percentage when a checked batch precedes the next listing", async () => {
    const user = userEvent.setup();
    streamManagerBucketIntegrityCheckMock.mockImplementationOnce(async (...args: unknown[]) => {
      const options = args[2] as { onProgress?: (event: BucketIntegrityProgress) => void };
      // First batch fully checked: a checked/listed ratio would claim 100%.
      options.onProgress?.({
        request_id: "progress-1",
        stage: "verify",
        bucket_name: "bucket-a",
        context_id: "ctx-1",
        context_name: "Context 1",
        total_buckets: 2,
        completed_buckets: 0,
        listed_count: 5,
        checked_count: 5,
        failed_count: 0,
        bytes_read: 1024,
        message: "Checking bucket-a",
      });
      // The listing keeps growing afterwards; no determinate percentage is owed.
      options.onProgress?.({
        request_id: "progress-1",
        stage: "verify",
        bucket_name: "bucket-a",
        context_id: "ctx-1",
        context_name: "Context 1",
        total_buckets: 2,
        completed_buckets: 0,
        listed_count: 8,
        checked_count: 5,
        failed_count: 0,
        bytes_read: 2048,
        message: "Checking bucket-a",
      });
      return buildIntegrityResult();
    });
    render(
      <BucketIntegrityCheckModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />
    );

    await user.click(screen.getByRole("button", { name: "Run check" }));

    expect(await screen.findByText("Objects: 5 / 8 · Read: 2.0 KB")).toBeInTheDocument();
    const bar = screen.getByRole("progressbar", { name: "Bucket integrity progress" });
    expect(bar).not.toHaveAttribute("aria-valuenow");
  });

  it("filters bucket results by object text, status, and error state", async () => {
    const user = await runIntegrityCheck();

    await user.type(screen.getByPlaceholderText("Filter by bucket, context, object, or error"), "broken");
    expect(screen.getByText("Showing 1 / 2 bucket results.")).toBeInTheDocument();
    expect(screen.getByText("bucket-a")).toBeInTheDocument();
    expect(screen.queryByText("bucket-b")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Reset filters" }));
    await user.selectOptions(screen.getByLabelText("Filter integrity status"), "passed");
    expect(screen.getByText("Showing 1 / 2 bucket results.")).toBeInTheDocument();
    expect(screen.getByText("bucket-b")).toBeInTheDocument();
    expect(screen.queryByText("bucket-a")).not.toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText("Filter integrity status"), "all");
    await user.selectOptions(screen.getByLabelText("Filter integrity errors"), "with_errors");
    expect(screen.getByText("Showing 1 / 2 bucket results.")).toBeInTheDocument();
    expect(screen.getByText("bucket-a")).toBeInTheDocument();
    expect(screen.queryByText("bucket-b")).not.toBeInTheDocument();
  });
});

describe("BucketIntegrityCheckModal running operation", () => {
  function mockPendingCheck() {
    streamManagerBucketIntegrityCheckMock.mockImplementationOnce((_contextId, _payload, options) =>
      new Promise((_resolve, reject) => {
        const progressEvent: BucketIntegrityProgress = {
          request_id: "progress-1",
          stage: "verify",
          bucket_name: "bucket-a",
          context_id: "ctx-1",
          context_name: "Context 1",
          total_buckets: 2,
          completed_buckets: 1,
          listed_count: 10,
          checked_count: 5,
          failed_count: 0,
          bytes_read: 2048,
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
      <button type="button" onClick={() => navigate("/buckets?ctx=2")}>
        Switch context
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
              <BucketIntegrityCheckModal
                mode="manager"
                contextId="ctx-1"
                contextName="Context 1"
                targets={[{ bucketName: "bucket-a" }]}
                onClose={() => undefined}
              />
              <NavigationProbe />
            </>
          ),
        },
        { path: "/buckets", element: <div>Bucket list</div> },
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

  it("closes the flow before the check starts", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(
      <BucketIntegrityCheckModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={onClose}
      />,
    );

    expect(screen.getByRole("button", { name: "Back to bucket selection" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Back to bucket selection" }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(streamManagerBucketIntegrityCheckMock).not.toHaveBeenCalled();
  });

  it("stops a running check in place, keeps the last state and never relaunches", async () => {
    const user = userEvent.setup();
    mockPendingCheck();
    render(
      <BucketIntegrityCheckModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Run check" }));
    await screen.findByText("Objects: 5 / 10 · Read: 2.0 KB");

    // Returning is locked while the check runs; stopping is the dedicated control.
    expect(screen.getByRole("button", { name: "Back to bucket selection" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Stop" }));

    expect(await screen.findByText("Check stopped.")).toBeInTheDocument();
    // The last reported progress stays visible after the stop.
    expect(screen.getByText("Objects: 5 / 10 · Read: 2.0 KB")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back to bucket selection" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Run check" })).toBeInTheDocument();
    expect(streamManagerBucketIntegrityCheckMock).toHaveBeenCalledTimes(1);
  });

  it("guards page and context navigation while the check runs", async () => {
    const user = userEvent.setup();
    mockPendingCheck();
    renderGuardedWorkspace();

    await user.click(screen.getByRole("button", { name: "Run check" }));
    await screen.findByText("Objects: 5 / 10 · Read: 2.0 KB");

    await user.click(screen.getByRole("button", { name: "Switch context" }));
    const dialog = await screen.findByRole("dialog", { name: "Operation in progress" });
    expect(within(dialog).getByRole("button", { name: "Leave page" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Stay here" }));

    // The refused navigation left the running operation untouched.
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(streamManagerBucketIntegrityCheckMock).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText("Check stopped.");
    await user.click(screen.getByRole("button", { name: "Switch context" }));
    expect(await screen.findByText("Bucket list")).toBeInTheDocument();
  });
});
