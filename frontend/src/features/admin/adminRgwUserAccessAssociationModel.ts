/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import type {
  S3UserGroupLinkInput,
  S3UserUserLinkInput,
} from "../../api/s3Users";
import type { S3UserMembership } from "../../api/users";
import type { S3UserAccessGrant } from "../../api/accountAccess";

export type AdminRgwUserAccessLink = S3UserAccessGrant;

export function editableRgwUserLinks<T extends S3UserAccessGrant>(links: T[], browserVisible: boolean): T[] {
  if (browserVisible) return links;
  return links.filter((link) => link.manager_access)
    .map((link) => ({ ...link, browser_mode: undefined }));
}

export type AdminRgwUserAccessLinkAdapter<
  TLink extends AdminRgwUserAccessLink,
> = {
  getId: (link: TLink) => number;
  createLink: (id: number) => TLink;
  withAccess: (link: TLink, allowed: boolean) => TLink;
};

function withAccess<TLink extends AdminRgwUserAccessLink>(
  link: TLink,
  allowed: boolean,
): TLink {
  return { ...link, allow_manager_browser_data_access: allowed };
}

export const s3UserMembershipAdapter: AdminRgwUserAccessLinkAdapter<S3UserMembership> = {
  getId: (link) => link.s3_user_id,
  createLink: (id) => ({
    s3_user_id: id,
    manager_access: true,
    allow_manager_browser_data_access: false,
  }),
  withAccess,
};

export const s3UserUserLinkAdapter: AdminRgwUserAccessLinkAdapter<S3UserUserLinkInput> = {
  getId: (link) => link.user_id,
  createLink: (id) => ({
    user_id: id,
    manager_access: true,
    allow_manager_browser_data_access: false,
  }),
  withAccess,
};

export const s3UserGroupLinkAdapter: AdminRgwUserAccessLinkAdapter<S3UserGroupLinkInput> = {
  getId: (link) => link.group_id,
  createLink: (id) => ({
    group_id: id,
    manager_access: true,
    allow_manager_browser_data_access: false,
  }),
  withAccess,
};
