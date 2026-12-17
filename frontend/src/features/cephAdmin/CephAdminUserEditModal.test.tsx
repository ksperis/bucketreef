import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CephAdminUserEditModal from "./CephAdminUserEditModal";

const getDetail = vi.fn();
const updateConfig = vi.fn();
vi.mock("../../api/cephAdminAccounts", () => ({
  getCephAdminAccountDetail: vi.fn().mockRejectedValue(new Error("Account details unavailable")),
}));
vi.mock("../../api/cephAdminUsers", () => ({
  getCephAdminUserDetail: (...args: unknown[]) => getDetail(...args),
  updateCephAdminUserConfig: (...args: unknown[]) => updateConfig(...args),
}));

const detail = {
  uid: "alice", tenant: "tenant-a", display_name: "Alice", email: "alice@example.com",
  account_id: "RGW12345678901234567", suspended: false, admin: false, system: false,
  max_buckets: 8, op_mask: "read", default_placement: "default-placement", default_storage_class: "STANDARD",
  quota: { enabled: true, max_size_bytes: 1024 ** 3, max_objects: 100 }, caps: ["users=read"], keys: [],
};

async function openConfiguration(onClose = vi.fn()) {
  render(<CephAdminUserEditModal endpointId={7} uid="alice" tenant="tenant-a" canViewMetrics={false} onClose={onClose} />);
  await screen.findByRole("heading", { name: "Alice" });
  fireEvent.click(screen.getByRole("tab", { name: "Ceph Admin" }));
  return screen.getByRole("form", { name: "RGW user configuration" });
}

describe("RGW user configuration form", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    getDetail.mockResolvedValue(detail);
    updateConfig.mockResolvedValue(detail);
  });

  it("preserves endpoint, tenant and unchanged quotas while normalizing shared profile and caps fields", async () => {
    const form = await openConfiguration();
    fireEvent.change(screen.getByLabelText("Display name"), { target: { value: " Alice Ops " } });
    fireEvent.change(screen.getByLabelText("Default placement"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("Caps mode"), { target: { value: "add" } });
    fireEvent.change(screen.getByRole("textbox", { name: /^Caps$/ }), { target: { value: "users=read,write;usage=read\nusers=read,write" } });
    fireEvent.submit(form);
    await waitFor(() => expect(updateConfig).toHaveBeenCalledWith(7, "alice", expect.objectContaining({
      display_name: "Alice Ops",
      caps: { mode: "add", values: ["users=read,write", "usage=read"] },
      extra_params: { "default-placement": "", "default-storage-class": "STANDARD" },
    }), "tenant-a", "RGW12345678901234567"));
    const payload = updateConfig.mock.calls[0][2];
    expect(payload).not.toHaveProperty("account_root");
    for (const field of ["admin", "system"]) expect(payload).not.toHaveProperty(field);
    for (const field of ["quota_enabled", "quota_max_size_bytes", "quota_max_objects"]) expect(payload).not.toHaveProperty(field);
  });

  it("keeps admin and system flags read-only while suspended remains editable", async () => {
    await openConfiguration();
    expect(screen.getByLabelText("Suspended")).toBeEnabled();
    expect(screen.getByLabelText("Admin")).toBeDisabled();
    expect(screen.getByLabelText("System")).toBeDisabled();
  });

  it("shows field errors, clears them on correction and retains explicit quota clearing", async () => {
    const form = await openConfiguration();
    for (const label of ["Max buckets", "Storage quota", "Object quota"]) fireEvent.change(screen.getByLabelText(label), { target: { value: "-1" } });
    fireEvent.submit(form);
    expect(updateConfig).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByLabelText("Max buckets")).toHaveFocus());
    for (const label of ["Max buckets", "Storage quota", "Object quota"]) {
      expect(screen.getByLabelText(label)).toHaveAttribute("aria-invalid", "true");
      fireEvent.change(screen.getByLabelText(label), { target: { value: "" } });
      expect(screen.getByLabelText(label)).not.toHaveAttribute("aria-invalid", "true");
    }
    fireEvent.change(screen.getByRole("textbox", { name: /^Caps$/ }), { target: { value: "" } });
    fireEvent.submit(form);
    await waitFor(() => expect(updateConfig).toHaveBeenCalledWith(7, "alice", expect.objectContaining({
      max_buckets: null, quota_max_size_bytes: null, quota_max_objects: null, caps: { mode: "replace", values: [] },
    }), "tenant-a", "RGW12345678901234567"));
  });

  it.each([0, 1537, 1024 ** 3 + 1])("preserves an unchanged %d-byte quota on a profile save", async (bytes) => {
    const currentDetail = { ...detail, quota: { enabled: true, max_size_bytes: bytes, max_objects: 0 } };
    getDetail.mockResolvedValueOnce(currentDetail);
    updateConfig.mockResolvedValueOnce(currentDetail);
    const form = await openConfiguration();
    expect(screen.getByLabelText("Storage quota")).toHaveValue(bytes);
    expect(screen.getByLabelText("Unit")).toHaveValue(bytes === 0 ? "GiB" : "B");
    expect(screen.getByLabelText("Object quota")).toHaveValue(0);
    fireEvent.change(screen.getByLabelText("Display name"), { target: { value: "Alice Ops" } });
    fireEvent.submit(form);
    await waitFor(() => expect(updateConfig).toHaveBeenCalledOnce());
    for (const field of ["quota_enabled", "quota_max_size_bytes", "quota_max_objects"]) {
      expect(updateConfig.mock.calls[0][2]).not.toHaveProperty(field);
    }
  });

  it("disables the user quota without clearing the existing limits", async () => {
    const form = await openConfiguration();
    fireEvent.click(screen.getByLabelText("Enable user quota"));
    expect(screen.getByLabelText("Storage quota")).toBeDisabled();
    fireEvent.submit(form);
    await waitFor(() => expect(updateConfig).toHaveBeenCalledOnce());
    const payload = updateConfig.mock.calls[0][2];
    expect(payload).toHaveProperty("quota_enabled", false);
    expect(payload).not.toHaveProperty("quota_max_size_bytes");
    expect(payload).not.toHaveProperty("quota_max_objects");
  });

  it("submits an explicit byte limit without rounding", async () => {
    const form = await openConfiguration();
    fireEvent.change(screen.getByLabelText("Unit"), { target: { value: "B" } });
    fireEvent.change(screen.getByLabelText("Storage quota"), { target: { value: "1073741825" } });
    fireEvent.submit(form);
    await waitFor(() => expect(updateConfig).toHaveBeenCalledOnce());
    expect(updateConfig.mock.calls[0][2]).toHaveProperty("quota_max_size_bytes", 1073741825);
    expect(updateConfig.mock.calls[0][2]).not.toHaveProperty("quota_max_objects");
  });

  it("freezes the pending draft, prevents duplicate saves and retains retry values", async () => {
    let rejectRequest!: (error: Error) => void;
    updateConfig.mockReturnValueOnce(new Promise((_, reject) => { rejectRequest = reject; }));
    const onClose = vi.fn();
    const form = await openConfiguration(onClose);
    fireEvent.change(screen.getByLabelText("Display name"), { target: { value: "Alice Ops" } });
    fireEvent.submit(form);
    for (const field of form.querySelectorAll<HTMLElement>("input, select, textarea")) expect(field).toBeDisabled();
    fireEvent.submit(form);
    fireEvent.click(screen.getByRole("button", { name: "Close details" }));
    expect(updateConfig).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
    await act(async () => rejectRequest(new Error("RGW refused the update")));
    expect(await screen.findByText("RGW refused the update")).toBeInTheDocument();
    expect(screen.getByLabelText("Display name")).toHaveValue("Alice Ops");
    fireEvent.submit(form);
    await waitFor(() => expect(updateConfig).toHaveBeenCalledTimes(2));
    expect(updateConfig.mock.calls[1]).toEqual(updateConfig.mock.calls[0]);
  });

  it("guards drawer navigation while the user configuration is dirty", async () => {
    const next = vi.fn();
    render(
      <CephAdminUserEditModal
        endpointId={7}
        uid="alice"
        tenant="tenant-a"
        canViewMetrics={false}
        navigation={{ next, position: "1 / 2" }}
        onClose={vi.fn()}
      />
    );
    await screen.findByRole("heading", { name: "Alice" });
    fireEvent.click(screen.getByRole("tab", { name: "Ceph Admin" }));
    fireEvent.change(screen.getByLabelText("Display name"), { target: { value: "Alice Ops" } });

    fireEvent.click(screen.getByRole("button", { name: "Next user" }));
    expect(next).not.toHaveBeenCalled();
    expect(screen.getByRole("dialog", { name: "Discard changes?" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(next).toHaveBeenCalledOnce();
  });

  it("does not allow configuration without successfully loaded user details", async () => {
    getDetail.mockRejectedValueOnce(new Error("Unable to read user"));
    render(<CephAdminUserEditModal endpointId={7} uid="alice" canViewMetrics={false} onClose={vi.fn()} />);
    await screen.findByText("Unable to read user");
    fireEvent.click(screen.getByRole("tab", { name: "Ceph Admin" }));
    expect(screen.getByText("Unable to read user")).toBeInTheDocument();
    expect(screen.getByLabelText("Display name")).toBeDisabled();
    expect(screen.getByRole("button", { name: "Save configuration" })).toBeDisabled();
    fireEvent.submit(screen.getByRole("form", { name: "RGW user configuration" }));
    expect(updateConfig).not.toHaveBeenCalled();
  });

  it("blocks a stale selected account instead of editing the identity returned by RGW", async () => {
    render(
      <CephAdminUserEditModal
        endpointId={7} uid="alice" tenant="tenant-a"
        expectedAccountId="RGW88888888888888888"
        canViewMetrics={false} onClose={vi.fn()}
      />
    );
    expect(await screen.findByText(/RGW user account has changed/)).toBeInTheDocument();
    expect(getDetail).toHaveBeenCalledWith(7, "alice", "tenant-a", "RGW88888888888888888");
    fireEvent.click(screen.getByRole("tab", { name: "Ceph Admin" }));
    expect(screen.getByRole("button", { name: "Save configuration" })).toBeDisabled();
    expect(updateConfig).not.toHaveBeenCalled();
  });
});
