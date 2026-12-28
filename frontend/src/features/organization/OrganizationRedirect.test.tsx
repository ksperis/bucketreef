/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { LanguageProvider } from "../../components/language";
import OrganizationRedirect from "./OrganizationRedirect";

const mocks = vi.hoisted(() => ({
  listDelegatedOrganizations: vi.fn(),
}));

vi.mock("../../api/organizations", () => ({
  listDelegatedOrganizations: mocks.listDelegatedOrganizations,
}));

function delegated(id: number, name: string) {
  return { id, name, description: null, is_active: true };
}

function LocationProbe() {
  const { pathname } = useLocation();
  return <div data-testid="target">{pathname}</div>;
}

function renderRedirect(initialEntry = "/organization") {
  return render(
    <LanguageProvider>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/organization" element={<OrganizationRedirect />} />
          <Route path="/organization/:organizationId" element={<LocationProbe />} />
        </Routes>
      </MemoryRouter>
    </LanguageProvider>,
  );
}

describe("OrganizationRedirect", () => {
  afterEach(() => {
    window.localStorage.clear();
    vi.clearAllMocks();
  });

  it("deep-links to the last organization selected in this browser", async () => {
    window.localStorage.setItem("selectedOrganizationId", "2");
    mocks.listDelegatedOrganizations.mockResolvedValue([delegated(1, "Research"), delegated(2, "Beta")]);
    renderRedirect();

    expect(await screen.findByTestId("target")).toHaveTextContent("/organization/2");
  });

  it("falls back to the first delegated organization without a selection", async () => {
    mocks.listDelegatedOrganizations.mockResolvedValue([delegated(1, "Research"), delegated(2, "Beta")]);
    renderRedirect();

    expect(await screen.findByTestId("target")).toHaveTextContent("/organization/1");
  });

  it("ignores a stored selection that is no longer delegated", async () => {
    window.localStorage.setItem("selectedOrganizationId", "9");
    mocks.listDelegatedOrganizations.mockResolvedValue([delegated(1, "Research")]);
    renderRedirect();

    expect(await screen.findByTestId("target")).toHaveTextContent("/organization/1");
  });

  it("explains when no organization is delegated", async () => {
    mocks.listDelegatedOrganizations.mockResolvedValue([]);
    renderRedirect();

    expect(await screen.findByText("No organization administration access")).toBeVisible();
    expect(screen.queryByTestId("target")).toBeNull();
  });

  it("retries after a failed organization list load", async () => {
    let failLoad = true;
    mocks.listDelegatedOrganizations.mockImplementation(() => (
      failLoad ? Promise.reject(new Error("Network Error")) : Promise.resolve([delegated(1, "Research")])
    ));
    renderRedirect();

    expect(await screen.findByText("Could not load organizations")).toBeVisible();
    failLoad = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Retry" }));

    expect(await screen.findByTestId("target")).toHaveTextContent("/organization/1");
  });
});