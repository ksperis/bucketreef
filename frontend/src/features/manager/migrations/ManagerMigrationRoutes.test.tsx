import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { BucketMigrationDetail } from "../../../api/managerMigrations";
import ManagerMigrationDetailPage from "./ManagerMigrationDetailPage";
import ManagerMigrationsListPage from "./ManagerMigrationsListPage";
import ManagerMigrationWizardPage from "./ManagerMigrationWizardPage";

const listExecutionContextsMock = vi.fn();
const listBucketsMock = vi.fn();
const listManagerMigrationsMock = vi.fn();
const getManagerMigrationMock = vi.fn();
const streamManagerMigrationMock = vi.fn();

vi.mock("../../../api/executionContexts", () => ({
  listExecutionContexts: (...args: unknown[]) => listExecutionContextsMock(...args),
  listExecutionContextOptions: async () => ({
    items: [{ id: "tgt-ctx", display_name: "Target", endpoint_id: 2, endpoint_url: "https://target.example.test" }],
    total: 1,
    page: 1,
    page_size: 25,
    has_next: false,
  }),
}));

vi.mock("../../../api/managerBuckets", () => ({
  listBuckets: (...args: unknown[]) => listBucketsMock(...args),
  listBucketOptions: async () => ({
    items: [{ name: "bucket-a" }],
    total: 1,
    page: 1,
    page_size: 25,
    has_next: false,
  }),
}));

vi.mock("../../../api/managerMigrations", async () => {
  const actual = await vi.importActual("../../../api/managerMigrations");
  return {
    ...actual,
    listManagerMigrations: (...args: unknown[]) => listManagerMigrationsMock(...args),
    getManagerMigration: (...args: unknown[]) => getManagerMigrationMock(...args),
    streamManagerMigration: (...args: unknown[]) => streamManagerMigrationMock(...args),
    createManagerMigration: vi.fn(),
    updateManagerMigration: vi.fn(),
    runManagerMigrationPrecheck: vi.fn(),
    pauseManagerMigration: vi.fn(),
    resumeManagerMigration: vi.fn(),
    continueManagerMigration: vi.fn(),
    startManagerMigration: vi.fn(),
    stopManagerMigration: vi.fn(),
    retryManagerMigrationItem: vi.fn(),
    retryFailedManagerMigrationItems: vi.fn(),
    deleteManagerMigration: vi.fn(),
  };
});

vi.mock("../ExecutionContextProvider", () => ({
  useExecutionContext: () => ({
    selectedContextId: "src-ctx",
    requiresContextSelection: true,
    contexts: [
      { id: "src-ctx", display_name: "Source", endpoint_id: 1, endpoint_url: "https://source.example.test" },
      { id: "tgt-ctx", display_name: "Target", endpoint_id: 2, endpoint_url: "https://target.example.test" },
    ],
  }),
}));

function buildDraftDetail(): BucketMigrationDetail {
  return {
    id: 11,
    source_context_id: "src-ctx",
    target_context_id: "tgt-ctx",
    mode: "one_shot",
    copy_bucket_settings: true,
    lock_target_writes: true,
    use_same_endpoint_copy: false,
    auto_grant_source_read_for_copy: false,
    status: "draft",
    configuration_revision: 1,
    preparation_status: "unverified",
    preparation_active_checks: false,
    preparation_completed_items: 0,
    maintenance_operation: null,
    maintenance_status: "idle",
    maintenance_error: null,
    available_actions: {
      edit: { enabled: true, reason: null },
      precheck: { enabled: true, reason: null },
    },
    precheck_report: null,
    precheck_checked_at: null,
    total_items: 1,
    completed_items: 0,
    failed_items: 0,
    canceled_items: 0,
    awaiting_items: 0,
    error_message: null,
    updated_at: "2026-03-05T10:00:05Z",
    items: [
      {
        id: 101,
        source_bucket: "bucket-a",
        target_bucket: "bucket-a-copy",
        status: "pending",
        step: "create_bucket",
        read_only_applied: false,
        target_lock_applied: false,
        target_created_by_migration: false,
        recovery_required: false,
        source_deleted: false,
        cleanup_error: null,
        objects_copied: 0,
        different_count: null,
        only_source_count: null,
        only_target_count: null,
        diff_sample: null,
        error_message: null,
      },
    ],
    recent_events: [],
  };
}

describe("Manager migration routing", () => {
  beforeEach(() => {
    const detail = buildDraftDetail();
    listExecutionContextsMock.mockResolvedValue([
      { id: "src-ctx", display_name: "Source", endpoint_id: 1, endpoint_url: "https://source.example.test" },
      { id: "tgt-ctx", display_name: "Target", endpoint_id: 2, endpoint_url: "https://target.example.test" },
    ]);
    listBucketsMock.mockResolvedValue([{ name: "bucket-a" }]);
    listManagerMigrationsMock.mockResolvedValue([detail]);
    getManagerMigrationMock.mockResolvedValue(detail);
    streamManagerMigrationMock.mockImplementation(async (_migrationId: number, options?: { onSnapshot?: (payload: unknown) => void }) => {
      options?.onSnapshot?.(detail);
      return detail;
    });
  });

  it("navigates list -> detail -> edit draft wizard", async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/manager/migrations"]}>
        <Routes>
          <Route path="/manager/migrations" element={<ManagerMigrationsListPage />} />
          <Route path="/manager/migrations/:migrationId" element={<ManagerMigrationDetailPage />} />
          <Route path="/manager/migrations/new" element={<ManagerMigrationWizardPage />} />
        </Routes>
      </MemoryRouter>
    );

    await screen.findByText("Migration #11");
    await user.click(screen.getByRole("button", { name: /Migration #11/i }));

    await user.click(await screen.findByRole("button", { name: "Migration actions" }));
    await user.click(await screen.findByRole("menuitem", { name: "Correct configuration" }));

    await waitFor(() => {
      expect(screen.getByText("Edit draft #11")).toBeInTheDocument();
    });
  });
});
