import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { BucketPurgePayload, BucketPurgeProgress, BucketPurgeResult } from "../../api/bucketPurge";
import { setSessionUserCache } from "../../utils/workspaces";
import BucketPurgeRunModal from "./BucketPurgeRunModal";

const streamManagerBucketPurgeMock = vi.fn();
const streamManagerBucketDeleteWithPurgeMock = vi.fn();
const streamCephAdminBucketPurgeMock = vi.fn();
const streamStorageOpsBucketPurgeMock = vi.fn();

vi.mock("../../api/bucketPurge", async () => {
  const actual = await vi.importActual<typeof import("../../api/bucketPurge")>("../../api/bucketPurge");
  return {
    ...actual,
    streamManagerBucketPurge: (...args: unknown[]) => streamManagerBucketPurgeMock(...args),
    streamManagerBucketDeleteWithPurge: (...args: unknown[]) => streamManagerBucketDeleteWithPurgeMock(...args),
    streamCephAdminBucketPurge: (...args: unknown[]) => streamCephAdminBucketPurgeMock(...args),
    streamStorageOpsBucketPurge: (...args: unknown[]) => streamStorageOpsBucketPurgeMock(...args),
  };
});

function buildPurgeResult(): BucketPurgeResult {
  return {
    status: "completed_with_errors",
    total_buckets: 2,
    completed_buckets: 2,
    listed_objects: 4,
    listed_versions: 3,
    deleted_objects: 4,
    deleted_versions: 2,
    failed_count: 1,
    bucket_deleted: false,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: "2026-01-01T00:00:03Z",
    buckets: [
      {
        bucket_name: "bucket-a",
        context_id: "ctx-1",
        context_name: "Context 1",
        status: "completed_with_errors",
        listed_objects: 2,
        listed_versions: 2,
        deleted_objects: 2,
        deleted_versions: 1,
        failed_count: 1,
        bucket_deleted: false,
        duration_seconds: 1.2,
        failures_sample: [
          {
            bucket_name: "bucket-a",
            stage: "delete",
            key: "broken.txt",
            version_id: "v1",
            count: 1,
            message: "AccessDenied: denied",
          },
        ],
      },
      {
        bucket_name: "bucket-b",
        context_id: "ctx-1",
        context_name: "Context 1",
        status: "completed",
        listed_objects: 2,
        listed_versions: 1,
        deleted_objects: 2,
        deleted_versions: 1,
        failed_count: 0,
        bucket_deleted: false,
        duration_seconds: 0.6,
        failures_sample: [],
      },
    ],
  };
}

function closestDetails(element: HTMLElement): HTMLDetailsElement {
  const details = element.closest("details");
  if (!(details instanceof HTMLDetailsElement)) {
    throw new Error("Expected element to be inside a details element.");
  }
  return details;
}

describe("BucketPurgeRunModal", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    streamManagerBucketPurgeMock.mockImplementation((_contextId, _payload, options) => {
      options?.onProgress?.({
        stage: "delete",
        total_buckets: 2,
        completed_buckets: 1,
        listed_objects: 4,
        listed_versions: 3,
        deleted_objects: 3,
        deleted_versions: 1,
        total_entries_estimate: 7,
        total_entries_final: false,
        failed_count: 0,
        bucket_deleted: false,
      });
      return Promise.resolve(buildPurgeResult());
    });
    streamManagerBucketDeleteWithPurgeMock.mockImplementation((_contextId, _bucketName, _payload, options) => {
      options?.onProgress?.({
        stage: "delete_bucket",
        total_buckets: 1,
        completed_buckets: 0,
        listed_objects: 2,
        listed_versions: 1,
        deleted_objects: 2,
        deleted_versions: 1,
        total_entries_estimate: 3,
        total_entries_final: true,
        failed_count: 0,
        bucket_deleted: false,
      });
      return Promise.resolve({
        ...buildPurgeResult(),
        status: "completed",
        total_buckets: 1,
        completed_buckets: 1,
        failed_count: 0,
        bucket_deleted: true,
        buckets: [
          {
            ...buildPurgeResult().buckets[0],
            status: "completed",
            failed_count: 0,
            bucket_deleted: true,
            failures_sample: [],
          },
        ],
      });
    });
    streamCephAdminBucketPurgeMock.mockResolvedValue(buildPurgeResult());
    streamStorageOpsBucketPurgeMock.mockResolvedValue(buildPurgeResult());
  });

  it("requires the exact confirmation before starting the manager purge", async () => {
    const user = userEvent.setup();
    render(
      <BucketPurgeRunModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }, { bucketName: "bucket-b" }]}
        onClose={() => undefined}
      />
    );

    const startButton = screen.getByRole("button", { name: "Start purge" });
    expect(startButton).toHaveClass("ui-button-base");
    expect(startButton).toBeDisabled();
    await user.type(screen.getByLabelText("Type PURGE 2 BUCKETS"), "PURGE 1 BUCKETS");
    expect(startButton).toBeDisabled();
    await user.clear(screen.getByLabelText("Type PURGE 2 BUCKETS"));
    await user.type(screen.getByLabelText("Type PURGE 2 BUCKETS"), "PURGE 2 BUCKETS");
    await user.click(startButton);

    await waitFor(() => {
      expect(streamManagerBucketPurgeMock).toHaveBeenCalledTimes(1);
    });
    const payload = streamManagerBucketPurgeMock.mock.calls[0][1] as BucketPurgePayload;
    expect(payload).toMatchObject({
      targets: ["bucket-a", "bucket-b"],
      parallelism: 10,
      include_versions: true,
      confirmation: "PURGE 2 BUCKETS",
    });
    expect(await screen.findByText((_, node) => node?.textContent === "4 / at least 7 entries deleted")).toBeInTheDocument();
    expect(screen.getByText(/Total still being discovered/)).toBeInTheDocument();
    expect(screen.getByText("Purge completed with errors.")).toBeInTheDocument();
  });

  it("keeps the purge bar indeterminate while the entry total is discovered", async () => {
    const user = userEvent.setup();
    streamManagerBucketPurgeMock.mockImplementationOnce((_contextId, _payload, options) => {
      options?.onProgress?.({
        stage: "delete",
        total_buckets: 1,
        completed_buckets: 0,
        listed_objects: 4,
        listed_versions: 0,
        deleted_objects: 4,
        deleted_versions: 0,
        total_entries_estimate: null,
        total_entries_final: false,
        failed_count: 0,
        bucket_deleted: false,
      });
      return Promise.resolve(buildPurgeResult());
    });
    render(
      <BucketPurgeRunModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />
    );

    await user.type(screen.getByLabelText("Type PURGE 1 BUCKETS"), "PURGE 1 BUCKETS");
    await user.click(screen.getByRole("button", { name: "Start purge" }));

    expect(await screen.findByText((_, node) => node?.textContent === "4 / at least 4 entries deleted")).toBeInTheDocument();
    const progressBar = screen.getByRole("progressbar", { name: "Bucket purge progress" });
    // A discovered total is not a measurement: no determinate percentage is
    // announced, and the pulse respects the reduced-motion preference.
    expect(progressBar).not.toHaveAttribute("aria-valuenow");
    expect(progressBar.firstElementChild).toHaveClass("animate-pulse", "motion-reduce:animate-none");
  });

  it("announces a determinate purge percentage only on the final total", async () => {
    const user = userEvent.setup();
    streamManagerBucketPurgeMock.mockImplementationOnce((_contextId, _payload, options) => {
      options?.onProgress?.({
        stage: "delete",
        total_buckets: 1,
        completed_buckets: 0,
        listed_objects: 8,
        listed_versions: 0,
        deleted_objects: 4,
        deleted_versions: 0,
        total_entries_estimate: 8,
        total_entries_final: true,
        failed_count: 0,
        bucket_deleted: false,
      });
      return Promise.resolve(buildPurgeResult());
    });
    render(
      <BucketPurgeRunModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />
    );

    await user.type(screen.getByLabelText("Type PURGE 1 BUCKETS"), "PURGE 1 BUCKETS");
    await user.click(screen.getByRole("button", { name: "Start purge" }));

    expect(await screen.findByText("4 / 8 entries deleted")).toBeInTheDocument();
    const progressBar = screen.getByRole("progressbar", { name: "Bucket purge progress" });
    expect(progressBar).toHaveAttribute("aria-valuenow", "50");
    expect(progressBar.firstElementChild).not.toHaveClass("animate-pulse");
  });

  it("renders expandable bucket purge failures", async () => {
    const user = userEvent.setup();
    render(
      <BucketPurgeRunModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }, { bucketName: "bucket-b" }]}
        onClose={() => undefined}
      />
    );

    await user.type(screen.getByLabelText("Type PURGE 2 BUCKETS"), "PURGE 2 BUCKETS");
    await user.click(screen.getByRole("button", { name: "Start purge" }));
    await screen.findByText("Purge completed with errors.");
    const bucketElement = screen.getAllByText("bucket-a").find((element) => element.closest("details"));
    if (!bucketElement) {
      throw new Error("Expected bucket result details for bucket-a.");
    }
    const bucketDetails = closestDetails(bucketElement);
    await user.click(within(bucketDetails).getByText("bucket-a"));

    expect(bucketDetails).toHaveAttribute("open");
    expect(within(bucketDetails).getByText("broken.txt")).toBeInTheDocument();
    expect(within(bucketDetails).getByText("v1")).toBeInTheDocument();
    expect(within(bucketDetails).getByText("AccessDenied: denied")).toBeInTheDocument();
  });

  it("builds storage ops target payloads with context ids", async () => {
    const user = userEvent.setup();
    render(
      <BucketPurgeRunModal
        mode="storage-ops"
        targets={[{ bucketName: "bucket-a", contextId: "s3u-1", contextName: "S3 User 1" }]}
        onClose={() => undefined}
      />
    );

    await user.type(screen.getByLabelText("Type PURGE 1 BUCKETS"), "PURGE 1 BUCKETS");
    await user.click(screen.getByRole("button", { name: "Start purge" }));
    await waitFor(() => {
      expect(streamStorageOpsBucketPurgeMock).toHaveBeenCalledTimes(1);
    });
    expect(streamStorageOpsBucketPurgeMock.mock.calls[0][0]).toMatchObject({
      targets: [{ context_id: "s3u-1", bucket_name: "bucket-a" }],
      confirmation: "PURGE 1 BUCKETS",
    });
  });

  it("runs manager delete with purge with the delete confirmation phrase", async () => {
    const user = userEvent.setup();
    streamManagerBucketPurgeMock.mockClear();
    render(
      <BucketPurgeRunModal
        mode="manager-delete"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />
    );

    const deleteButton = screen.getByRole("button", { name: "Delete bucket" });
    expect(deleteButton).toBeDisabled();
    expect(
      screen.getByText(
        "This deletes current objects, historical versions, and delete markers, then removes the bucket and its S3 configuration."
      )
    ).toBeInTheDocument();
    await user.type(screen.getByLabelText("Type DELETE BUCKET bucket-a"), "DELETE BUCKET bucket-a");
    await user.click(deleteButton);

    await waitFor(() => {
      expect(streamManagerBucketPurgeMock).not.toHaveBeenCalled();
      expect(streamManagerBucketDeleteWithPurgeMock).toHaveBeenCalledTimes(1);
    });
    expect(streamManagerBucketDeleteWithPurgeMock.mock.calls[0][0]).toBe("ctx-1");
    expect(streamManagerBucketDeleteWithPurgeMock.mock.calls[0][1]).toBe("bucket-a");
    expect(streamManagerBucketDeleteWithPurgeMock.mock.calls[0][2]).toMatchObject({
      parallelism: 10,
      confirmation: "DELETE BUCKET bucket-a",
    });
  });
});

describe("BucketPurgeRunModal running operation", () => {
  function pendingProgress(): BucketPurgeProgress {
    return {
      request_id: "progress-1",
      stage: "delete",
      bucket_name: "bucket-a",
      context_id: "ctx-1",
      context_name: "Context 1",
      total_buckets: 1,
      completed_buckets: 0,
      listed_objects: 4,
      listed_versions: 2,
      deleted_objects: 3,
      deleted_versions: 1,
      total_entries_estimate: 7,
      total_entries_final: false,
      failed_count: 0,
      bucket_deleted: false,
      message: null,
    };
  }

  function mockPendingPurge() {
    streamManagerBucketPurgeMock.mockImplementationOnce((_contextId, _payload, options) =>
      new Promise((_resolve, reject) => {
        options?.onProgress?.(pendingProgress());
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

  function renderGuardedWorkspace(onClose: () => void) {
    const router = createMemoryRouter(
      [
        {
          path: "/",
          element: (
            <>
              <BucketPurgeRunModal
                mode="manager"
                contextId="ctx-1"
                contextName="Context 1"
                targets={[{ bucketName: "bucket-a" }]}
                onClose={onClose}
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

  it("closes the flow before the purge starts", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    render(
      <BucketPurgeRunModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={onClose}
      />,
    );

    expect(screen.getByRole("button", { name: "Back to buckets" })).toBeEnabled();
    await user.click(screen.getByRole("button", { name: "Back to buckets" }));

    expect(onClose).toHaveBeenCalledTimes(1);
    expect(streamManagerBucketPurgeMock).not.toHaveBeenCalled();
  });

  it("stops a running purge in place, keeps the last state and never relaunches", async () => {
    const user = userEvent.setup();
    mockPendingPurge();
    render(
      <BucketPurgeRunModal
        mode="manager"
        contextId="ctx-1"
        contextName="Context 1"
        targets={[{ bucketName: "bucket-a" }]}
        onClose={() => undefined}
      />,
    );

    await user.type(screen.getByLabelText("Type PURGE 1 BUCKETS"), "PURGE 1 BUCKETS");
    await user.click(screen.getByRole("button", { name: "Start purge" }));
    await screen.findByText("4 / at least 7 entries deleted");

    // Returning is locked while the purge runs; stopping is the dedicated control.
    expect(screen.getByRole("button", { name: "Back to buckets" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Stop" }));

    expect(await screen.findByText("Purge stopped.")).toBeInTheDocument();
    // The last reported progress stays visible after the stop.
    expect(screen.getByText("4 / at least 7 entries deleted")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Back to buckets" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Start purge" })).toBeInTheDocument();
    expect(streamManagerBucketPurgeMock).toHaveBeenCalledTimes(1);
  });

  it("guards page and context navigation while the purge runs", async () => {
    const user = userEvent.setup();
    mockPendingPurge();
    renderGuardedWorkspace(() => undefined);

    await user.type(screen.getByLabelText("Type PURGE 1 BUCKETS"), "PURGE 1 BUCKETS");
    await user.click(screen.getByRole("button", { name: "Start purge" }));
    await screen.findByText("4 / at least 7 entries deleted");

    await user.click(screen.getByRole("button", { name: "Switch context" }));
    const dialog = await screen.findByRole("dialog", { name: "Operation in progress" });
    expect(within(dialog).getByRole("button", { name: "Leave page" })).toBeDisabled();
    await user.click(within(dialog).getByRole("button", { name: "Stay here" }));

    // The refused navigation left the running operation untouched.
    expect(screen.getByRole("button", { name: "Stop" })).toBeInTheDocument();
    expect(streamManagerBucketPurgeMock).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Stop" }));
    await screen.findByText("Purge stopped.");
    await user.click(screen.getByRole("button", { name: "Switch context" }));
    expect(await screen.findByText("Bucket list")).toBeInTheDocument();
  });
});
