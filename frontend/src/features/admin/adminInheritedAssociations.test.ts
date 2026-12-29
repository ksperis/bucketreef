/*
 * Copyright (c) 2026 Laurent Barbe
 * Licensed under the Apache License, Version 2.0
 */
import { describe, expect, it } from "vitest";

import type { AccessAuditRight, AccessAuditRow } from "../../api/accessAudit";
import { buildAdminInheritedAssociations } from "./adminInheritedAssociations";

const principal = {
  id: 7,
  email: "ui7@example.com",
  full_name: null,
  role: "ui_user" as const,
  is_active: true,
};

function auditRow(
  scope: AccessAuditRow["scope"],
  target: { id: number | null; name: string; identifier?: string | null },
  rights: AccessAuditRight[],
): AccessAuditRow {
  return {
    key: `7:${scope}:${target.id ?? "none"}`,
    principal,
    scope,
    target: { identifier: null, ...target },
    rights,
  };
}

function groupSource(groupId: number, groupName: string | null) {
  return { kind: "group" as const, group_id: groupId, group_name: groupName };
}

function directSource() {
  return { kind: "direct" as const, group_id: null, group_name: null };
}

function right(code: AccessAuditRight["code"], sources: AccessAuditRight["sources"]) {
  return { code, sources };
}

describe("buildAdminInheritedAssociations", () => {
  it("maps group-sourced account rights to an inherited account association", () => {
    const result = buildAdminInheritedAssociations([
      auditRow("rgw_account", { id: 101, name: "acc-101" }, [
        right("account_administrator", [groupSource(50, "ops-group")]),
        right("portal_user", [groupSource(50, "ops-group")]),
        right("browser_account_root", [groupSource(50, "ops-group")]),
        right("browser_portal", [groupSource(50, "ops-group")]),
      ]),
    ]);
    expect(result.accounts.get(101)).toEqual({
      id: 101,
      label: "acc-101",
      groups: [{ id: 50, name: "ops-group" }],
      manager: true,
      portalRole: "portal_user",
      browserMode: "account_root",
    });
    expect(result.s3Users.size).toBe(0);
    expect(result.connections.size).toBe(0);
  });

  it("prefers the portal manager role over the portal user role", () => {
    const result = buildAdminInheritedAssociations([
      auditRow("rgw_account", { id: 101, name: "acc-101" }, [
        right("portal_user", [groupSource(50, "ops-group")]),
        right("portal_manager", [groupSource(50, "ops-group")]),
      ]),
    ]);
    expect(result.accounts.get(101)?.portalRole).toBe("portal_manager");
  });

  it("ignores direct-only resources and platform rows", () => {
    const result = buildAdminInheritedAssociations([
      auditRow("rgw_account", { id: 102, name: "acc-102" }, [
        right("account_administrator", [directSource()]),
      ]),
      auditRow("platform", { id: null, name: "Platform" }, [
        right("ceph_admin", [groupSource(50, "ops-group")]),
      ]),
    ]);
    expect(result.accounts.size).toBe(0);
  });

  it("keeps the highest-priority persisted browser mode for RGW users", () => {
    const result = buildAdminInheritedAssociations([
      auditRow("rgw_user", { id: 21, name: "s3-user-21" }, [
        right("rgw_user_access", [groupSource(50, "ops-group")]),
        right("browser_personal_key", [groupSource(50, "ops-group")]),
        right("browser_shared_key", [groupSource(51, "backup-group")]),
      ]),
    ]);
    const entry = result.s3Users.get(21);
    expect(entry?.manager).toBe(true);
    expect(entry?.browserMode).toBe("shared_key");
    expect(entry?.groups).toEqual([
      { id: 50, name: "ops-group" },
      { id: 51, name: "backup-group" },
    ]);
  });

  it("maps shared connection rights to an inherited connection association", () => {
    const result = buildAdminInheritedAssociations([
      auditRow("s3_connection", { id: 201, name: "conn-201" }, [
        right("shared_connection_access", [groupSource(50, "ops-group")]),
        right("browser_connection", [groupSource(50, "ops-group")]),
      ]),
    ]);
    expect(result.connections.get(201)).toEqual({
      id: 201,
      label: "conn-201",
      groups: [{ id: 50, name: "ops-group" }],
      manager: true,
      browserMode: "connection",
    });
  });

  it("merges duplicate group sources and prefers named sources", () => {
    const result = buildAdminInheritedAssociations([
      auditRow("rgw_account", { id: 103, name: "acc-103" }, [
        right("account_administrator", [{ kind: "group", group_id: 50, group_name: null }]),
        right("browser_portal", [groupSource(50, "ops-group")]),
      ]),
    ]);
    expect(result.accounts.get(103)?.groups).toEqual([{ id: 50, name: "ops-group" }]);
  });
});
