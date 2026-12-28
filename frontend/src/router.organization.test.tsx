import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";

import { ThemeProvider } from "./components/theme";
import { RequireOrganizationFeature } from "./routerGuards";

const mocks = vi.hoisted(() => ({ organizationsEnabled: true }));

vi.mock("./components/GeneralSettingsContext", () => ({
  useGeneralSettings: () => ({
    loading: false,
    generalSettings: { organizations_enabled: mocks.organizationsEnabled },
  }),
}));

function renderOrganizationGuard() {
  return render(
    <ThemeProvider>
      <MemoryRouter initialEntries={["/organization/1"]}>
        <Routes>
          <Route element={<RequireOrganizationFeature />}>
            <Route path="/organization/:organizationId" element={<h1>Organization workspace</h1>} />
          </Route>
        </Routes>
      </MemoryRouter>
    </ThemeProvider>,
  );
}

describe("RequireOrganizationFeature", () => {
  it("renders the delegated workspace when organizations are enabled", () => {
    mocks.organizationsEnabled = true;
    renderOrganizationGuard();
    expect(screen.getByRole("heading", { name: "Organization workspace" })).toBeInTheDocument();
  });

  it("renders the feature-disabled page when organizations are disabled", () => {
    mocks.organizationsEnabled = false;
    renderOrganizationGuard();
    expect(screen.getByRole("heading", { name: "This passage is closed for now." })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Organization workspace" })).toBeNull();
  });
});