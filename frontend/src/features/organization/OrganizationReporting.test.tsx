/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  DelegatedOrganization, OrganizationAuditEvent, StorageAllocation,
} from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import { formatBytes } from "../../utils/format";
import OrganizationAudit from "./OrganizationReporting";

const mocks = vi.hoisted(() => ({
  listOrganizationAudit: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listOrganizationAudit: mocks.listOrganizationAudit,
  getOrganizationReport: vi.fn(),
  downloadOrganizationReport: vi.fn(),
}));

const GIB = 1024 * 1024 * 1024;

const allocation: StorageAllocation = {
  id: 5, storage_endpoint_id: 3, storage_endpoint_name: "Ceph canonical",
  capacity_bytes: String(4 * GIB), scope_kind: "zone", scope_key: "zone-5",
  assigned_bytes: String(GIB), reserved_bytes: "0",
  available_bytes: String(3 * GIB), reconciliation_required: false, resources: [],
};

const organization: DelegatedOrganization = {
  id: 1, name: "Research", description: null, is_active: true,
  allocations: [allocation],
  user_count: 0, active_user_count: 0, group_count: 0, membership_count: 0,
  can_provision_accounts: true, can_provision_s3_users: false,
};

function event(overrides: Partial<OrganizationAuditEvent> = {}): OrganizationAuditEvent {
  return {
    id: 11, created_at: "2026-12-28T10:00:00.000Z", action: "organization_group_create",
    actor_id: 7, actor_kind: "delegate", status: "success",
    allocation_id: 5, principal_id: 3, principal_kind: "user",
    resource_id: null, resource_kind: null, operation_id: null,
    previous_bytes: null, target_bytes: null, previous_state: null, outcome: null,
    ...overrides,
  };
}

function renderAudit() {
  return render(
    <LanguageProvider>
      <OrganizationAudit organization={organization} revision={0} />
    </LanguageProvider>,
  );
}

/** One journal row holds the raw action, the actor and the ledger references. */
function row(action: string): HTMLElement {
  const cell = screen.getByText(action, { exact: true }).closest("tr");
  expect(cell).not.toBeNull();
  return cell!;
}

describe("OrganizationAudit", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("lists delegated audit events with raw action identifiers and ledger references", async () => {
    mocks.listOrganizationAudit.mockResolvedValue([event({
      previous_state: "confirmed", outcome: "applied",
      previous_bytes: String(GIB), target_bytes: String(2 * GIB),
    })]);
    renderAudit();

    expect(await screen.findByText("organization_group_create")).toBeVisible();
    const journal = row("organization_group_create");
    expect(journal.textContent).toContain("delegate #7");
    expect(journal.textContent).toContain("Allocation #5 · UI User #3");
    expect(journal.textContent).toContain(`${formatBytes(GIB)} → ${formatBytes(2 * GIB)}`);
    expect(journal.textContent).toContain("applied");
    expect(journal.textContent).toContain("confirmed →");
  });

  it("badges a failed event and keeps the ledger references", async () => {
    mocks.listOrganizationAudit.mockResolvedValue([event({
      status: "failure", outcome: null, previous_state: null, resource_id: 3, resource_kind: "account",
    })]);
    renderAudit();

    expect(await screen.findByText("organization_group_create")).toBeVisible();
    const journal = row("organization_group_create");
    expect(journal.textContent).toContain("failure");
    expect(journal.textContent).toContain("RGW Account #3");
  });

  it("filters events by allocation and shows the empty state", async () => {
    mocks.listOrganizationAudit.mockImplementation(
      (_organizationId: number, params: { allocation_id?: number }) => Promise.resolve(
        params.allocation_id ? [] : [event()],
      ),
    );
    const user = userEvent.setup();
    renderAudit();

    expect(await screen.findByText("organization_group_create")).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Allocation"), "5");

    expect(await screen.findByText("No audit events")).toBeVisible();
    await waitFor(() => {
      expect(mocks.listOrganizationAudit).toHaveBeenCalledWith(
        1, { allocation_id: 5, outcome: undefined, cursor: undefined }, expect.anything(),
      );
    });
  });

  it("narrows the journal with the search box", async () => {
    mocks.listOrganizationAudit.mockResolvedValue([
      event(),
      event({ id: 12, action: "organization_member_create", actor_kind: "provider", actor_id: null }),
    ]);
    const user = userEvent.setup();
    renderAudit();

    await screen.findByText("organization_group_create");
    await user.type(screen.getByPlaceholderText("Search audit events"), "member_create");
    expect(screen.getByText("organization_member_create")).toBeVisible();
    expect(screen.queryByText("organization_group_create")).toBeNull();
    expect(screen.getByText("1 entry")).toBeVisible();

    await user.clear(screen.getByPlaceholderText("Search audit events"));
    await user.type(screen.getByPlaceholderText("Search audit events"), "zzz");
    expect(screen.getByText("No matches")).toBeVisible();
  });

  it("surfaces a failed load with a retry", async () => {
    let failLoad = true;
    mocks.listOrganizationAudit.mockImplementation(() => (
      failLoad ? Promise.reject(new Error("offline")) : Promise.resolve([event()])
    ));
    const user = userEvent.setup();
    renderAudit();

    expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
    failLoad = false;
    await user.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("organization_group_create")).toBeVisible();
  });

  it("clears a stale load error when a later revision refetches", async () => {
    let failLoad = true;
    mocks.listOrganizationAudit.mockImplementation(() => (
      failLoad ? Promise.reject(new Error("offline")) : Promise.resolve([event()])
    ));
    const { rerender } = render(
      <LanguageProvider>
        <OrganizationAudit organization={organization} revision={0} />
      </LanguageProvider>,
    );

    expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
    failLoad = false;
    rerender(
      <LanguageProvider>
        <OrganizationAudit organization={organization} revision={1} />
      </LanguageProvider>,
    );

    expect(await screen.findByText("organization_group_create")).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    });
  });

  it("drops stale rows when a revision-triggered refetch fails", async () => {
    let failLoad = false;
    mocks.listOrganizationAudit.mockImplementation(() => (
      failLoad ? Promise.reject(new Error("offline")) : Promise.resolve([event()])
    ));
    const { rerender } = render(
      <LanguageProvider>
        <OrganizationAudit organization={organization} revision={0} />
      </LanguageProvider>,
    );

    expect(await screen.findByText("organization_group_create")).toBeVisible();
    failLoad = true;
    rerender(
      <LanguageProvider>
        <OrganizationAudit organization={organization} revision={1} />
      </LanguageProvider>,
    );

    expect(await screen.findByRole("button", { name: "Retry" })).toBeVisible();
    await waitFor(() => {
      expect(screen.queryByText("organization_group_create")).toBeNull();
    });
  });

  it("follows the ledger cursor to older events and back", async () => {
    const page = Array.from({ length: 25 }, (_, index) => event({ id: 100 - index }));
    mocks.listOrganizationAudit.mockResolvedValue(page);
    const user = userEvent.setup();
    renderAudit();

    expect((await screen.findAllByText("organization_group_create")).length).toBe(25);
    await user.click(screen.getByRole("button", { name: "Older events" }));

    await waitFor(() => {
      expect(mocks.listOrganizationAudit).toHaveBeenLastCalledWith(
        1, { allocation_id: undefined, outcome: undefined, cursor: 76 }, expect.anything(),
      );
    });
    await user.click(await screen.findByRole("button", { name: "Latest" }));

    await waitFor(() => {
      expect(mocks.listOrganizationAudit).toHaveBeenLastCalledWith(
        1, { allocation_id: undefined, outcome: undefined, cursor: undefined }, expect.anything(),
      );
    });
  });
});