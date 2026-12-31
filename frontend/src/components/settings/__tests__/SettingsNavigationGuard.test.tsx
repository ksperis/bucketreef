/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { act, fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import SettingsNavigationGuard from "../SettingsNavigationGuard";
import {
  clearShellViewDiscardConfirmation,
  markShellViewDiscardConfirmed,
} from "../../unsavedViewRegistry";
import { setSessionUserCache } from "../../../utils/workspaces";

function LocationProbe() {
  const location = useLocation();
  return <span data-testid="location-probe">{`${location.pathname}${location.search}`}</span>;
}

function NavigateButton() {
  const navigate = useNavigate();
  return (
    <button type="button" onClick={() => navigate("/elsewhere")}>
      Go elsewhere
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
            <SettingsNavigationGuard dirty />
            <LocationProbe />
            <NavigateButton />
          </>
        ),
      },
      { path: "/elsewhere", element: <div>Elsewhere content</div> },
    ],
    { initialEntries: ["/"] },
  );
  render(<RouterProvider router={router} />);
  return router;
}

describe("SettingsNavigationGuard", () => {
  beforeEach(() => {
    setSessionUserCache({ role: "ui_user", authType: "password" });
  });

  afterEach(() => {
    clearShellViewDiscardConfirmation();
    setSessionUserCache(null);
  });

  it("asks before leaving a dirty settings view", () => {
    renderGuardedWorkspace();

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));

    expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeInTheDocument();
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/");
  });

  it("leaves the view when the route guard discard is confirmed", () => {
    renderGuardedWorkspace();

    fireEvent.click(screen.getByRole("button", { name: "Go elsewhere" }));
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));

    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.getByText("Elsewhere content")).toBeInTheDocument();
    expect(screen.queryByTestId("location-probe")).not.toBeInTheDocument();
  });

  it("does not ask again for a navigation the shell already confirmed", () => {
    const router = renderGuardedWorkspace();

    act(() => {
      // Same window as the shell reset: marked for the duration of the
      // navigation attempt, then cleared.
      markShellViewDiscardConfirmed();
      try {
        router.navigate("/elsewhere", { replace: true });
      } finally {
        clearShellViewDiscardConfirmation();
      }
    });

    expect(screen.queryByRole("dialog", { name: "Discard changes?" })).not.toBeInTheDocument();
    expect(screen.getByText("Elsewhere content")).toBeInTheDocument();
  });
});