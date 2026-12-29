/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type {
  DelegatedOrganization, OrganizationAuditEvent, StorageAllocation,
} from "../../api/organizations";
import type { AccessAuditRow } from "../../api/accessAudit";
import { LanguageProvider } from "../../components/language";
import { formatBytes } from "../../utils/format";
import OrganizationAudit from "./OrganizationReporting";

const mocks = vi.hoisted(() => ({
  listOrganizationAudit: vi.fn(),
  listOrganizationEffectiveAccess: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listOrganizationAudit: mocks.listOrganizationAudit,
  listOrganizationEffectiveAccess: mocks.listOrganizationEffectiveAccess,
  getOrganizationReport: vi.fn(),
  downloadOrganizationReport: vi.fn(),
}));

const GIB = 1024 * 1024 * 1024;

const allocation: StorageAllocation = {
  id: 5, storage_endpoint_id: 3, storage_endpoint_name: "Ceph canonical",
  capacity_bytes: 4 * GIB, scope_kind: "zone", scope_key: "zone-5",
  assigned_bytes: GIB, reserved_bytes: 0,
  available_bytes: 3 * GIB, reconciliation_required: false, resources: [],
};

const organization: DelegatedOrganization = {
  id: 1, name: "Research", description: null, is_active: true,
  allocations: [allocation], users: [], groups: [],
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

function accessRow(overrides: Partial<AccessAuditRow> = {}): AccessAuditRow {
  return {
    key: "user-9",
    principal: { id: 9, email: "lab@example.com", full_name: "Lab user", role: "ui_user", is_active: true },
    scope: "rgw_account",
    target: { id: 3, name: "Lab account", identifier: null },
    rights: [{
      code: "account_administrator",
      sources: [
        { kind: "group", group_id: 4, group_name: "Lab group" },
        { kind: "direct", group_id: null, group_name: null },
      ],
      blocked_reason: null,
    }],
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

describe("OrganizationAudit", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("lists delegated audit events with raw action identifiers", async () => {
    mocks.listOrganizationAudit.mockResolvedValue([event({
      previous_state: "confirmed", outcome: "applied",
      previous_bytes: GIB, target_bytes: 2 * GIB,
    })]);
    renderAudit();

    expect(await screen.findByText("organization_group_create · confirmed → applied")).toBeVisible();
    expect(screen.getByText(/delegate #7/)).toBeVisible();
    expect(screen.getByText("Allocation #5 · UI User #3")).toBeVisible();
    expect(screen.getByText(`${formatBytes(GIB)} → ${formatBytes(2 * GIB)}`)).toBeVisible();
  });

  it("filters events by allocation and shows the empty state", async () => {
    mocks.listOrganizationAudit.mockImplementation(
      (_organizationId: number, params: { allocation_id?: number }) => Promise.resolve(
        params.allocation_id ? [] : [event()],
      ),
    );
    const user = userEvent.setup();
    renderAudit();

    expect(await screen.findByText("organization_group_create · success")).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Allocation"), "5");

    expect(await screen.findByText("No audit events")).toBeVisible();
    await waitFor(() => {
      expect(mocks.listOrganizationAudit).toHaveBeenCalledWith(
        1, { allocation_id: 5, outcome: undefined, cursor: undefined }, expect.anything(),
      );
    });
  });

  it("shows effective access rights with their grant sources", async () => {
    mocks.listOrganizationEffectiveAccess.mockResolvedValue({
      items: [
        accessRow(),
        accessRow({
          key: "user-10",
          principal: { id: 10, email: "op@example.com", full_name: null, role: "ui_user", is_active: true },
          target: { id: 4, name: "Ops account", identifier: null },
          rights: [{
            code: "account_administrator",
            sources: [{ kind: "direct", group_id: null, group_name: null }],
            blocked_reason: "Identities disabled",
          }],
        }),
      ],
      total: 2, page: 1, page_size: 25,
    });
    const user = userEvent.setup();
    renderAudit();

    await user.click(screen.getByRole("button", { name: "Effective access audit" }));

    expect(await screen.findByText("Lab user · Lab account")).toBeVisible();
    expect(screen.getByText("Account administrator · Lab group, Direct")).toBeVisible();
    expect(screen.getByText("op@example.com · Ops account")).toBeVisible();
    expect(screen.getByText("Account administrator · Direct · Unavailable")).toBeVisible();
  });
});