/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { fireEvent, render, screen } from "@testing-library/react";
import { StrictMode } from "react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { acceptPasswordReset } from "../../api/userPasswordResets";
import { ApiError } from "../../api/client";
import ResetPasswordPage from "./ResetPasswordPage";

vi.mock("../../api/userPasswordResets", () => ({ acceptPasswordReset: vi.fn() }));
const accept = vi.mocked(acceptPasswordReset);
const password = "A reset test password";

function apiError(status: number) {
  return new ApiError("Rejected", { response: { status, data: {}, headers: {} } });
}

beforeEach(() => {
  vi.resetAllMocks();
  window.history.replaceState({}, "", "/reset-password#token=test-only-token");
  window.localStorage.clear();
  window.sessionStorage.clear();
});

function renderReset() {
  render(<StrictMode><MemoryRouter><ResetPasswordPage /></MemoryRouter></StrictMode>);
}

it("removes the fragment and only sends matching passwords on explicit submission", async () => {
  accept.mockResolvedValue(undefined);
  renderReset();
  expect(window.location.hash).toBe("");
  expect(accept).not.toHaveBeenCalled();
  expect(window.localStorage.length).toBe(0);
  expect(window.sessionStorage.length).toBe(0);
  fireEvent.change(screen.getByLabelText("Password", { exact: true }), { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: `${password} mismatch` } });
  const submit = screen.getByRole("button", { name: "Reset password" });
  fireEvent.click(submit);
  expect(screen.getByRole("alert")).toHaveTextContent("Passwords do not match.");
  expect(accept).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: password } });
  fireEvent.click(submit);

  expect(await screen.findByText("Your password has been reset. Sign in with your new password.")).toBeVisible();
  expect(accept).toHaveBeenCalledTimes(1);
  expect(accept).toHaveBeenCalledWith("test-only-token", password);
  expect(screen.getByRole("link", { name: "Return to sign in" })).toHaveAttribute("href", "/login");
});

it("keeps a rate-limited form available without showing the API payload", async () => {
  accept.mockRejectedValue(apiError(429));
  renderReset();
  const passwordInput = screen.getByLabelText("Password", { exact: true });
  fireEvent.change(passwordInput, { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

  expect(await screen.findByRole("alert")).toHaveTextContent("Too many password reset attempts. Please try again later.");
  expect(passwordInput).toHaveValue(password);
  expect(screen.getByRole("button", { name: "Reset password" })).toBeEnabled();
});

it("falls back to the generic unavailable state for an unusable link", async () => {
  accept.mockRejectedValue(apiError(404));
  renderReset();
  const passwordInput = screen.getByLabelText("Password", { exact: true });
  fireEvent.change(passwordInput, { target: { value: password } });
  fireEvent.change(screen.getByLabelText("Confirm password"), { target: { value: password } });
  fireEvent.click(screen.getByRole("button", { name: "Reset password" }));

  expect(await screen.findByRole("alert")).toHaveTextContent(
    "This password reset link is unavailable. Request a new one from the sign-in page.",
  );
  expect(screen.queryByLabelText("Confirm password")).not.toBeInTheDocument();
});

it("shows the unavailable state when the link carries no token", () => {
  window.history.replaceState({}, "", "/reset-password");
  renderReset();

  expect(screen.getByRole("alert")).toHaveTextContent(
    "This password reset link is unavailable. Request a new one from the sign-in page.",
  );
  expect(accept).not.toHaveBeenCalled();
});