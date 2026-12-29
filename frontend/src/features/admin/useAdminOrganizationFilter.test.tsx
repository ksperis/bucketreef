/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import useAdminOrganizationFilter from "./useAdminOrganizationFilter";
import { LanguageProvider } from "../../components/language";

const listOrganizationsMock = vi.fn();
const generalSettingsState = { organizations_enabled: false };

vi.mock("../../api/organizations", () => ({
  listOrganizations: (...args: unknown[]) => listOrganizationsMock(...args),
}));

vi.mock("../../components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    generalSettings: generalSettingsState,
    loading: false,
    refresh: async () => {},
    setGeneralSettings: () => {},
  }),
}));

const resetPageMock = vi.fn();
let latest: ReturnType<typeof useAdminOrganizationFilter> | undefined;

function OrganizationFilterHarness() {
  latest = useAdminOrganizationFilter(resetPageMock);
  return <>{latest.listFilter?.control}</>;
}

function renderHarness(initialEntries: string[] = ["/admin/users"]) {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={initialEntries}>
        <OrganizationFilterHarness />
      </MemoryRouter>
    </LanguageProvider>,
  );
}

function organizationFixture(id: number, name: string) {
  return { id, name, description: null, is_active: true, allocation_count: 0 };
}

describe("useAdminOrganizationFilter", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    generalSettingsState.organizations_enabled = false;
    latest = undefined;
  });

  it("renders no control and skips the organization fetch when the feature is disabled", async () => {
    renderHarness();

    await act(async () => {});

    expect(listOrganizationsMock).not.toHaveBeenCalled();
    expect(latest?.organizationId).toBeUndefined();
    expect(latest?.listFilter).toBeUndefined();
    expect(screen.queryByLabelText("Organization")).not.toBeInTheDocument();
  });

  it("loads organizations and exposes the toolbar filter when the feature is enabled", async () => {
    generalSettingsState.organizations_enabled = true;
    listOrganizationsMock.mockResolvedValue([organizationFixture(7, "Acme"), organizationFixture(8, "Beta")]);

    renderHarness();

    await screen.findByLabelText("Organization");
    expect(screen.getByRole("option", { name: "All organizations" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Acme" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Beta" })).toBeInTheDocument();
    expect(latest?.listFilter?.active).toBe(false);
    expect(latest?.listFilter?.chipLabel).toBeUndefined();
  });

  it("reads the selected organization from the URL and resolves its name", async () => {
    listOrganizationsMock.mockResolvedValue([organizationFixture(7, "Acme")]);

    renderHarness(["/admin/users?organization_id=7"]);

    await screen.findByLabelText("Organization");
    expect(latest?.organizationId).toBe(7);
    expect(latest?.listFilter?.active).toBe(true);
    expect(latest?.listFilter?.chipLabel).toBe("Organization: Acme");
    expect((screen.getByLabelText("Organization") as HTMLSelectElement).value).toBe("7");
  });

  it("falls back to the organization id when the selected organization is unknown", async () => {
    listOrganizationsMock.mockResolvedValue([]);

    renderHarness(["/admin/users?organization_id=999"]);

    await screen.findByLabelText("Organization");
    expect(latest?.listFilter?.active).toBe(true);
    expect(latest?.listFilter?.chipLabel).toBe("Organization: #999");
    expect(screen.getByRole("option", { name: "#999" })).toBeInTheDocument();
  });

  it("surfaces a failed organization load while keeping the URL selection usable", async () => {
    listOrganizationsMock.mockRejectedValue(new Error("Service unavailable"));

    renderHarness(["/admin/users?organization_id=7"]);

    await screen.findByLabelText("Organization");
    expect(latest?.organizationId).toBe(7);
    expect(latest?.listFilter?.chipLabel).toBe("Organization: #7");
  });

  it("updates the URL selection and resets the page when the control changes", async () => {
    generalSettingsState.organizations_enabled = true;
    listOrganizationsMock.mockResolvedValue([organizationFixture(7, "Acme")]);

    renderHarness();

    fireEvent.change(await screen.findByLabelText("Organization"), { target: { value: "7" } });

    expect(resetPageMock).toHaveBeenCalled();
    expect(latest?.organizationId).toBe(7);
    expect(latest?.listFilter?.active).toBe(true);
    expect(latest?.listFilter?.chipLabel).toBe("Organization: Acme");

    fireEvent.change(screen.getByLabelText("Organization"), { target: { value: "" } });

    expect(latest?.organizationId).toBeUndefined();
    expect(latest?.listFilter?.active).toBe(false);
  });

  it("clears the URL selection through the list filter reset", async () => {
    listOrganizationsMock.mockResolvedValue([organizationFixture(7, "Acme")]);

    renderHarness(["/admin/users?organization_id=7"]);

    await screen.findByLabelText("Organization");
    act(() => {
      latest?.listFilter?.onClear();
    });

    expect(resetPageMock).toHaveBeenCalled();
    expect(latest?.organizationId).toBeUndefined();
    // The feature is disabled here: once the URL selection is removed, the control disappears.
    expect(latest?.listFilter).toBeUndefined();
  });

  it("ignores the list filter reset when no organization is selected", async () => {
    generalSettingsState.organizations_enabled = true;
    listOrganizationsMock.mockResolvedValue([organizationFixture(7, "Acme")]);

    renderHarness();

    await screen.findByLabelText("Organization");
    act(() => {
      latest?.listFilter?.onClear();
    });

    expect(resetPageMock).not.toHaveBeenCalled();
    expect(latest?.organizationId).toBeUndefined();
  });
});
