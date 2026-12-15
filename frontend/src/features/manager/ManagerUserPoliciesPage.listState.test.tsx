import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import ManagerUserPoliciesPage from "./ManagerUserPoliciesPage";

const listIamPoliciesPageMock = vi.fn();
const listUserPoliciesMock = vi.fn();
const detachUserPolicyMock = vi.fn();

vi.mock("./ExecutionContextProvider", () => ({
  useExecutionContext: () => ({
    selectedContextKind: "account",
    contextIdForApi: "acc-1",
    requiresContextSelection: false,
    accessMode: "regular",
    contexts: [],
  }),
}));

vi.mock("../../api/managerIamPolicies", () => ({
  listIamPoliciesPage: (...args: unknown[]) => listIamPoliciesPageMock(...args),
}));

vi.mock("../../api/managerIamUsers", () => ({
  getIamUser: vi.fn(async () => ({ name: "alice", is_bucketreef_managed: false })),
  attachUserPolicy: vi.fn(),
  deleteUserInlinePolicy: vi.fn(),
  detachUserPolicy: (...args: unknown[]) => detachUserPolicyMock(...args),
  listUserInlinePolicies: vi.fn(async () => []),
  listUserPolicies: (contextId: unknown, userName: string) => listUserPoliciesMock(contextId, userName),
  putUserInlinePolicy: vi.fn(),
}));

vi.mock("./InlinePolicyEditor", () => ({
  default: () => <div data-testid="inline-policy-editor" />,
}));

function renderPage() {
  return render(
    <MemoryRouter initialEntries={["/manager/users/alice/policies"]}>
      <Routes>
        <Route path="/manager/users/:userName/policies" element={<ManagerUserPoliciesPage />} />
      </Routes>
    </MemoryRouter>
  );
}

describe("ManagerUserPoliciesPage list states", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    detachUserPolicyMock.mockResolvedValue(undefined);
  });

  it("keeps policies rows visible when refresh fails after a successful load", async () => {
    listUserPoliciesMock
      .mockResolvedValueOnce([
        {
          name: "ReadOnlyPolicy",
          arn: "arn:aws:iam::123:policy/ReadOnlyPolicy",
          default_version_id: "v1",
        },
      ])
      .mockRejectedValueOnce(new Error("Refresh policies failed"));
    listIamPoliciesPageMock.mockResolvedValue({
      items: [{
        name: "ReadOnlyPolicy",
        arn: "arn:aws:iam::123:policy/ReadOnlyPolicy",
        default_version_id: "v1",
      }],
      next_marker: null,
    });

    renderPage();

    expect(await screen.findByText("ReadOnlyPolicy", { selector: "td" })).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveClass("responsive-data-table");
    expect(screen.getByText("ReadOnlyPolicy", { selector: "td" }).closest("td")).toHaveAttribute(
      "data-mobile-primary",
      "true"
    );
    expect(screen.getByText("arn:aws:iam::123:policy/ReadOnlyPolicy", { selector: "td" }).closest("td")).toHaveAttribute(
      "data-label",
      "ARN"
    );
    expect(screen.getByRole("button", { name: "Detach" }).closest("td")).toHaveAttribute(
      "data-mobile-actions",
      "true"
    );

    fireEvent.click(screen.getByRole("button", { name: "Detach" }));
    expect(screen.getByRole("heading", { name: "Detach managed policy?" })).toBeInTheDocument();
    expect(screen.getAllByText("arn:aws:iam::123:policy/ReadOnlyPolicy").length).toBeGreaterThan(1);
    expect(detachUserPolicyMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    expect(await screen.findByText("Refresh policies failed")).toBeInTheDocument();
    expect(screen.getByText("ReadOnlyPolicy", { selector: "td" })).toBeInTheDocument();
    expect(screen.queryByText("Unable to load policies.")).not.toBeInTheDocument();

    await waitFor(() => {
      expect(listUserPoliciesMock).toHaveBeenCalledTimes(2);
    });
  });
});
