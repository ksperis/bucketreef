/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { fireEvent, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { acceptUserInvitation } from "../../api/auth";
import { ApiError } from "../../api/client";
import AcceptInvitationPage from "./AcceptInvitationPage";

vi.mock("../../api/auth", () => ({ acceptUserInvitation: vi.fn() }));
const accept = vi.mocked(acceptUserInvitation);
const password = "An invitation test password";

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState({}, "", "/accept-invitation#token=test-only-token");
  window.localStorage.clear();
  window.sessionStorage.clear();
});

function renderInvitation() {
  render(<StrictMode><MemoryRouter><AcceptInvitationPage /></MemoryRouter></StrictMode>);
}

it("removes the fragment and only sends matching passwords on explicit submission", async () => {
  accept.mockResolvedValue(undefined);
  renderInvitation();
  expect(window.location.hash).toBe("");
  expect(accept).not.toHaveBeenCalled();
  expect(window.localStorage.length).toBe(0);
  expect(window.sessionStorage.length).toBe(0);
  fireEvent.change(screen.getByLabelText("Password", { exact: true }), { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: `${password} mismatch` } });
  const activation = screen.getByRole("button", { name: "Activate account" });
  fireEvent.click(activation);
  expect(screen.getByRole("alert")).toHaveTextContent("Passwords do not match.");
  expect(accept).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: password } });
  fireEvent.click(activation);

  expect(await screen.findByText("Your account is active. Sign in with your new password.")).toBeVisible();
  expect(accept).toHaveBeenCalledTimes(1);
  expect(accept).toHaveBeenCalledWith("test-only-token", password);
  expect(screen.getByRole("link", { name: "Return to sign in" })).toHaveAttribute("href", "/login");
});

it("keeps a failed acceptance form available without showing the API payload", async () => {
  accept.mockRejectedValue(new ApiError("Rejected", { response: { status: 429, data: {}, headers: {} } }));
  renderInvitation();
  const passwordInput = screen.getByLabelText("Password", { exact: true });
  fireEvent.change(passwordInput, { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Activate account" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Too many invitation attempts.");
  expect(passwordInput).toHaveValue(password);
  expect(screen.getByRole("button", { name: "Activate account" })).toBeEnabled();
});
