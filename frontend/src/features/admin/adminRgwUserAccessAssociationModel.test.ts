import {
  editableRgwUserLinks,
  s3UserGroupLinkAdapter,
  s3UserMembershipAdapter,
  s3UserUserLinkAdapter,
} from "./adminRgwUserAccessAssociationModel";

describe("adminRgwUserAccessAssociationModel", () => {
  it("provides typed adapters for every RGW user access association shape", () => {
    const membership = s3UserMembershipAdapter.createLink(11);
    const userLink = s3UserUserLinkAdapter.createLink(12);
    const groupLink = s3UserGroupLinkAdapter.createLink(13);

    expect(s3UserMembershipAdapter.getId(membership)).toBe(11);
    expect(s3UserUserLinkAdapter.getId(userLink)).toBe(12);
    expect(s3UserGroupLinkAdapter.getId(groupLink)).toBe(13);
    expect(s3UserMembershipAdapter.withAccess(membership, true)).toEqual({
      s3_user_id: 11,
      manager_access: true,
      allow_manager_browser_data_access: true,
    });
  });

  it("keeps Browser-only grants out of hidden Browser edits without granting Manager access", () => {
    const links = [
      { ...s3UserMembershipAdapter.createLink(1), browser_mode: "personal_key" as const },
      { ...s3UserMembershipAdapter.createLink(2), manager_access: false, browser_mode: "shared_key" as const },
    ];
    expect(editableRgwUserLinks(links, true)).toEqual(links);
    expect(editableRgwUserLinks(links, false)).toEqual([
      { ...links[0], browser_mode: undefined },
    ]);
  });
});
