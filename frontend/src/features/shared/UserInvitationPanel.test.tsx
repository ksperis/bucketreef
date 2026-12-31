/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { UserInvitation } from "../../api/userInvitations";
import UserInvitationPanel from "./UserInvitationPanel";

const localInvitation: UserInvitation = {
  identity_source: "local",
  state: "pending",
  delivery: "sent",
  issued_at: "2026-12-31T10:00:00Z",
  expires_at: "2026-12-31T10:48:00Z",
  accepted_at: null,
  revoked_at: null,
  can_resend: true,
  can_revoke: true,
};

describe("UserInvitationPanel", () => {
  it("labels the local activation link with its security expiry", () => {
    render(<UserInvitationPanel invitation={localInvitation} busy={false} onChange={vi.fn()} />);

    expect(screen.getByRole("heading", { name: "Email invitation" })).toBeInTheDocument();
    expect(screen.getByText("Invitation pending")).toBeInTheDocument();
    expect(screen.getByText(/Link expiry:/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resend invitation" })).toBeEnabled();
    expect(screen.getByRole("button", { name: "Revoke invitation" })).toBeInTheDocument();
  });

  it("labels a federated welcome row without any expiry", () => {
    render(
      <UserInvitationPanel
        invitation={{ ...localInvitation, identity_source: "oidc" }}
        busy={false}
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByRole("heading", { name: "Welcome email" })).toBeInTheDocument();
    expect(screen.getByText("Welcome email pending")).toBeInTheDocument();
    expect(screen.queryByText(/Link expiry:/)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Resend welcome email" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Revoke welcome email" })).toBeInTheDocument();
  });

  it("shows the welcome delivery outcome for a row that needs a send", () => {
    render(
      <UserInvitationPanel
        invitation={{ ...localInvitation, identity_source: "ldap", state: "needs_resend", delivery: "failed" }}
        busy={false}
        onChange={vi.fn()}
      />,
    );

    expect(screen.getByText("Welcome email needs to be sent")).toBeInTheDocument();
    expect(screen.getByText("The welcome email could not be sent.")).toBeInTheDocument();
  });
});