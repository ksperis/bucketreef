import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  BucketMigrationListItem,
  BucketMigrationStatus,
} from "../../../api/managerMigrations";
import ManagerMigrationsListPage from "./ManagerMigrationsListPage";

const mockUseManagerContexts = vi.fn();
const mockUseManagerMigrationsList = vi.fn();

vi.mock("./hooks", () => ({
  useManagerMigrationsList: (sourceContextId: string) => mockUseManagerMigrationsList(sourceContextId),
}));

vi.mock("../useManagerContexts", () => ({
  useManagerContexts: () => mockUseManagerContexts(),
}));

vi.mock("../ExecutionContextProvider", () => ({
  useExecutionContext: () => ({
    selectedContextId: "src-ctx",
    requiresContextSelection: true,
  }),
}));

function buildMigration(id: number, status: BucketMigrationStatus): BucketMigrationListItem {
  return {
    id,
    source_context_id: "src-ctx",
    target_context_id: "tgt-ctx",
    status,
    precheck_checked_at: null,
    preparation_status: status === "draft" ? "ready" : "unverified",
    preparation_completed_items: 2,
    maintenance_status: "idle",
    total_items: 2,
    completed_items: 1,
    failed_items: 0,
    canceled_items: 0,
    awaiting_items: 0,
    updated_at: "2026-03-05T10:00:01",
  };
}

describe("ManagerMigrationsListPage", () => {
  beforeEach(() => {
    mockUseManagerContexts.mockReturnValue({
      contextLabelById: new Map([
        ["src-ctx", "Source"],
        ["tgt-ctx", "Target"],
      ]),
      contextsLoading: false,
      contextsError: null,
    });
    mockUseManagerMigrationsList.mockReturnValue({
      migrations: [buildMigration(11, "cancel_requested"), buildMigration(12, "completed")],
      migrationsLoading: false,
      migrationsError: null,
      refresh: vi.fn(),
    });
  });

  it("renders the inventory table without a summary filter header", () => {
    render(
      <MemoryRouter>
        <ManagerMigrationsListPage />
      </MemoryRouter>
    );

    expect(screen.queryByText("Total")).not.toBeInTheDocument();
    expect(screen.queryByText("Active")).not.toBeInTheDocument();
    expect(screen.queryByText("Needs attention")).not.toBeInTheDocument();
    const updatedLabel = new Date("2026-03-05T10:00:01Z").toLocaleString();
    expect(screen.getAllByText(updatedLabel)).toHaveLength(2);
    expect(screen.getByText("2 results loaded")).toBeInTheDocument();
  });

  it("prioritizes cancel_requested over draft and opens a run from each row", () => {
    mockUseManagerMigrationsList.mockReturnValue({
      migrations: [buildMigration(30, "draft"), buildMigration(31, "cancel_requested"), buildMigration(32, "completed")],
      migrationsLoading: false,
      migrationsError: null,
      refresh: vi.fn(),
    });

    render(
      <MemoryRouter>
        <ManagerMigrationsListPage />
      </MemoryRouter>
    );

    const ids = screen.getAllByText(/^#\d+$/).map((node) => node.textContent);
    expect(ids[0]).toBe("#31");
    expect(screen.getByText("#30")).toBeInTheDocument();
    expect(screen.getByText("#32")).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Open" })).toHaveLength(3);
  });

  it("shows a single loading state before the first results arrive", () => {
    mockUseManagerMigrationsList.mockReturnValue({
      migrations: [],
      migrationsLoading: true,
      migrationsError: null,
      refresh: vi.fn(),
    });

    render(
      <MemoryRouter>
        <ManagerMigrationsListPage />
      </MemoryRouter>
    );

    expect(screen.getByText("Loading migrations...")).toBeInTheDocument();
    expect(screen.queryByText("No migrations yet.")).not.toBeInTheDocument();
  });

  it("shows one confirmed failure with a retry action when the initial load fails", () => {
    const refresh = vi.fn();
    mockUseManagerMigrationsList.mockReturnValue({
      migrations: [],
      migrationsLoading: false,
      migrationsError: "Service unavailable",
      refresh,
    });

    render(
      <MemoryRouter>
        <ManagerMigrationsListPage />
      </MemoryRouter>
    );

    // The failure replaces the list instead of piling an error banner, a
    // zero count and an empty state on top of each other.
    expect(screen.getByText("Service unavailable")).toBeInTheDocument();
    expect(screen.queryByText("No migrations yet.")).not.toBeInTheDocument();
    const refreshButton = screen.getByRole("button", { name: "Refresh" });
    expect(refreshButton).toBeEnabled();
    fireEvent.click(refreshButton);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("keeps the loaded list qualified when a refresh fails", () => {
    mockUseManagerMigrationsList.mockReturnValue({
      migrations: [buildMigration(11, "cancel_requested"), buildMigration(12, "completed")],
      migrationsLoading: false,
      migrationsError: "Service unavailable",
      refresh: vi.fn(),
    });

    render(
      <MemoryRouter>
        <ManagerMigrationsListPage />
      </MemoryRouter>
    );

    expect(screen.getByText("#11")).toBeInTheDocument();
    expect(screen.getByText("#12")).toBeInTheDocument();
    expect(screen.getByText("The migration list could not be refreshed; showing the last loaded results.")).toBeInTheDocument();
    expect(screen.queryByText("No migrations yet.")).not.toBeInTheDocument();
  });

  it("confirms an empty result separately from a failure", () => {
    mockUseManagerMigrationsList.mockReturnValue({
      migrations: [],
      migrationsLoading: false,
      migrationsError: null,
      refresh: vi.fn(),
    });

    render(
      <MemoryRouter>
        <ManagerMigrationsListPage />
      </MemoryRouter>
    );

    expect(screen.getByText("No migrations yet.")).toBeInTheDocument();
    expect(screen.queryByText("The migration list could not be refreshed; showing the last loaded results.")).not.toBeInTheDocument();
  });
});
