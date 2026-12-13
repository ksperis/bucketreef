import { DEFAULT_MANAGER_FEATURE_POLICIES, DEFAULT_PORTAL_FEATURE_POLICIES, DEFAULT_PROJECT_COLLECTION_POLICIES, DEFAULT_PROJECT_FEATURE_POLICIES } from "../api/featurePolicies";
import type { BrowserFavorite } from "../api/browserFavorites";
import type { User } from "../api/users";
import type { S3Account } from "../api/accounts";
import type { UiGroup, UiGroupUserDetail } from "../api/groups";
import type { StorageEndpoint } from "../api/storageEndpoints";
import type { Bucket, BucketWebsiteConfiguration } from "../api/bucketContracts";
import type { ObjectMetadata, ObjectTag } from "../api/browserContracts";
import type {
  PortalStorageSpaceAccountMemberRole,
  PortalStorageSpaceShareScope,
  PortalStorageSpaceSummary,
  PortalStorageSpaceVisibility,
} from "../api/portal";
import type { PortalStorageSpaceShare } from "../api/portalSharing";
import type { StorageSpaceIconDescriptor } from "../api/storageSpaceIcons";
import type { PortalAdminRequest } from "../api/portalRequests";
import type { AppSettings } from "../api/appSettings";
import type { IAMUser, AccessKey } from "../api/managerIamUsers";
import type { CephAdminRgwUserDetail } from "../api/cephAdminUsers";
import type { IAMGroup } from "../api/managerIamGroups";
import type { IAMRole } from "../api/managerIamRoles";
import type { IamPolicy, InlinePolicy } from "../api/managerIamPolicies";
import type { S3Connection } from "../api/connections";
import type { S3ConnectionAdminItem, S3ConnectionUserDetail } from "../api/s3ConnectionsAdmin";
import type { S3User, S3UserAccessKey } from "../api/s3Users";
import type { UserNotification } from "../api/userNotifications";
import type { CephAdminRgwAccountDetail } from "../api/cephAdminAccounts";
import { createRuntimeId } from "../utils/runtimeId";
import { demoBrowserCorsRule } from "./cors";

const MiB = 1024 ** 2;
export const GiB = 1024 ** 3;
export const FILE_LIMIT = 20 * MiB;
export const TOTAL_LIMIT = 100 * MiB;
export const tools = { bucket_compare: false, bucket_migration: false, bucket_integrity_check: false, bucket_purge: false, feature_rules: false };
export type Persona = "admin" | "manager" | "member" | "project-manager" | "browser-user" | "ceph-admin";
export const personaIds: Record<Persona, number> = { admin: 1, manager: 2, member: 3, "project-manager": 4, "browser-user": 6, "ceph-admin": 5 };
export type DemoObjectVersion = ObjectMetadata & { version_id: string; body: Blob; imported: boolean; deleted?: boolean };
export type DemoObject = { key: string; tags: ObjectTag[]; versions: DemoObjectVersion[] };
export type DemoBucket = Bucket & {
  accountId: number;
  endpointId: number;
  objects: DemoObject[];
  config: Record<string, unknown> & { website: Partial<BucketWebsiteConfiguration> };
};
export type DemoSpace = {
  id: string;
  name: string;
  accountId: number;
  bucketName: string;
  description: string | null;
  owner_label: string | null;
  owner_user_id: number | null;
  visibility: PortalStorageSpaceVisibility;
  share_scope: PortalStorageSpaceShareScope;
  account_member_role: PortalStorageSpaceAccountMemberRole | null;
  project_key: string | null;
  dataset_label: string | null;
  region: string | null;
  archived_at: string | null;
  name_editable: boolean;
  icon: StorageSpaceIconDescriptor;
  shares: PortalStorageSpaceShare[];
};
export type DemoIam = {
  users: (IAMUser & {
    rgw?: Partial<CephAdminRgwUserDetail>;
    allow_manager_browser_data_access_for_all_admins?: boolean | null;
  })[]; groups: IAMGroup[]; roles: IAMRole[]; policies: IamPolicy[];
  keys: Record<string, AccessKey[]>; attachments: Record<string, IamPolicy[]>; inline: Record<string, InlinePolicy[]>;
};
export type DemoUser = Omit<User, "effective_access" | "account_details">;
export type DemoConnection = S3Connection & S3ConnectionAdminItem & { demo_backing_account_id: number | null };

export function refreshConnectionDetails(state: Pick<DemoState, "connections" | "users" | "groups">): void {
  const shared = state.connections.filter((connection) => connection.is_shared);
  for (const user of state.users) {
    user.s3_connection_details = shared.flatMap((connection) => {
      const link = connection.user_details.find((item) => item.id === user.id);
      return link ? [{ id: connection.id, name: connection.name, manager_access: link.manager_access, browser_access: link.browser_access }] : [];
    });
  }
  for (const group of state.groups) {
    group.s3_connection_details = shared.flatMap((connection) => {
      const link = connection.group_details.find((item) => item.id === group.id);
      return link ? [{ id: connection.id, name: connection.name, manager_access: link.manager_access, browser_access: link.browser_access }] : [];
    });
  }
}
export type DemoS3User = Omit<
  S3User,
  | "user_links"
  | "group_links"
  | "storage_endpoint_id"
  | "storage_endpoint_name"
  | "storage_endpoint_url"
  | "bucket_count"
> & {
  accountId: number;
  keys: S3UserAccessKey[];
};

export function createDemoSpace(
  input: Pick<DemoSpace, "id" | "name" | "accountId" | "bucketName"> & Partial<DemoSpace>,
): DemoSpace {
  return {
    id: input.id,
    name: input.name,
    accountId: input.accountId,
    bucketName: input.bucketName,
    description: input.description ?? null,
    owner_label: input.owner_label ?? null,
    owner_user_id: input.owner_user_id ?? null,
    visibility: input.visibility ?? "private",
    share_scope: input.share_scope ?? "restricted",
    account_member_role: input.account_member_role ?? null,
    project_key: input.project_key ?? null,
    dataset_label: input.dataset_label ?? null,
    region: input.region ?? null,
    archived_at: input.archived_at ?? null,
    name_editable: input.name_editable ?? false,
    icon: input.icon ?? { source: "preset", preset: "bucket", url: null, updated_at: null },
    shares: input.shares ?? [],
  };
}

export function createDemoUser(input: Pick<DemoUser, "id" | "email"> & Partial<DemoUser>): DemoUser {
  const role = input.role ?? "ui_user";
  const fullName = input.full_name ?? null;
  const initials = fullName
    ? fullName.split(/\s+/).filter(Boolean).slice(0, 2).map(part => part[0]?.toUpperCase() ?? "").join("")
    : input.email.slice(0, 1).toUpperCase();
  return {
    id: input.id,
    email: input.email,
    full_name: fullName,
    picture_url: input.picture_url ?? null,
    avatar: input.avatar ?? {
      preference: "auto",
      source: "initials",
      url: null,
      initials,
      updated_at: null,
    },
    has_local_password: input.has_local_password ?? true,
    is_active: input.is_active ?? true,
    is_admin: input.is_admin ?? (role === "ui_admin" || role === "ui_superadmin"),
    role,
    can_access_ceph_admin: input.can_access_ceph_admin ?? false,
    can_access_storage_ops: input.can_access_storage_ops ?? false,
    can_create_manual_private_connections: input.can_create_manual_private_connections ?? false,
    can_provision_managed_private_connections: input.can_provision_managed_private_connections ?? false,
    allow_multisite_endpoint_switching: input.allow_multisite_endpoint_switching ?? false,
    manager_tool_access: input.manager_tool_access ?? { ...tools },
    browser_advanced_features_enabled: input.browser_advanced_features_enabled ?? false,
    ui_language: input.ui_language ?? "en",
    quota_alerts_enabled: input.quota_alerts_enabled ?? true,
    quota_alerts_global_watch: input.quota_alerts_global_watch ?? false,
    ui_preferences: input.ui_preferences ?? { theme: null, selected_portal_account_id: null },
    account_links: input.account_links ?? [],
    group_details: input.group_details ?? [],
    s3_user_links: input.s3_user_links ?? [],
    s3_user_details: input.s3_user_details ?? [],
    s3_connection_details: input.s3_connection_details ?? [],
    openstack_cloud_details: input.openstack_cloud_details ?? [],
    last_login_at: input.last_login_at ?? null,
  };
}

export function demoGroupUser(user: DemoUser): UiGroupUserDetail {
  return {
    id: user.id,
    email: user.email,
    role: user.role,
    full_name: user.full_name,
    avatar: user.avatar,
  };
}

export function demoConnectionUser(user: DemoUser): Omit<S3ConnectionUserDetail, "manager_access" | "browser_access"> {
  return {
    id: user.id,
    email: user.email,
    full_name: user.full_name,
    avatar: user.avatar,
  };
}

export function createDemoGroup(input: Pick<UiGroup, "id" | "name"> & Partial<UiGroup>): UiGroup {
  const initials = input.name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map(part => part[0]?.toUpperCase() ?? "")
    .join("");
  return {
    id: input.id,
    name: input.name,
    system_key: input.system_key ?? null,
    description: input.description ?? null,
    avatar: input.avatar ?? {
      source: "initials",
      initials,
      icon: null,
      url: null,
      updated_at: null,
    },
    can_access_ceph_admin: input.can_access_ceph_admin ?? false,
    can_access_storage_ops: input.can_access_storage_ops ?? false,
    can_create_manual_private_connections: input.can_create_manual_private_connections ?? false,
    can_provision_managed_private_connections: input.can_provision_managed_private_connections ?? false,
    allow_multisite_endpoint_switching: input.allow_multisite_endpoint_switching ?? false,
    manager_tool_access: input.manager_tool_access ?? {
      bucket_compare: false,
      bucket_migration: false,
      bucket_integrity_check: false,
      bucket_purge: false,
      feature_rules: false,
    },
    browser_advanced_features_enabled: input.browser_advanced_features_enabled ?? false,
    user_details: input.user_details ?? [],
    account_details: input.account_details ?? [],
    account_links: input.account_links ?? [],
    s3_user_links: input.s3_user_links ?? [],
    s3_user_details: input.s3_user_details ?? [],
    s3_connection_details: input.s3_connection_details ?? [],
    openstack_cloud_details: input.openstack_cloud_details ?? [],
    created_at: input.created_at ?? null,
    updated_at: input.updated_at ?? null,
  };
}

export type DemoState = {
  browserFavorites?: Record<number, BrowserFavorite[]>;
  initializedAt: string; nextId: number; users: DemoUser[]; groups: UiGroup[];
  accounts: (S3Account & { rgw?: Partial<CephAdminRgwAccountDetail> })[]; endpoints: StorageEndpoint[]; buckets: DemoBucket[]; spaces: DemoSpace[];
  s3Users: DemoS3User[];
  requests: PortalAdminRequest[]; iam: Record<number, DemoIam>;
  connections: DemoConnection[];
  notifications: Record<number, UserNotification[]>;
  snapshotInventory: { accountId: number; endpointId: number; bucketName: string; bytes: number; objects: number }[];
  history: { timestamp: string; bytes_in: number; bytes_out: number; ops: number; success_ops: number }[];
};

export function demoGroupsForUser(state: DemoState, userId: number): UiGroup[] {
  return state.groups.filter(group => group.user_details.some(member => member.id === userId));
}

export const settings: AppSettings = {
  general: {
    project_feature_policies: { ...DEFAULT_PROJECT_FEATURE_POLICIES },
    project_collection_policies: { ...DEFAULT_PROJECT_COLLECTION_POLICIES },
    rgw_account_id_prefix: "80",
    allow_managed_rgw_tenant_creation: false,
    documentation_base_url: "https://docs.bucketreef.ksperis.com",
    manager_enabled: true, managed_rgw_accounts_enabled: true, managed_rgw_users_enabled: false,
    shared_s3_connections_enabled: false, private_s3_connections_enabled: true,
    openstack_enabled: false, ceph_admin_enabled: true, storage_ops_enabled: false,
    browser_enabled: true, browser_root_enabled: true, browser_manager_enabled: false,
    browser_portal_enabled: true, browser_ceph_admin_enabled: true, portal_enabled: true,
    cost_enabled: false, endpoint_status_enabled: true, quota_alerts_enabled: true,
    usage_history_enabled: true,
    allow_login_access_keys: false, allow_login_endpoint_list: false, allow_login_custom_endpoint: false,
    require_passkey_for_admins: false, require_passkey_for_users: false,
    allow_user_profile_name_edit: true, allow_user_external_identity_link: false, allow_user_external_identity_unlink: false,
  },
  portal: {
      feature_policies: { ...DEFAULT_PORTAL_FEATURE_POLICIES, private_storage_space_create: "default_on", named_bucket_create: "default_on", user_access_key_create: "default_on", user_external_sharing: "targeted", server_access_logging: "default_on", storage_space_version_cleanup: "targeted" },
    server_access_log_retention_days: 90, max_portal_user_access_keys: 3,
    bucket_defaults: { versioning: true, enable_cors: true, enable_lifecycle: true,
      noncurrent_version_expiration_days: 90, cors_allowed_origins: [] },
  },
  manager: {
      feature_policies: { ...DEFAULT_MANAGER_FEATURE_POLICIES, bucket_integrity_check: "disabled", bucket_compare: "disabled", bucket_quota_management: "targeted", ceph_s3_user_keys: "targeted", access_key_metadata: "disabled", access_key_expiration: "disabled" }, bucket_migration_parallelism_default: 1, bucket_migration_parallelism_max: 1, bucket_migration_max_active_per_endpoint: 1 },
  browser: { allow_direct_uploads: true, allow_sts_uploads: true, allow_proxy_transfers: true, direct_upload_parallelism: 2, proxy_upload_parallelism: 2,
    direct_download_parallelism: 2, proxy_download_parallelism: 2, other_operations_parallelism: 2, streaming_zip_threshold_mb: 200 },
  branding: { primary_color: "#0569f8", login_logo_url: null },
  quota_notifications: { threshold_percent: 80, include_subject_contact_email: false, smtp_port: 587, smtp_starttls: true, smtp_timeout_seconds: 10 },
};

export function newBucket(name: string, account: S3Account, versioning = true): DemoBucket {
  return { name, accountId: account.id, endpointId: account.storage_endpoint_id,
    owner: account.rgw_account_id, owner_name: account.name, creation_date: new Date().toISOString(),
    quota_max_size_bytes: 100 * GiB, quota_max_objects: 100000, tags: [{ key: "environment", value: "demo" }],
    objects: [], config: {
      versioning: { enabled: versioning, status: versioning ? "Enabled" : "Suspended" },
      lifecycle: { rules: [{ ID: "retain-previous-versions", Status: "Enabled", Filter: { Prefix: "" }, NoncurrentVersionExpiration: { NoncurrentDays: 90 } }] },
      cors: { rules: [demoBrowserCorsRule()] }, policy: { policy: null }, encryption: { rules: [] },
      logging: { enabled: false, target_bucket: null, target_prefix: null },
      "object-lock": { enabled: false }, website: {}, notifications: { configuration: {} }, replication: { configuration: {} },
      acl: { owner: account.rgw_account_id, grants: [] },
      "public-access-block": { block_public_acls: true, ignore_public_acls: true, block_public_policy: true, restrict_public_buckets: true },
    } };
}

export function putObject(bucket: DemoBucket, key: string, body: Blob, imported: boolean, date = new Date().toISOString()): DemoObject {
  let object = bucket.objects.find(item => item.key === key);
  if (!object) { object = { key, tags: [], versions: [] }; bucket.objects.push(object); }
  const version: DemoObjectVersion = { key, body, size: body.size, content_type: body.type || "application/octet-stream",
    cache_control: null, content_disposition: null, content_encoding: null, content_language: null,
    expires: null, restore_status: null, imported, metadata: { source: imported ? "local-upload" : "demo-scenario" },
    last_modified: date, etag: `"demo-${body.size}-${date.replace(/\D/g, "")}"`, storage_class: "STANDARD",
    version_id: createRuntimeId() };
  if (!(bucket.config.versioning as { enabled: boolean }).enabled) object.versions = [];
  object.versions.unshift(version);
  return object;
}

export function bucketView(bucket: DemoBucket): Bucket {
  const objects = bucket.objects.map(object => object.versions[0]).filter(v => v && !v.deleted);
  const { objects: _objects, config: _config, accountId: _accountId, endpointId: _endpointId, ...view } = bucket;
  return { ...view, used_bytes: objects.reduce((total, object) => total + object.size, 0), object_count: objects.length,
    features: Object.fromEntries(["versioning", "lifecycle", "cors", "object_lock"].map(feature => {
      const data = bucket.config[feature.replace("_", "-")] as { enabled?: boolean; rules?: unknown[] };
      const active = Boolean(data?.enabled || data?.rules?.length);
      return [feature, { state: active ? "enabled" : "disabled", tone: active ? "active" : "inactive" }];
    })) };
}

export function demoStorageSpaceStatus(
  space: Pick<DemoSpace, "archived_at">,
  bucket: Pick<Bucket, "used_bytes" | "quota_max_size_bytes">,
): PortalStorageSpaceSummary["status"] {
  if (space.archived_at) return "Archived";
  const usedBytes = bucket.used_bytes ?? null;
  const quotaBytes = bucket.quota_max_size_bytes ?? null;
  return usedBytes !== null && quotaBytes !== null && quotaBytes > 0 && usedBytes / quotaBytes >= 0.85
    ? "Attention"
    : "Active";
}

export function emptyIam(): DemoIam { return { users: [], groups: [], roles: [], policies: [], keys: {}, attachments: {}, inline: {} }; }

export function createSeed(): DemoState {
  const now = new Date(); const at = (days: number) => new Date(now.getTime() - days * 86400000).toISOString();
  const endpoints: StorageEndpoint[] = ["Paris · Production", "Lyon · Archive"].map((name, i) => ({
    id: 11 + i, name, endpoint_url: `https://ceph-${i ? "lyon" : "paris"}.demo.invalid`, provider: "ceph",
    region: i ? "eu-lyon-1" : "eu-paris-1", force_path_style: true, verify_tls: true,
    realm_id: "demo-realm", zonegroup_id: "demo-zonegroup", zone_id: i ? "demo-lyon" : "demo-paris",
    latitude: i ? 45.764 : 48.8566, longitude: i ? 4.8357 : 2.3522,
    has_admin_secret: true,
    admin_access_key: "DEMO_NOT_A_REAL_KEY",
    ceph_admin_allowed: false,
    ceph_admin_active: false,
    service_identities: [
      { kind: "runtime", mode: "managed", status: "ready", rgw_uid: null, credentials_configured: true,
        rotation_pending: false, rotation_phase: null, last_error: null, last_reconciled_at: null },
      { kind: "supervision", mode: "managed", status: "ready", rgw_uid: null, credentials_configured: true,
        rotation_pending: false, rotation_phase: null, last_error: null, last_reconciled_at: null },
    ],
    capabilities: { admin: true, account: true, usage: true, metrics: true, iam: true, sts: false, sns: false, sse: true, replication: true, static_website: true },
    admin_ops_permissions: { users_read: true, users_write: true, buckets_read: true, buckets_write: true, accounts_read: true, accounts_write: true,
      usage_read: false, usage_write: false },
    features: { admin: { enabled: true }, account: { enabled: true }, usage: { enabled: true }, metrics: { enabled: true },
      iam: { enabled: true }, sts: { enabled: false }, sns: { enabled: false }, sse: { enabled: true }, replication: { enabled: true },
      static_website: { enabled: true }, healthcheck: { enabled: true, mode: "http" } },
    tags: [{ id: 1, label: "demo", color_key: "sky", scope: "standard" }], is_default: i === 0, is_editable: true, created_at: at(120), updated_at: at(2),
  }));
  const names = ["Helios Retail", "Northwind Research", "BlueHarbor Media", "Alpine Analytics", "Orion Operations"];
  const accounts: S3Account[] = names.map((name, i) => ({
    id: 101 + i, name, rgw_account_id: `RGW${58084876167649330n + BigInt(i)}`, rgw_tenant: "", email: `team-${i}@example.com`,
    tags: [], user_links: [], group_links: [], quota_max_size_bytes: 500 * GiB, quota_max_objects: 500000,
    max_buckets: null, max_users: null, max_roles: null, max_groups: null,
    used_bytes: null, used_objects: null, bucket_count: null, rgw_user_count: null, rgw_user_uids: null, rgw_topic_count: null, rgw_topics: null,
    storage_endpoint_id: endpoints[i % 2].id, storage_endpoint_name: endpoints[i % 2].name,
    storage_endpoint_url: endpoints[i % 2].endpoint_url, storage_endpoint_is_default: i % 2 === 0,
    storage_endpoint_capabilities: endpoints[i % 2].capabilities!, allow_bucket_quota_management: true,
    allow_access_key_metadata: null, allow_access_key_expiration: null, allow_activity_history: null,
    allow_rgw_usage_metrics: null, allow_cost_estimation: null, allow_bucket_usage_stats: null,
    allow_bucket_usage_stats_collection: null, allow_multisite_endpoint_switching: null,
    allow_manager_browser_data_access_for_all_admins: null,
  }));
  const first = ["Alex", "Sam", "Jordan", "Morgan", "Taylor", "Casey", "Robin", "Avery", "Jamie", "Riley", "Cameron", "Drew"];
  const last = ["Martin", "Chen", "Patel", "Garcia", "Kim"];
  const users: DemoUser[] = Array.from({ length: 60 }, (_, i) => {
    const full_name = `${first[i % 12]} ${last[Math.floor(i / 12)]}`;
    return createDemoUser({ id: i + 1, email: `${full_name.toLowerCase().replace(" ", ".")}@example.com`, full_name,
      role: i === 0 ? "ui_superadmin" : i === 4 ? "ui_admin" : "ui_user", is_active: true, has_local_password: true,
      can_access_ceph_admin: i === 4, can_access_storage_ops: false, ui_language: "en",
      can_create_manual_private_connections: true, can_provision_managed_private_connections: false,
      browser_advanced_features_enabled: true, manager_tool_access: { ...tools }, last_login_at: at(i % 9),
      account_links: [{ account_id: 101 + (i < 5 ? 0 : i % 5), manager_role: i === 1 ? "account_administrator" : null,
        portal_role: i === 3 ? "portal_manager" : i === 1 ? null : "portal_user", allow_manager_browser_data_access: false }],
      group_details: [], s3_user_details: [], s3_connection_details: [] });
  });
  for (const user of [users[0], users[4]]) {
    user.account_links = [];
    user.s3_user_links = [];
    user.can_create_manual_private_connections = false;
    user.browser_advanced_features_enabled = false;
    user.manager_tool_access.bucket_compare = false;
  }
  users[1].manager_tool_access.bucket_compare = false;
  users[1].account_links = accounts.map(a => ({ account_id: a.id, manager_role: "account_administrator", portal_role: null, allow_manager_browser_data_access: false }));
  users[2].account_links = accounts.slice(0, 2).map(a => ({ account_id: a.id, manager_role: null, portal_role: "portal_user", allow_manager_browser_data_access: false }));
  users[3].account_links = accounts.slice(0, 2).map(a => ({ account_id: a.id, manager_role: null, portal_role: "portal_manager", allow_manager_browser_data_access: false }));
  users[5].account_links = [];
  for (const user of users) {
    user.account_links = user.account_links.map((link) => ({ ...link, browser_mode: link.portal_role ? "portal" : null }));
  }
  for (const account of accounts) account.user_links = users.flatMap(user => user.account_links?.filter(link => link.account_id === account.id).map(link => ({ ...link, user_id: user.id, user_email: user.email, user_full_name: user.full_name, user_avatar: user.avatar })) ?? []);
  const groups: UiGroup[] = ["Platform", "Engineering", "Design", "Research", "Operations", "Contractors"].map((name, i) => createDemoGroup({
    id: 201 + i,
    name,
    description: `${name} team · demo organisation`,
    user_details: users.filter(u => u.id !== 1 && u.id !== 3 && u.id % 6 === i).map(demoGroupUser),
    created_at: at(90),
    updated_at: at(i),
  }));
  const designGroupGrant = { account_id: accounts[0].id, manager_role: "account_administrator" as const, portal_role: null, allow_manager_browser_data_access: false };
  groups[2].account_links = [designGroupGrant];
  groups[2].account_details = [{ id: accounts[0].id, name: accounts[0].name, rgw_account_id: accounts[0].rgw_account_id }];
  accounts[0].group_links = [{ ...designGroupGrant, group_id: groups[2].id, group_name: groups[2].name, group_description: groups[2].description, group_avatar: groups[2].avatar }];
  const buckets: DemoBucket[] = [];
  // Different account workloads, ordered as documents/media/reports/backups/logs/datasets.
  const objectCounts = [
    [38, 87, 156, 24, 269, 146],
    [64, 43, 118, 21, 181, 353],
    [52, 314, 73, 36, 129, 56],
    [46, 68, 194, 28, 241, 263],
    [41, 59, 92, 32, 287, 89],
  ];
  for (const [accountIndex, account] of accounts.entries()) for (const [bucketIndex, suffix] of ["documents", "media", "reports", "backups", "logs", "datasets"].entries()) {
    const bucket = newBucket(`${account.name.toLowerCase().split(" ")[0]}-${suffix}`, account);
    bucket.creation_date = at(90 - buckets.length);
    putObject(bucket, "README.txt", new Blob([`Welcome to ${account.name}.\nThis is the previous demo revision.\n`], { type: "text/plain" }), false, at(3));
    putObject(bucket, "README.txt", new Blob([`Welcome to ${account.name}\n\nThis is a local, interactive BucketReef demo.\nTry uploading a file, editing its tags, or restoring the previous README version in Portal.\nNo data is sent to a storage service.\n`], { type: "text/plain" }), false, at(1));
    putObject(bucket, "quarterly-report.csv", new Blob(["month,requests,storage_gib\nJuly,128450,42\nAugust,148090,49\nSeptember,175280,58\n"], { type: "text/csv" }), false, at(2));
    putObject(bucket, "architecture.json", new Blob([JSON.stringify({ project: account.name, endpoints: ["Paris", "Lyon"], replicas: 3 }, null, 2)], { type: "application/json" }), false, at(4));
    putObject(bucket, "reef.svg", new Blob(['<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#073b4c"/><circle cx="320" cy="170" r="100" fill="#06d6a0"/><text x="320" y="315" text-anchor="middle" fill="white" font-family="sans-serif" font-size="30">BucketReef · demo</text></svg>'], { type: "image/svg+xml" }), false, at(5));
    const exportCount = objectCounts[accountIndex][bucketIndex] - bucket.objects.length;
    for (let i = 0; i < exportCount; i++) { const object = putObject(bucket, `exports/2026/${String(i + 1).padStart(4, "0")}.json`, new Blob([JSON.stringify({ record: i + 1, project: account.name, status: "processed", amount: 120 + i * 7, note: "Demo payload excerpt. Seeded dataset sizes represent a production inventory." })], { type: "application/json" }), false, at(i % 90)); object.versions[0].size = (4 + (i % 32) * 16) * MiB; }
    buckets.push(bucket);
  }
  const spaces: DemoSpace[] = buckets.slice(0, 12).map((b, i) => createDemoSpace({
    id: `space-${i + 1}`, name: `${b.name.split("-").at(-1)!.replace(/^./, s => s.toUpperCase())} · ${accounts.find(a => a.id === b.accountId)!.name}`,
    accountId: b.accountId, bucketName: b.name, description: "Shared working files and project deliverables.",
    visibility: i % 4 === 0 ? "private" : "shared", share_scope: "account", account_member_role: "Editor",
    owner_user_id: i % 4 === 0 ? 3 : null, owner_label: i % 4 === 0 ? users[2].full_name : null,
    name_editable: true, shares: [],
    project_key: accounts.find(a => a.id === b.accountId)!.name, region: "Paris",
  }));
  const requests: PortalAdminRequest[] = ["account_quota_change", "portal_user_access", "portal_user_access"].map((type, i) => ({
    id: 501 + i, account_id: 101, account_name: accounts[0].name, request_type: type as PortalAdminRequest["request_type"], status: "pending",
    payload: type === "account_quota_change" ? { direction: "increase", target_quota_bytes: 750 * 1024 ** 3, target_quota_unit: "GiB", reason: "Upcoming autumn campaign" } : { intent: "add", target_name: `${first[6 + i]} Williams`, target_email: `new-colleague-${i}@example.com`, portal_role: "portal_user", reason: "Join the project team" },
    error_message: null, requester_user_id: 4, requester_email: users[3].email,
    decided_by_email: null, decided_at: null,
    created_at: at(i + 1), updated_at: at(i + 1), messages: [],
  }));
  const iam: Record<number, DemoIam> = {};
  for (const account of accounts) {
    iam[account.id] = { ...emptyIam(), users: ["backup-service", "analytics-reader", "media-editor"].map(name => ({ name, path: "/services/", arn: `arn:aws:iam::${account.rgw_account_id}:user/${name}`, groups: ["applications"], policies: [], inline_policies: [], has_keys: false, allow_manager_browser_data_access_for_all_admins: null })),
      groups: [{ name: "applications", path: "/teams/" }],
      roles: [{ name: "ApplicationReadOnly", path: "/applications/", arn: `arn:aws:iam::${account.rgw_account_id}:role/ApplicationReadOnly`, max_session_duration: 3600, tags: [{ key: "environment", value: "demo" }], assume_role_policy_document: { Version: "2012-10-17", Statement: [] } }], policies: [{ name: "ReadProjectObjects", arn: `arn:aws:iam::${account.rgw_account_id}:policy/ReadProjectObjects`, document: { Version: "2012-10-17", Statement: [{ Effect: "Allow", Action: ["s3:GetObject", "s3:ListBucket"], Resource: ["*"] }] } }] };
  }
  const s3UserSeeds = [
    { id: 10100, accountId: 101, uid: "helios-analytics", name: "Helios Analytics" },
    { id: 10101, accountId: 101, uid: "helios-backup", name: "Helios Backup" },
    { id: 10200, accountId: 102, uid: "northwind-reader", name: "Northwind Reader" },
    { id: 10300, accountId: 103, uid: "media-editor", name: "Media Editor" },
    { id: 10400, accountId: 104, uid: "analytics-reader", name: "Analytics Reader" },
    { id: 10500, accountId: 105, uid: "ops-backup", name: "Operations Backup" },
  ] as const;
  const s3Users: DemoS3User[] = s3UserSeeds.map((seed, index) => ({
    id: seed.id,
    accountId: seed.accountId,
    name: seed.name,
    description: `Demo RGW user for ${accounts.find(account => account.id === seed.accountId)!.name}.`,
    rgw_user_uid: seed.uid,
    rgw_tenant: "",
    tags: [],
    email: `${seed.uid}@example.com`,
    created_at: at(75 - index * 4),
    quota_max_size_bytes: index === 0 ? 250 * GiB : null,
    quota_max_objects: index === 0 ? 250000 : null,
    max_buckets: 100,
    allow_bucket_quota_management: null,
    allow_access_key_management: null,
    allow_access_key_metadata: null,
    allow_access_key_expiration: null,
    allow_activity_history: null,
    allow_rgw_usage_metrics: null,
    allow_cost_estimation: null,
    allow_bucket_usage_stats: null,
    allow_bucket_usage_stats_collection: null,
    allow_multisite_endpoint_switching: null,
    allow_manager_browser_data_access_for_all_admins: null,
    allow_managed_private_connection_provisioning: null,
    keys: [{
      access_key_id: `BRDEMO${seed.id}`,
      status: "Active",
      created_at: at(60 - index),
      is_ui_managed: true,
      is_active: true,
      is_private_access_managed: false,
      managed_connection_id: null,
      name: "BucketReef interface",
      notes: "Demo-only interface key",
      expires_at: null,
      expiration_state: null,
      expiration_enforced_at: null,
      expiration_last_attempt_at: null,
      expiration_last_error: null,
    }],
  }));
  users[1].s3_user_links = [{ s3_user_id: 10100, manager_access: true, allow_manager_browser_data_access: false }];
  users[8].s3_user_links = [{ s3_user_id: 10200, manager_access: true, allow_manager_browser_data_access: false }];
  groups[1].s3_user_links = [{ s3_user_id: 10101, manager_access: true, allow_manager_browser_data_access: false }];
  groups[2].s3_user_links = [{ s3_user_id: 10300, manager_access: true, allow_manager_browser_data_access: false }];
  groups[3].s3_user_links = [{ s3_user_id: 10400, manager_access: true, allow_manager_browser_data_access: false }];
  for (const u of users) u.group_details = groups.filter(g => g.user_details?.some(m => m.id === u.id)).map(g => ({ id: g.id, name: g.name }));
  const state: DemoState = { initializedAt: now.toISOString(), nextId: 1000, endpoints, accounts, users, groups, buckets, spaces, s3Users, requests, iam,
    connections: [...endpoints.map((e, i): DemoConnection => ({
      id: 301 + i,
      name: `${e.name} · service connection`,
      storage_endpoint_id: e.id,
      endpoint_url: e.endpoint_url,
      is_active: true,
      execution_status: "ready",
      remediation_reason: null,
      capabilities: {},
      rgw_user_uid: null,
      rgw_tenant: null,
      rgw_account_id: null,
      provider_hint: "ceph",
      region: e.region ?? null,
      force_path_style: false,
      verify_tls: true,
      allow_activity_history: null,
      created_by_user_id: 2,
      created_by_email: users[1].email,
      created_by_full_name: users[1].full_name,
      created_by_avatar: users[1].avatar,
      user_count: 1,
      user_details: [{ ...demoConnectionUser(users[1]), manager_access: true, browser_access: false }],
      group_details: [],
      tags: [],
      last_used_at: null,
      created_at: at(60),
      updated_at: null,
      is_shared: true,
      access_manager: true,
      access_browser: false,
      server_managed: false,
      managed_access_state: null,
      access_key_id: "DEMO_NOT_A_REAL_KEY",
      demo_backing_account_id: null,
    })), {
      id: 303,
      name: "Helios S3 access",
      storage_endpoint_id: endpoints[0].id,
      endpoint_url: endpoints[0].endpoint_url,
      is_active: true,
      execution_status: "ready",
      remediation_reason: null,
      capabilities: {},
      rgw_user_uid: null,
      rgw_tenant: null,
      rgw_account_id: accounts[0].rgw_account_id,
      provider_hint: "ceph",
      region: endpoints[0].region ?? null,
      force_path_style: endpoints[0].force_path_style,
      verify_tls: endpoints[0].verify_tls,
      allow_activity_history: null,
      created_by_user_id: users[5].id,
      created_by_email: users[5].email,
      created_by_full_name: users[5].full_name,
      created_by_avatar: users[5].avatar,
      user_count: 0,
      user_details: [],
      group_details: [],
      tags: [],
      last_used_at: null,
      created_at: at(45),
      updated_at: null,
      is_shared: false,
      access_manager: false,
      access_browser: true,
      server_managed: false,
      managed_access_state: null,
      access_key_id: "DEMO_NOT_A_REAL_KEY",
      demo_backing_account_id: accounts[0].id,
    } satisfies DemoConnection],
    notifications: Object.fromEntries(users.map(u => [u.id, [
      {
        id: 1,
        type: "demo",
        severity: "info",
        title: "Welcome to your live demo",
        message: "Changes stay in this browser. Use the profile bar to follow a Portal request through approval.",
        subject_type: null,
        storage_endpoint_id: null,
        s3_account_id: null,
        s3_user_id: null,
        payload: {},
        created_at: at(0),
        read_at: null,
      },
      {
        id: 2,
        type: "endpoint",
        severity: "warning",
        title: "Paris latency recovered",
        message: "Historical incident · service returned to normal after 8 minutes.",
        subject_type: null,
        storage_endpoint_id: null,
        s3_account_id: null,
        s3_user_id: null,
        payload: {},
        created_at: at(2),
        read_at: at(0),
      },
    ]])),
    snapshotInventory: buckets.map(b => ({ accountId: b.accountId, endpointId: b.endpointId, bucketName: b.name, bytes: bucketView(b).used_bytes ?? 0, objects: bucketView(b).object_count ?? 0 })),
    history: Array.from({ length: 90 }, (_, i) => ({ timestamp: at(89 - i), bytes_in: (2 + i / 18 + Math.sin(i) * .4) * GiB, bytes_out: (3 + i / 12) * GiB, ops: 24000 + i * 850, success_ops: 23980 + i * 849 })),
  };
  refreshConnectionDetails(state);
  return state;
}
