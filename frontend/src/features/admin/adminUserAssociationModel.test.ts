import { describe, expect, it } from "vitest";
import { adminUserAssociationSelection } from "./adminUserAssociationModel";

describe("adminUserAssociationModel", () => {
  it("projects persisted associations into editor selections", () => {
    expect(adminUserAssociationSelection({
      account_links: [{
        account_id: 7,
        name: "Production",
        rgw_account_id: "RGW-ACC-7",
        manager_role: "account_administrator",
        portal_role: "portal_user",
        allow_manager_browser_data_access: true,
        browser_mode: "portal",
      }],
      s3_user_links: [{
        s3_user_id: 8,
        name: "Archive",
        allow_manager_browser_data_access: false,
        manager_access: false,
        browser_mode: "personal_key",
      }],
      s3_connection_details: [{ id: 9, name: "Shared S3", manager_access: false, browser_access: true }],
      group_details: [{ id: 10, name: "Operators" }],
      openstack_cloud_details: [{ id: 11, name: "Production" }],
    })).toEqual({
      accounts: [{
        id: 7,
        manager_role: "account_administrator",
        portal_role: "portal_user",
        allow_manager_browser_data_access: true,
        browser_mode: "portal",
      }],
      s3Users: [{
        s3_user_id: 8,
        allow_manager_browser_data_access: false,
        manager_access: false,
        browser_mode: "personal_key",
      }],
      connections: [],
      browserConnections: [9],
      groups: [10],
      openStack: [11],
    });
  });
});
