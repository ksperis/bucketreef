/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DelegatedOrganization } from "../../api/organizations";
import { LanguageProvider } from "../../components/language";
import OrganizationActivityPage from "./OrganizationActivityPage";
import { OrganizationWorkspaceProvider } from "./OrganizationContext";

const mocks = vi.hoisted(() => ({
  organizations: [] as DelegatedOrganization[],
  listDelegatedOrganizations: vi.fn(),
  getDelegatedOrganization: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
  getDelegatedOrganization: mocks.getDelegatedOrganization,
  organizationPath: (id: number) => `/organizations/${id}`,
  getOrganizationReport: vi.fn(),
  downloadOrganizationReport: vi.fn(),
  listOrganizationAudit: vi.fn(),
}));

vi.mock("../../auth/useRecentWebAuthnStepUp", () => ({
  useRecentWebAuthnStepUp: () => ({
    runWithStepUp: (mutation: () => Promise<unknown>) => mutation(),
    verificationDialog: null,
  }),
  isRecentWebAuthnVerificationCancelled: () => false,
}));

vi.mock("./OrganizationReporting", () => ({
  default: ({ organization }: { organization: DelegatedOrganization }) => (
    <div data-testid="audit-trail">{`${organization.name}:${organization.allocations.length}`}</div>
  ),
  useOrganizationReport: () => ({ report: null, error: null }),
}));

function organization(id: number, name: string, allocations: number): DelegatedOrganization {
  return {
    id, name, description: null, is_active: true,
    allocations: Array.from({ length: allocations }, (_, index) => ({
      id: index + 1, storage_endpoint_id: index + 1, storage_endpoint_name: `Endpoint ${index + 1}`,
      capacity_bytes: "0", scope_kind: "zone" as const, scope_key: `zone-${index + 1}`,
      assigned_bytes: "0", reserved_bytes: "0", available_bytes: "0",
      reconciliation_required: false, resources: [],
    })),
    user_count: 0, active_user_count: 0, group_count: 0, membership_count: 0,
    can_provision_accounts: true, can_provision_s3_users: true,
  };
}

function renderActivityPage(path: string) {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/organization/:organizationId/activity" element={(
            <OrganizationWorkspaceProvider>
              <OrganizationActivityPage />
            </OrganizationWorkspaceProvider>
          )} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("OrganizationActivityPage", () => {
  beforeEach(() => {
    mocks.organizations = [organization(1, "Research", 1), organization(2, "Beta", 2)];
    mocks.listDelegatedOrganizations.mockImplementation(() => Promise.resolve(
      mocks.organizations.map(({ id, name, is_active }) => ({ id, name, description: null, is_active })),
    ));
    mocks.getDelegatedOrganization.mockImplementation((id: number) => Promise.resolve(
      mocks.organizations.find((row) => row.id === id)!,
    ));
  });

  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("renders the activity page with the delegated audit trail", async () => {
    renderActivityPage("/organization/1/activity");

    expect(await screen.findByRole("heading", { name: "Activity" })).toBeVisible();
    expect(await screen.findByTestId("audit-trail")).toHaveTextContent("Research:1");
  });

  it("binds the audit trail to the organization selected in the route", async () => {
    renderActivityPage("/organization/2/activity");

    expect(await screen.findByTestId("audit-trail")).toHaveTextContent("Beta:2");
  });
});