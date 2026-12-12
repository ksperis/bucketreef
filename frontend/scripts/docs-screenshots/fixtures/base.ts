import type { AccountUserLink } from "../../../src/api/accounts";
import type { GeneralSettings } from "../../../src/api/appSettings";
import type { ExecutionContext, WorkspaceAccess } from "../../../src/api/executionContexts";
import type { ManagerContext } from "../../../src/api/managerContext";
import type { BucketMigrationListItem } from "../../../src/api/managerMigrations";
import {
  DEFAULT_MANAGER_FEATURE_POLICIES,
  DEFAULT_PROJECT_COLLECTION_POLICIES,
  DEFAULT_PROJECT_FEATURE_POLICIES,
} from "../../../src/api/featurePolicies";
import type { User } from "../../../src/api/users";
import type { MockRule } from "../types";
import { adminUser, storageUser, superAdminUser } from "./users";

const NOW = "2026-03-08T09:00:00Z";
const MB = 1024 ** 2;
const GB = 1024 ** 3;
const TB = 1024 ** 4;

const ADMIN_ACCOUNTS = [
  {
    id: 101,
    name: "Helios Retail",
    tags: [{ id: 901, label: "prod", color_key: "emerald", scope: "standard" }],
    user_links: [
      { user_id: 1, manager_role: "account_administrator", portal_role: "portal_manager", user_email: "admin.docs@example.com", user_full_name: null, user_avatar: null, allow_manager_browser_data_access: true },
      { user_id: 2, manager_role: "account_administrator", portal_role: "portal_manager", user_email: "platform.admin@example.com", user_full_name: null, user_avatar: null, allow_manager_browser_data_access: true },
      { user_id: 3, manager_role: null, portal_role: "portal_user", user_email: "storage.user@example.com", user_full_name: null, user_avatar: null, allow_manager_browser_data_access: false },
    ] satisfies AccountUserLink[],
    group_links: [],
    rgw_account_id: "RGW-HELIOS",
    storage_endpoint_id: 11,
    storage_endpoint_name: "Default",
    storage_endpoint_url: "https://s3-default.docs.example.com",
    storage_endpoint_is_default: true,
    storage_endpoint_capabilities: { account: true, admin: true, usage: true },
    allow_bucket_quota_management: true,
  },
  {
    id: 102,
    name: "Northwind Ops",
    tags: [{ id: 902, label: "ops", color_key: "sky", scope: "standard" }],
    user_links: [{ user_id: 2, manager_role: "account_administrator", portal_role: null, user_email: "platform.admin@example.com", user_full_name: null, user_avatar: null, allow_manager_browser_data_access: false }] satisfies AccountUserLink[],
    group_links: [],
    rgw_account_id: "RGW-NORTHWIND",
    storage_endpoint_id: 12,
    storage_endpoint_name: "Archive",
    storage_endpoint_url: "https://s3-archive.docs.example.com",
    storage_endpoint_is_default: false,
    storage_endpoint_capabilities: { account: true, admin: true, usage: true },
    allow_bucket_quota_management: false,
  },
];

const ADMIN_UI_USERS: User[] = [
  {
    ...superAdminUser,
    can_access_storage_ops: true,
    effective_access: {
      ...superAdminUser.effective_access,
      can_access_storage_ops: true,
    },
    last_login_at: "2026-03-08T08:45:00Z",
  },
  {
    ...adminUser,
    can_access_storage_ops: true,
    account_links: [
      ...adminUser.account_links,
      { account_id: 102, manager_role: "account_administrator", portal_role: null, allow_manager_browser_data_access: false },
    ],
    account_details: [...adminUser.account_details, { id: 102, name: "Northwind Ops", rgw_account_id: "RGW-NORTHWIND" }],
    effective_access: {
      ...adminUser.effective_access,
      can_access_storage_ops: true,
      account_links: [
        ...adminUser.effective_access.account_links,
        {
          account_id: 102,
          manager_role: "account_administrator",
          portal_role: null,
          allow_manager_browser_data_access: false,
          provenance: {
            direct_manager_role: "account_administrator",
            direct_portal_role: null,
            direct_determines_effective_manager_role: true,
            direct_determines_effective_portal_role: false,
            direct_allow_manager_browser_data_access: false,
            groups: [],
          },
        },
      ],
    },
    last_login_at: "2026-03-08T08:15:00Z",
  },
  {
    ...storageUser,
    can_access_storage_ops: true,
    effective_access: {
      ...storageUser.effective_access,
      can_access_storage_ops: true,
    },
    last_login_at: "2026-03-07T17:20:00Z",
  },
];

const ADMIN_STORAGE_ENDPOINTS = [
  {
    id: 11,
    name: "Default",
    endpoint_url: "https://s3-default.docs.example.com",
    admin_endpoint: "https://rgw-admin.docs.example.com",
    region: "eu-west-1",
    verify_tls: true,
    provider: "ceph",
    admin_access_key: "KLOADMINDEFAULT",
    has_admin_secret: true,
    service_identities: [
      { kind: "runtime", mode: "managed", status: "ready", credentials_configured: true },
      { kind: "supervision", mode: "managed", status: "ready", credentials_configured: true },
    ],
    capabilities: {
      admin: true,
      account: true,
      sts: false,
      usage: true,
      metrics: true,
      static_website: true,
      iam: true,
      sns: true,
      sse: true,
      replication: true,
    },
    features: {
      admin: { enabled: true, endpoint: "https://rgw-admin.docs.example.com" },
      account: { enabled: true },
      sts: { enabled: false },
      usage: { enabled: true },
      metrics: { enabled: true },
      static_website: { enabled: true },
      iam: { enabled: true },
      sns: { enabled: true },
      sse: { enabled: true },
      replication: { enabled: true },
      healthcheck: { enabled: true, mode: "http", url: "https://s3-default.docs.example.com/health" },
    },
    is_default: true,
    is_editable: true,
    tags: [
      { id: 951, label: "prod", color_key: "emerald", scope: "standard" },
      { id: 952, label: "rgw-a", color_key: "sky", scope: "administrative" },
    ],
    created_at: "2026-01-01T00:00:00Z",
    updated_at: NOW,
  },
  {
    id: 12,
    name: "Archive",
    endpoint_url: "https://s3-archive.docs.example.com",
    admin_endpoint: null,
    region: "eu-west-2",
    verify_tls: true,
    provider: "other",
    admin_access_key: null,
    has_admin_secret: false,
    service_identities: [],
    capabilities: {
      admin: false,
      account: false,
      sts: false,
      usage: false,
      metrics: false,
      static_website: false,
      iam: true,
      sns: false,
      sse: true,
      replication: false,
    },
    features: {
      admin: { enabled: false, endpoint: null },
      account: { enabled: false },
      sts: { enabled: false },
      usage: { enabled: false },
      metrics: { enabled: false },
      static_website: { enabled: false },
      iam: { enabled: true },
      sns: { enabled: false },
      sse: { enabled: true },
      replication: { enabled: false },
      healthcheck: { enabled: true, mode: "http", url: "https://s3-archive.docs.example.com/health" },
    },
    is_default: false,
    is_editable: false,
    tags: [{ id: 953, label: "archive", color_key: "slate", scope: "standard" }],
    created_at: "2026-01-15T00:00:00Z",
    updated_at: NOW,
  },
];

export const GENERAL_SETTINGS = {
  project_feature_policies: DEFAULT_PROJECT_FEATURE_POLICIES,
  project_collection_policies: DEFAULT_PROJECT_COLLECTION_POLICIES,
  manager_feature_policies: DEFAULT_MANAGER_FEATURE_POLICIES,
  rgw_account_id_prefix: "80",
  allow_managed_rgw_tenant_creation: false,
  documentation_base_url: "https://docs.bucketreef.ksperis.com",
  manager_enabled: true,
  managed_rgw_accounts_enabled: true,
  managed_rgw_users_enabled: true,
  shared_s3_connections_enabled: true,
  private_s3_connections_enabled: true,
  openstack_enabled: false,
  ceph_admin_enabled: true,
  storage_ops_enabled: false,
  browser_enabled: true,
  browser_root_enabled: true,
  browser_manager_enabled: true,
  browser_portal_enabled: true,
  browser_ceph_admin_enabled: true,
  portal_enabled: true,
  cost_enabled: false,
  endpoint_status_enabled: true,
  quota_alerts_enabled: false,
  usage_history_enabled: true,
  allow_login_access_keys: false,
  allow_login_endpoint_list: true,
  allow_login_custom_endpoint: false,
  require_passkey_for_admins: false,
  require_passkey_for_users: false,
  allow_user_profile_name_edit: true,
  allow_user_external_identity_link: true,
  allow_user_external_identity_unlink: true,
} satisfies GeneralSettings;

const LOGIN_SETTINGS = {
  allow_login_access_keys: false,
  allow_login_endpoint_list: true,
  allow_login_custom_endpoint: false,
  default_endpoint_url: "https://s3-default.docs.example.com",
  endpoints: [
    { id: 11, name: "Default", endpoint_url: "https://s3-default.docs.example.com", is_default: true },
    { id: 12, name: "Archive", endpoint_url: "https://s3-archive.docs.example.com", is_default: false },
  ],
  login_logo_url: null,
};

const NO_EXECUTION_CAPABILITIES = {
  can_manage_iam: false,
  sts_capable: false,
  admin_api_capable: false,
};

const DEFAULT_EXECUTION_ENDPOINT = {
  endpoint_id: 11,
  endpoint_name: "Default",
  endpoint_is_default: true,
  endpoint_provider: "ceph",
  endpoint_url: "https://s3-default.docs.example.com",
  endpoint_tags: [{ id: 962, label: "prod", color_key: "emerald", scope: "standard" }],
  destination_switching_allowed: false,
  execution_destinations: [],
  storage_endpoint_capabilities: {
    iam: true,
    sns: true,
    usage: true,
    metrics: true,
    static_website: true,
    sts: false,
    replication: true,
  },
} satisfies Pick<
  ExecutionContext,
  "endpoint_id" | "endpoint_name" | "endpoint_is_default" | "endpoint_provider" | "endpoint_url"
  | "endpoint_tags" | "destination_switching_allowed" | "execution_destinations" | "storage_endpoint_capabilities"
>;

const ACCOUNT_EXECUTION_CONTEXT: ExecutionContext = {
  ...DEFAULT_EXECUTION_ENDPOINT,
  kind: "account",
  id: "101",
  display_name: "Helios Retail",
  connection_scope: null,
  tags: [{ id: 901, label: "prod", color_key: "emerald", scope: "standard" }],
  manager_role: "account_administrator",
  portal_role: null,
  rgw_account_id: "RGW-HELIOS",
  capabilities: { ...NO_EXECUTION_CAPABILITIES, can_manage_iam: true, admin_api_capable: true },
};

function s3UserExecutionContext(id: number, name: string): ExecutionContext {
  return {
    ...DEFAULT_EXECUTION_ENDPOINT,
    kind: "s3_user",
    id: `s3u-${id}`,
    display_name: name,
    connection_scope: null,
    tags: [{ id: 961, label: "managed", color_key: "sky", scope: "standard" }],
    manager_role: null,
    portal_role: null,
    rgw_account_id: null,
    capabilities: NO_EXECUTION_CAPABILITIES,
  };
}

const SHARED_EXECUTION_CONTEXT: ExecutionContext = {
  kind: "connection",
  id: "conn-701",
  display_name: "BlueHarbor Shared Connection",
  connection_scope: "shared",
  tags: [],
  endpoint_tags: [],
  manager_role: null,
  portal_role: null,
  rgw_account_id: null,
  endpoint_id: 12,
  endpoint_name: "Archive",
  endpoint_is_default: false,
  endpoint_provider: "other",
  endpoint_url: "https://s3-archive.docs.example.com",
  destination_switching_allowed: false,
  execution_destinations: [],
  storage_endpoint_capabilities: {
    iam: false,
    sns: true,
    usage: true,
    metrics: false,
    static_website: false,
    sts: false,
    replication: false,
  },
  capabilities: NO_EXECUTION_CAPABILITIES,
};

// Documentation personas use direct grants on the fixture resources.
function executionContexts(user: User | null, workspace: string): ExecutionContext[] {
  if (!user) return [];
  const contexts: ExecutionContext[] = [];
  const account = user.account_links.find(link => link.account_id === 101);
  if (workspace === "manager" && account?.manager_role) {
    contexts.push(ACCOUNT_EXECUTION_CONTEXT);
  }
  for (const link of user.s3_user_links) {
    const identity = user.s3_user_details.find(detail => detail.id === link.s3_user_id);
    if (!identity) continue;
    if (workspace === "manager" && link.manager_access) {
      contexts.push(s3UserExecutionContext(identity.id, identity.name));
    } else if (workspace === "browser" && link.browser_mode === "personal_key") {
      contexts.push({ ...s3UserExecutionContext(identity.id, identity.name), browser_mode: link.browser_mode });
    }
  }
  const connection = user.s3_connection_details.find(detail => detail.id === 701);
  if (workspace === "manager" && connection?.manager_access) {
    contexts.push(SHARED_EXECUTION_CONTEXT);
  } else if (workspace === "browser" && connection?.browser_access) {
    contexts.push({ ...SHARED_EXECUTION_CONTEXT, browser_mode: "connection" });
  }
  return contexts;
}

function executionContextOptions(user: User | null, query: URLSearchParams) {
  const search = (query.get("search") ?? "").trim().toLowerCase();
  const excludeId = query.get("exclude_id");
  const adminOnly = query.get("manager_account_admin_only") === "true";
  const contexts = executionContexts(user, query.get("workspace") ?? "manager")
    .filter(context =>
      context.id !== excludeId &&
      (!adminOnly || context.kind !== "account" || context.manager_role === "account_administrator") &&
      (!search || [context.id, context.display_name, context.endpoint_name].some(value => value.toLowerCase().includes(search))),
    )
    .sort((left, right) => left.display_name.toLowerCase().localeCompare(right.display_name.toLowerCase()) || left.id.localeCompare(right.id));
  const page = Number(query.get("page") ?? 1);
  const page_size = Number(query.get("page_size") ?? 25);
  const items = contexts.slice((page - 1) * page_size, page * page_size).map(
    ({ kind, id, display_name, manager_role, endpoint_id, endpoint_url }) =>
      ({ kind, id, display_name, manager_role, endpoint_id, endpoint_url }),
  );
  return { items, total: contexts.length, page, page_size, has_next: page * page_size < contexts.length };
}

const MANAGER_BUCKETS = [
  {
    name: "helios-retail-logs",
    creation_date: "2026-02-28T08:00:00Z",
    owner: "RGW-HELIOS",
    owner_name: "Helios Platform",
    used_bytes: 182_554_321,
    object_count: 1284,
    tags: [
      { key: "env", value: "prod" },
      { key: "team", value: "platform" },
    ],
    features: {
      versioning: { state: "enabled", tone: "active" },
      cors: { state: "configured", tone: "active" },
      lifecycle: { state: "configured", tone: "active" },
      policy: { state: "configured", tone: "active" },
    },
  },
  {
    name: "helios-retail-backups",
    creation_date: "2026-02-27T12:00:00Z",
    owner: "RGW-HELIOS",
    owner_name: "Helios Backup",
    used_bytes: 902_122_001,
    object_count: 342,
    tags: [{ key: "env", value: "prod" }],
    features: {
      versioning: { state: "enabled", tone: "active" },
      lifecycle: { state: "configured", tone: "active" },
      cors: { state: "disabled", tone: "inactive" },
    },
  },
  {
    name: "blueharbor-curated",
    creation_date: "2026-02-20T09:30:00Z",
    owner: "RGW-BLUEHARBOR",
    owner_name: "BlueHarbor Data",
    used_bytes: 44_200_123,
    object_count: 96,
    tags: [{ key: "env", value: "staging" }],
    features: {
      versioning: { state: "disabled", tone: "inactive" },
      cors: { state: "configured", tone: "active" },
      lifecycle: { state: "not_set", tone: "inactive" },
    },
  },
];

const MANAGER_TOTAL_BYTES = MANAGER_BUCKETS.reduce((acc, item) => acc + (item.used_bytes ?? 0), 0);
const MANAGER_TOTAL_OBJECTS = MANAGER_BUCKETS.reduce((acc, item) => acc + (item.object_count ?? 0), 0);
const MANAGER_BUCKET_COUNT = MANAGER_BUCKETS.length;
const MANAGER_USAGE_STATS_AGGREGATE = {
  scope_kind: "manager_account",
  scope_id: "101",
  scope_name: "Helios Retail",
  bucket_count: MANAGER_BUCKET_COUNT,
  buckets_with_snapshot: MANAGER_BUCKET_COUNT,
  missing_bucket_count: 0,
  partial_scan_count: 0,
  object_version_count: MANAGER_TOTAL_OBJECTS + 340,
  current_version_count: MANAGER_TOTAL_OBJECTS,
  noncurrent_version_count: 340,
  delete_marker_count: 17,
  total_bytes: MANAGER_TOTAL_BYTES,
  current_bytes: Math.round(MANAGER_TOTAL_BYTES * 0.72),
  noncurrent_bytes: MANAGER_TOTAL_BYTES - Math.round(MANAGER_TOTAL_BYTES * 0.72),
  data_type_distribution: [
    { key: "logs", label: "Logs", count: 1_120, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.42), ratio_count: 0.54, ratio_bytes: 0.42 },
    { key: "backup", label: "Backups", count: 760, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.38), ratio_count: 0.37, ratio_bytes: 0.38 },
    { key: "json", label: "JSON", count: 182, bytes: MANAGER_TOTAL_BYTES - Math.round(MANAGER_TOTAL_BYTES * 0.42) - Math.round(MANAGER_TOTAL_BYTES * 0.38), ratio_count: 0.09, ratio_bytes: 0.20 },
  ],
  storage_class_distribution: [
    { key: "STANDARD", label: "STANDARD", count: 1_560, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.74), ratio_count: 0.76, ratio_bytes: 0.74 },
    { key: "STANDARD_IA", label: "STANDARD_IA", count: 502, bytes: MANAGER_TOTAL_BYTES - Math.round(MANAGER_TOTAL_BYTES * 0.74), ratio_count: 0.24, ratio_bytes: 0.26 },
  ],
  size_distribution: [
    { key: "small", label: "< 1 MiB", count: 1_284, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.18), ratio_count: 0.62, ratio_bytes: 0.18 },
    { key: "medium", label: "1-128 MiB", count: 646, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.47), ratio_count: 0.31, ratio_bytes: 0.47 },
    { key: "large", label: "> 128 MiB", count: 132, bytes: MANAGER_TOTAL_BYTES - Math.round(MANAGER_TOTAL_BYTES * 0.18) - Math.round(MANAGER_TOTAL_BYTES * 0.47), ratio_count: 0.07, ratio_bytes: 0.35 },
  ],
  age_distribution: [
    { key: "recent", label: "< 7 days", count: 512, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.22), ratio_count: 0.25, ratio_bytes: 0.22 },
    { key: "month", label: "7-30 days", count: 1_106, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.51), ratio_count: 0.54, ratio_bytes: 0.51 },
    { key: "older", label: "> 30 days", count: 444, bytes: MANAGER_TOTAL_BYTES - Math.round(MANAGER_TOTAL_BYTES * 0.22) - Math.round(MANAGER_TOTAL_BYTES * 0.51), ratio_count: 0.21, ratio_bytes: 0.27 },
  ],
  current_vs_noncurrent: [
    { key: "current", label: "Current", count: MANAGER_TOTAL_OBJECTS, bytes: Math.round(MANAGER_TOTAL_BYTES * 0.72), ratio_count: 0.84, ratio_bytes: 0.72 },
    { key: "noncurrent", label: "Non-current", count: 340, bytes: MANAGER_TOTAL_BYTES - Math.round(MANAGER_TOTAL_BYTES * 0.72), ratio_count: 0.16, ratio_bytes: 0.28 },
  ],
  warnings: [],
  oldest_snapshot_at: "2026-03-08T08:45:00Z",
  newest_snapshot_at: NOW,
};

function managerTrafficPayload(window: string) {
  const seriesByWindow = {
    month: [
      { timestamp: "2026-02-08T00:00:00Z", bytes_in: Math.round(120 * GB), bytes_out: Math.round(100 * GB), ops: 420_000, success_ops: 418_000 },
      { timestamp: "2026-03-08T00:00:00Z", bytes_in: Math.round(180 * GB), bytes_out: Math.round(130 * GB), ops: 520_000, success_ops: 519_000 },
    ],
    week: [
      { timestamp: "2026-03-02T00:00:00Z", bytes_in: Math.round(42 * GB), bytes_out: Math.round(19 * GB), ops: 98_000, success_ops: 97_500 },
      { timestamp: "2026-03-08T00:00:00Z", bytes_in: Math.round(58 * GB), bytes_out: Math.round(22 * GB), ops: 120_000, success_ops: 119_000 },
    ],
    day: [
      { timestamp: "2026-03-08T06:00:00Z", bytes_in: Math.round(5 * GB), bytes_out: Math.round(2 * GB), ops: 12_000, success_ops: 11_980 },
      { timestamp: "2026-03-08T09:00:00Z", bytes_in: Math.round(6 * GB), bytes_out: Math.round(3 * GB), ops: 15_000, success_ops: 14_950 },
    ],
  } as const;
  const selected = seriesByWindow[(window in seriesByWindow ? window : "day") as keyof typeof seriesByWindow];
  const bytesIn = selected.reduce((acc, item) => acc + item.bytes_in, 0);
  const bytesOut = selected.reduce((acc, item) => acc + item.bytes_out, 0);
  const ops = selected.reduce((acc, item) => acc + item.ops, 0);
  const successOps = selected.reduce((acc, item) => acc + item.success_ops, 0);
  return {
    window,
    start: selected[0].timestamp,
    end: NOW,
    resolution: window === "day" ? "hour" : "daily",
    bucket_filter: null,
    data_points: selected.length,
    series: selected,
    totals: { bytes_in: bytesIn, bytes_out: bytesOut, ops, success_ops: successOps, success_rate: successOps / ops },
    bucket_rankings: [
      { bucket: "helios-retail-backups", bytes_total: Math.round(120 * GB), bytes_in: Math.round(72 * GB), bytes_out: Math.round(48 * GB), ops: 280_000, success_ops: 279_000, success_ratio: 0.996 },
      { bucket: "helios-retail-logs", bytes_total: Math.round(80 * GB), bytes_in: Math.round(46 * GB), bytes_out: Math.round(34 * GB), ops: 210_000, success_ops: 209_000, success_ratio: 0.995 },
    ],
    user_rankings: [
      { user: "helios-admin", bytes_total: bytesIn + bytesOut, bytes_in: bytesIn, bytes_out: bytesOut, ops, success_ops: successOps, success_ratio: successOps / ops },
    ],
    request_breakdown: [{ group: "GetObject", bytes_in: 0, bytes_out: bytesOut, ops: Math.round(ops * 0.55) }],
    category_breakdown: [{ category: "write", bytes_in: bytesIn, bytes_out: 0, ops: Math.round(ops * 0.45) }],
  };
}

const ADMIN_STORAGE_STATS = {
  total_accounts: ADMIN_ACCOUNTS.length,
  total_users: ADMIN_UI_USERS.length,
  total_admins: 2,
  total_s3_users: 3,
  total_buckets: MANAGER_BUCKET_COUNT,
  generated_at: NOW,
  storage_totals: {
    used_bytes: MANAGER_TOTAL_BYTES,
    object_count: MANAGER_TOTAL_OBJECTS,
    bucket_count: MANAGER_BUCKET_COUNT,
    accounts_with_usage: 2,
  },
  account_usage: [
    {
      account_id: "101",
      account_name: "Helios Retail",
      used_bytes: MANAGER_TOTAL_BYTES,
      object_count: MANAGER_TOTAL_OBJECTS,
      bucket_count: MANAGER_BUCKET_COUNT,
    },
  ],
  s3_user_usage: [
    {
      user_id: 901,
      user_name: "helios-admin",
      rgw_user_uid: "helios-admin",
      used_bytes: Math.round(620 * GB),
      object_count: 4_200,
      bucket_count: 2,
    },
  ],
};

const ADMIN_AUDIT_LOGS = {
  logs: [
    {
      id: 1003,
      created_at: "2026-03-08T08:50:00Z",
      user_email: "platform.admin@example.com",
      user_role: "ui_admin",
      scope: "admin",
      action: "storage_endpoint.update",
      entity_type: "endpoint",
      entity_id: "Default",
      account_id: null,
      account_name: null,
      status: "success",
      message: "Endpoint health settings updated.",
      metadata: {},
    },
    {
      id: 1002,
      created_at: "2026-03-08T08:20:00Z",
      user_email: "admin.docs@example.com",
      user_role: "ui_superadmin",
      scope: "admin",
      action: "account.link_user",
      entity_type: "account",
      entity_id: "Helios Retail",
      account_id: 101,
      account_name: "Helios Retail",
      status: "success",
      message: "Portal manager linked.",
      metadata: {},
    },
    {
      id: 1001,
      created_at: "2026-03-08T07:55:00Z",
      user_email: "storage.user@example.com",
      user_role: "ui_user",
      scope: "browser",
      action: "bucket.list_objects",
      entity_type: "bucket",
      entity_id: "helios-retail-logs",
      account_id: 101,
      account_name: "Helios Retail",
      status: "success",
      message: "Objects listed.",
      metadata: {},
    },
  ],
  next_cursor: null,
};

const IAM_USERS = [
  { name: "analytics-reader", arn: "arn:aws:iam::111111111111:user/analytics-reader", groups: ["analytics"], policies: ["ReadOnlyAccess"] },
  { name: "backup-operator", arn: "arn:aws:iam::111111111111:user/backup-operator", groups: ["ops"], policies: ["AmazonS3FullAccess"] },
];

const IAM_GROUPS = [
  { name: "analytics", arn: "arn:aws:iam::111111111111:group/analytics", policies: ["ReadOnlyAccess"] },
  { name: "ops", arn: "arn:aws:iam::111111111111:group/ops", policies: ["AmazonS3FullAccess"] },
];

const IAM_POLICIES = [
  { name: "ReadOnlyAccess", arn: "arn:aws:iam::aws:policy/ReadOnlyAccess", path: "/", default_version_id: "v1" },
  { name: "AmazonS3FullAccess", arn: "arn:aws:iam::aws:policy/AmazonS3FullAccess", path: "/", default_version_id: "v1" },
];

const TOPICS = [
  {
    name: "object-events",
    arn: "arn:aws:sns:us-east-1:111111111111:object-events",
    owner: "111111111111",
    configuration: { "verify-ssl": "true" },
  },
  {
    name: "cost-alerts",
    arn: "arn:aws:sns:us-east-1:111111111111:cost-alerts",
    owner: "111111111111",
    configuration: { "delivery-policy": "default" },
  },
];

const MANAGER_MIGRATIONS = [
  {
    id: 31,
    source_context_id: "101",
    target_context_id: "conn-701",
    status: "running",
    precheck_checked_at: NOW,
    preparation_status: "ready",
    preparation_completed_items: 4,
    maintenance_status: "idle",
    total_items: 4,
    completed_items: 2,
    failed_items: 0,
    canceled_items: 0,
    awaiting_items: 0,
    updated_at: NOW,
  },
  {
    id: 32,
    source_context_id: "101",
    target_context_id: "conn-701",
    status: "completed_with_errors",
    precheck_checked_at: NOW,
    preparation_status: "ready",
    preparation_completed_items: 2,
    maintenance_status: "idle",
    total_items: 2,
    completed_items: 1,
    failed_items: 1,
    canceled_items: 0,
    awaiting_items: 0,
    updated_at: NOW,
  },
] satisfies BucketMigrationListItem[];

const PORTAL_ACCOUNTS = [
  {
    id: 101,
    name: "Helios Retail",
    rgw_account_id: "RGW-HELIOS",
    portal_role: "portal_manager",
    storage_endpoint_name: "Default",
    storage_endpoint_url: "https://s3-default.docs.example.com",
    storage_endpoint_is_default: true,
    storage_endpoint_capabilities: {
      iam: true,
      sns: true,
      usage: true,
      metrics: true,
      static_website: true,
      sts: false,
      replication: true,
    },
  },
];

const PORTAL_STATE = {
  account_id: 101,
  iam_provisioned: true,
  iam_user: {
    iam_user_id: "AIDAEXAMPLEPORTAL",
    iam_username: "portal-user-helios",
    arn: "arn:aws:iam::111111111111:user/portal-user-helios",
    created_at: NOW,
  },
  access_keys: [
    {
      access_key_id: "AKIAHELIOSPORTALROOT",
      status: "Active",
      created_at: NOW,
      is_active: true,
      is_portal: true,
      deletable: false,
    },
    {
      access_key_id: "AKIAHELIOSPORTAL001",
      status: "Active",
      created_at: NOW,
      is_active: true,
      is_portal: false,
      deletable: true,
    },
  ],
  buckets: MANAGER_BUCKETS,
  total_buckets: MANAGER_BUCKETS.length,
  max_buckets: 12,
  s3_endpoint: "https://s3-default.docs.example.com",
  used_bytes: Math.round(8.32 * TB),
  used_objects: 17_100_000,
  quota_max_size_bytes: 20 * TB,
  quota_max_objects: 30_000_000,
  portal_role: "portal_user",
  can_manage_buckets: true,
  can_create_private_storage_spaces: true,
  can_create_team_storage_spaces: false,
  allow_named_bucket_create: false,
  can_manage_access_keys: true,
  max_access_keys: 2,
  can_manage_portal_users: false,
};

const PORTAL_PROJECT_SETTINGS = {
  effective: {
    allow_private_storage_space_create: true,
    allow_portal_named_bucket_create: false,
    allow_portal_user_access_key_create: true,
    server_access_logging_enabled: true,
    server_access_log_retention_days: 30,
    storage_space_version_cleanup_enabled: true,
    max_portal_user_access_keys: 2,
    bucket_defaults: {
      versioning: true,
      enable_lifecycle: true,
      noncurrent_version_expiration_days: 90,
      enable_cors: false,
      cors_allowed_origins: ["https://portal.docs.example.com"],
    },
  },
  feature_states: {},
  project_override: {},
  delegated_to_portal_managers: false,
  portal_collaborator_role_management_delegated: false,
  portal_collaborator_addition_delegated: false,
  can_update: false,
};

const PORTAL_ACCESS_KEYS_STATE = {
  iam_user: PORTAL_STATE.iam_user,
  s3_endpoint: PORTAL_STATE.s3_endpoint,
  can_manage_access_keys: PORTAL_STATE.can_manage_access_keys,
  max_access_keys: PORTAL_STATE.max_access_keys,
  access_keys: PORTAL_STATE.access_keys,
};

const PORTAL_COLLABORATORS = {
  summary: {
    collaborator_count: 4,
    external_access_key_count: 2,
    trend: {
      window: "month",
      label: "last 30 days",
      period_start: "2026-02-08",
      collaborator_count: 3,
    },
  },
  collaborators: [
    {
      user_id: 3,
      email: "storage.user@example.com",
      display_name: "Storage User",
      account_role: "portal_user",
      access_source: "direct",
      member_since: "2026-01-12T10:00:00Z",
    },
    {
      user_id: 4,
      email: "alice@example.com",
      display_name: "Alice Martin",
      account_role: "portal_user",
      access_source: "direct",
      member_since: "2026-01-20T10:00:00Z",
    },
    {
      user_id: 5,
      email: "bob@example.com",
      display_name: "Bob Dubois",
      account_role: "portal_user",
      access_source: "group",
      member_since: "2026-02-01T10:00:00Z",
    },
    {
      user_id: 6,
      email: "chen@example.com",
      display_name: "Chen Wei",
      account_role: "portal_manager",
      access_source: "direct_and_group",
      member_since: "2026-03-01T10:00:00Z",
    },
  ],
};

const PORTAL_TRAFFIC = {
  window: "day",
  start: "2026-03-08T00:00:00Z",
  end: NOW,
  resolution: "hour",
  bucket_filter: null,
  data_points: 5,
  series: [
    { timestamp: "2026-05-01T00:00:00Z", bytes_in: Math.round(540 * GB), bytes_out: Math.round(260 * GB), ops: 1_800_000, success_ops: 1_790_000 },
    { timestamp: "2026-05-07T00:00:00Z", bytes_in: Math.round(710 * GB), bytes_out: Math.round(340 * GB), ops: 2_100_000, success_ops: 2_080_000 },
    { timestamp: "2026-05-14T00:00:00Z", bytes_in: Math.round(880 * GB), bytes_out: Math.round(430 * GB), ops: 2_400_000, success_ops: 2_380_000 },
    { timestamp: "2026-05-21T00:00:00Z", bytes_in: Math.round(1.0 * TB), bytes_out: Math.round(520 * GB), ops: 2_800_000, success_ops: 2_780_000 },
    { timestamp: "2026-05-28T00:00:00Z", bytes_in: Math.round(1.1 * TB), bytes_out: Math.round(550 * GB), ops: 3_500_000, success_ops: 3_470_000 },
  ],
  totals: { bytes_in: Math.round(4.2 * TB), bytes_out: Math.round(2.1 * TB), ops: 12_600_000, success_ops: 12_500_000, success_rate: 0.992 },
  bucket_rankings: [
    { bucket: "genomics-2026", bytes_total: Math.round(3.0 * TB), bytes_in: Math.round(2.0 * TB), bytes_out: Math.round(1.0 * TB), ops: 7_200_000, success_ops: 7_160_000, success_ratio: 0.994 },
    { bucket: "photos", bytes_total: Math.round(2.1 * TB), bytes_in: Math.round(1.4 * TB), bytes_out: Math.round(700 * GB), ops: 3_400_000, success_ops: 3_360_000, success_ratio: 0.988 },
  ],
  user_rankings: [
    { user: "RGW-HELIOS", bytes_total: Math.round(6.3 * TB), bytes_in: Math.round(4.2 * TB), bytes_out: Math.round(2.1 * TB), ops: 12_600_000, success_ops: 12_500_000, success_ratio: 0.992 },
  ],
  request_breakdown: [{ group: "GetObject", bytes_in: 0, bytes_out: Math.round(2.1 * TB), ops: 8_400_000 }],
  category_breakdown: [{ category: "read", bytes_in: 0, bytes_out: Math.round(2.1 * TB), ops: 8_400_000 }],
};

const PORTAL_STORAGE_SPACES = [
  {
    id: "genomics-2026",
    name: "genomics-2026",
    role: "Owner",
    status: "Active",
    region: "eu-west-1",
    created_at: "2024-03-12T10:00:00Z",
    used_bytes: Math.round(3.42 * TB),
    object_count: 12_800_000,
    quota_max_size_bytes: 10 * TB,
    quota_max_objects: 30_000_000,
    internal_bucket_name: "rgw-portal-genomics-2026",
    description: "Genomics sequencing workspace",
  },
  {
    id: "photos",
    name: "photos",
    role: "Viewer",
    status: "Shared",
    region: "eu-west-3",
    created_at: "2023-05-10T10:00:00Z",
    used_bytes: Math.round(3.2 * TB),
    object_count: 2_800_000,
    quota_max_size_bytes: 8 * TB,
    quota_max_objects: 10_000_000,
    internal_bucket_name: "rgw-portal-photos",
    description: "Shared media storage",
  },
  {
    id: "datasets",
    name: "datasets",
    role: "Editor",
    status: "Active",
    region: "eu-west-1",
    created_at: "2023-03-16T10:00:00Z",
    used_bytes: Math.round(1.7 * TB),
    object_count: 1_500_000,
    quota_max_size_bytes: 5 * TB,
    quota_max_objects: 5_000_000,
    internal_bucket_name: "rgw-portal-datasets",
    description: "Curated analytics datasets",
  },
];

const PORTAL_BROWSER_BUCKETS = PORTAL_STORAGE_SPACES.map((space) => ({
  name: space.internal_bucket_name,
  creation_date: space.created_at,
  display_name: space.name,
  workspace_label: "Storage Space",
  used_bytes: space.used_bytes,
  object_count: space.object_count,
  quota_max_size_bytes: space.quota_max_size_bytes,
  quota_max_objects: space.quota_max_objects,
  status: space.status,
  role: space.role,
  internal_bucket_name: space.internal_bucket_name,
}));

const PORTAL_BROWSER_USAGE_SUMMARY = {
  available: true,
  source: "portal",
  label: "Storage Spaces",
  used_bytes: PORTAL_STORAGE_SPACES.reduce((acc, space) => acc + space.used_bytes, 0),
  object_count: PORTAL_STORAGE_SPACES.reduce((acc, space) => acc + space.object_count, 0),
  quota_max_size_bytes: PORTAL_STORAGE_SPACES.reduce((acc, space) => acc + space.quota_max_size_bytes, 0),
  quota_max_objects: PORTAL_STORAGE_SPACES.reduce((acc, space) => acc + space.quota_max_objects, 0),
};

const PORTAL_USAGE_STATS_AGGREGATE = {
  ...MANAGER_USAGE_STATS_AGGREGATE,
  scope_kind: "portal_account",
  scope_id: "101",
  scope_name: "Helios Retail",
  bucket_count: PORTAL_STORAGE_SPACES.length,
  buckets_with_snapshot: PORTAL_STORAGE_SPACES.length,
  total_bytes: PORTAL_STATE.used_bytes,
  current_bytes: Math.round(PORTAL_STATE.used_bytes * 0.84),
  noncurrent_bytes: PORTAL_STATE.used_bytes - Math.round(PORTAL_STATE.used_bytes * 0.84),
  object_version_count: PORTAL_STATE.used_objects + 120_000,
  current_version_count: PORTAL_STATE.used_objects,
  noncurrent_version_count: 120_000,
  delete_marker_count: 8,
  newest_snapshot_at: NOW,
};

const PORTAL_STORAGE_SPACE_USAGE_STATS = {
  snapshot: {
    scan_mode: "versions",
    version_listing_available: true,
    object_version_count: 12_920_000,
    current_version_count: 12_800_000,
    noncurrent_version_count: 120_000,
    delete_marker_count: 8,
    total_bytes: Math.round(3.42 * TB),
    current_bytes: Math.round(2.96 * TB),
    noncurrent_bytes: Math.round(0.46 * TB),
    data_type_distribution: MANAGER_USAGE_STATS_AGGREGATE.data_type_distribution,
    storage_class_distribution: MANAGER_USAGE_STATS_AGGREGATE.storage_class_distribution,
    size_distribution: MANAGER_USAGE_STATS_AGGREGATE.size_distribution,
    age_distribution: MANAGER_USAGE_STATS_AGGREGATE.age_distribution,
    current_vs_noncurrent: [
      { key: "current", label: "Current versions", count: 12_800_000, bytes: Math.round(2.96 * TB), ratio_count: 0.991, ratio_bytes: 0.865 },
      { key: "noncurrent", label: "Older versions", count: 120_000, bytes: Math.round(0.46 * TB), ratio_count: 0.009, ratio_bytes: 0.135 },
    ],
    calculated_at: NOW,
  },
};

const PORTAL_ACTIVITY = [
  {
    id: 1,
    created_at: NOW,
    actor: "Alice",
    action: "Created storage space",
    target: "genomics-2026",
    storage_space_id: "genomics-2026",
    storage_space_name: "genomics-2026",
    ip_address: "192.168.1.10",
    status: "success",
  },
  {
    id: 2,
    created_at: "2026-03-08T08:42:00Z",
    actor: "Bob",
    action: "Shared",
    target: "photos",
    storage_space_id: "photos",
    storage_space_name: "photos",
    ip_address: "192.168.1.23",
    status: "success",
  },
  {
    id: 3,
    created_at: "2026-03-08T08:15:00Z",
    actor: "Laurent",
    action: "Updated settings",
    target: "genomics-2026",
    storage_space_id: "genomics-2026",
    storage_space_name: "genomics-2026",
    ip_address: "192.168.1.10",
    status: "success",
  },
];

const PORTAL_ALERTS = [
  {
    id: "quota-genomics",
    tone: "warning",
    title: "Quota is getting close",
    description: "genomics-2026 is above one third of its allocated storage.",
    severity_label: "Warning",
    storage_space_id: "genomics-2026",
    created_at: NOW,
  },
  {
    id: "expiring-public-link",
    tone: "info",
    title: "Shared link expiring",
    description: "A review link expires in 2 days.",
    severity_label: "Info",
    storage_space_id: "photos",
    created_at: NOW,
  },
];

const PORTAL_REQUESTS = [
  {
    id: 701,
    account_id: 101,
    account_name: "Helios Retail",
    request_type: "portal_user_access",
    status: "pending",
    payload: {
      target_name: "Maya Chen",
      target_email: "maya.chen@example.org",
    },
    requester_user_id: 3,
    requester_email: "storage.user@example.com",
    decided_by_email: null,
    decided_at: null,
    created_at: "2026-03-08T08:30:00Z",
    updated_at: "2026-03-08T08:30:00Z",
    messages: [],
  },
  {
    id: 702,
    account_id: 101,
    account_name: "Helios Retail",
    request_type: "account_quota_change",
    status: "approved",
    payload: {
      direction: "increase",
      target_quota_bytes: 25 * 1024 ** 4,
      target_quota_unit: "TiB",
      reason: "New analysis campaign",
    },
    requester_user_id: 3,
    requester_email: "storage.user@example.com",
    decided_by_email: "platform.admin@example.com",
    decided_at: "2026-03-08T09:00:00Z",
    created_at: "2026-03-07T15:15:00Z",
    updated_at: "2026-03-08T09:00:00Z",
    messages: [
      {
        id: 1,
        author_email: "platform.admin@example.com",
        message: "Approved for the March campaign.",
        created_at: "2026-03-08T09:00:00Z",
      },
    ],
  },
  {
    id: 703,
    account_id: 101,
    account_name: "Helios Retail",
    request_type: "portal_user_removal",
    status: "pending",
    payload: {
      target_name: "Old Collaborator",
      target_email: "old.collaborator@example.org",
      reason: "The person left the project.",
    },
    requester_user_id: 3,
    requester_email: "storage.user@example.com",
    decided_by_email: null,
    decided_at: null,
    created_at: "2026-03-08T09:15:00Z",
    updated_at: "2026-03-08T09:15:00Z",
    messages: [],
  },
];

const PORTAL_OBJECTS_BY_SPACE: Record<string, { prefixes: string[]; objects: Array<Record<string, unknown>> }> = {
  "genomics-2026": {
    prefixes: [
      "raw-data/",
      "raw-data/2024/",
      "raw-data/2024/03/",
      "raw-data/2024/03/01-fastq/",
      "raw-data/2024/03/02-aligned/",
      "raw-data/2024/03/03-variants/",
      "reports/",
    ],
    objects: [
      {
        key: "raw-data/2024/03/sample_001.fastq.gz",
        name: "sample_001.fastq.gz",
        size: Math.round(2.4 * GB),
        last_modified: "2024-03-12T10:15:43Z",
      },
      {
        key: "raw-data/2024/03/sample_002.fastq.gz",
        name: "sample_002.fastq.gz",
        size: Math.round(2.5 * GB),
        last_modified: "2024-03-12T10:17:00Z",
      },
      {
        key: "raw-data/2024/03/sample_003.fastq.gz",
        name: "sample_003.fastq.gz",
        size: Math.round(2.4 * GB),
        last_modified: "2024-03-12T10:18:00Z",
      },
      {
        key: "raw-data/2024/03/README.txt",
        name: "README.txt",
        size: Math.round(2.1 * 1024),
        last_modified: "2024-03-12T10:20:00Z",
      },
      {
        key: "reports/q1-summary.pdf",
        name: "q1-summary.pdf",
        size: Math.round(4.8 * MB),
        last_modified: "2024-03-15T09:00:00Z",
      },
    ],
  },
  photos: {
    prefixes: ["2024/", "shared/"],
    objects: [
      {
        key: "2024/image_001.jpg",
        name: "image_001.jpg",
        size: Math.round(4.2 * MB),
        last_modified: "2024-06-10T10:21:00Z",
      },
    ],
  },
  datasets: {
    prefixes: ["exports/"],
    objects: [
      {
        key: "exports/clinical-export.csv",
        name: "clinical-export.csv",
        size: 180 * MB,
        last_modified: NOW,
      },
    ],
  },
};

const PORTAL_COST_ME = {
  month: "2026-05",
  subject_type: "account",
  subject_id: 101,
  name: "Helios Retail",
  rgw_identifier: "RGW-HELIOS",
  daily: [
    { day: "2026-05-01", storage_bytes: Math.round(7.6 * TB), bytes_in: 340 * GB, bytes_out: 180 * GB, ops_total: 1_800_000 },
    { day: "2026-05-07", storage_bytes: Math.round(7.8 * TB), bytes_in: 390 * GB, bytes_out: 210 * GB, ops_total: 2_100_000 },
    { day: "2026-05-14", storage_bytes: Math.round(8.0 * TB), bytes_in: 420 * GB, bytes_out: 260 * GB, ops_total: 2_400_000 },
    { day: "2026-05-21", storage_bytes: Math.round(8.15 * TB), bytes_in: 510 * GB, bytes_out: 290 * GB, ops_total: 2_800_000 },
    { day: "2026-05-28", storage_bytes: Math.round(8.32 * TB), bytes_in: 640 * GB, bytes_out: 340 * GB, ops_total: 3_500_000 },
  ],
  usage: {
    bytes_in: Math.round(4.2 * TB),
    bytes_out: Math.round(2.1 * TB),
    ops_total: 12_600_000,
    ops_breakdown: { GetObject: 8_400_000, PutObject: 2_100_000, ListBucket: 2_100_000 },
  },
  storage: {
    avg_bytes: Math.round(8.1 * TB),
    avg_gb_month: 8_294,
    total_objects: 17_100_000,
  },
  coverage: {
    days_collected: 28,
    days_in_month: 31,
    coverage_ratio: 0.9,
  },
  cost: {
    currency: "EUR",
    storage_cost: 184.32,
    egress_cost: 42.18,
    ingress_cost: 0,
    requests_cost: 8.72,
    total_cost: 235.22,
    pricing_source: "global",
  },
};

const WORKSPACE_HEALTH = {
  generated_at: NOW,
  incident_highlight_minutes: 720,
  endpoint_count: 2,
  up_count: 1,
  degraded_count: 1,
  down_count: 0,
  unknown_count: 0,
  endpoints: [
    {
      endpoint_id: 11,
      name: "Default",
      endpoint_url: "https://s3-default.docs.example.com",
      status: "up",
      checked_at: NOW,
      latency_ms: 86,
      check_mode: "http",
      check_target_url: "https://s3-default.docs.example.com",
    },
    {
      endpoint_id: 12,
      name: "Archive",
      endpoint_url: "https://s3-archive.docs.example.com",
      status: "degraded",
      checked_at: NOW,
      latency_ms: 420,
      check_mode: "http",
      check_target_url: "https://s3-archive.docs.example.com",
    },
  ],
  incidents: [
    {
      endpoint_id: 12,
      endpoint_name: "Archive",
      endpoint_url: "https://s3-archive.docs.example.com",
      status: "degraded",
      start: NOW,
      end: null,
      duration_minutes: 18,
      check_mode: "http",
      ongoing: true,
      recent: true,
    },
  ],
};

const HEALTH_SUMMARY = {
  generated_at: NOW,
  endpoints: [
    {
      endpoint_id: 11,
      name: "Default",
      endpoint_url: "https://s3-default.docs.example.com",
      status: "up",
      checked_at: NOW,
      latency_ms: 82,
      http_status: 200,
      check_mode: "http",
      check_target_url: "https://s3-default.docs.example.com",
      error_message: null,
    },
    {
      endpoint_id: 12,
      name: "Archive",
      endpoint_url: "https://s3-archive.docs.example.com",
      status: "degraded",
      checked_at: NOW,
      latency_ms: 390,
      http_status: 200,
      check_mode: "http",
      check_target_url: "https://s3-archive.docs.example.com",
      error_message: "High latency",
    },
  ],
};

const HEALTH_OVERVIEW = {
  generated_at: NOW,
  window: "week",
  start: "2026-03-01T09:00:00Z",
  end: NOW,
  endpoints: [
    {
      endpoint_id: 11,
      name: "Default",
      endpoint_url: "https://s3-default.docs.example.com",
      status: "up",
      checked_at: NOW,
      latency_ms: 82,
      check_mode: "http",
      check_target_url: "https://s3-default.docs.example.com",
      availability_pct: 99.7,
      baseline_latency_ms: 80,
      timeline: [
        { timestamp: "2026-03-07T09:00:00Z", status: "up", latency_ms: 84 },
        { timestamp: NOW, status: "up", latency_ms: 82 },
      ],
    },
    {
      endpoint_id: 12,
      name: "Archive",
      endpoint_url: "https://s3-archive.docs.example.com",
      status: "degraded",
      checked_at: NOW,
      latency_ms: 390,
      check_mode: "http",
      check_target_url: "https://s3-archive.docs.example.com",
      availability_pct: 94.4,
      baseline_latency_ms: 210,
      timeline: [
        { timestamp: "2026-03-07T09:00:00Z", status: "up", latency_ms: 205 },
        { timestamp: NOW, status: "degraded", latency_ms: 390, reason: "High latency" },
      ],
    },
  ],
};

const BROWSER_SETTINGS = {
  allow_direct_uploads: true,
  allow_sts_uploads: true,
  allow_proxy_transfers: true,
  direct_upload_parallelism: 5,
  proxy_upload_parallelism: 3,
  direct_download_parallelism: 5,
  proxy_download_parallelism: 3,
  other_operations_parallelism: 3,
  streaming_zip_threshold_mb: 200,
};

const BROWSER_BUCKETS = [
  { name: "genomics-2026", creation_date: "2024-03-12T10:00:00Z" },
  { name: "photos", creation_date: "2023-05-10T10:00:00Z" },
  { name: "datasets", creation_date: "2023-03-16T10:00:00Z" },
  { name: "helios-retail-logs", creation_date: "2026-02-28T08:00:00Z" },
  { name: "helios-retail-backups", creation_date: "2026-02-27T12:00:00Z" },
  { name: "blueharbor-curated", creation_date: "2026-02-20T09:30:00Z" },
];

function isPortalBrowserRequest(url: URL): boolean {
  return url.searchParams.get("account_id") === "101";
}

function browserBucketMatchesSearch(
  bucket: {
    name: string;
    display_name?: string | null;
    workspace_label?: string | null;
    internal_bucket_name?: string | null;
  },
  search: string,
): boolean {
  if (!search) return true;
  const haystack = [
    bucket.name,
    bucket.display_name,
    bucket.workspace_label,
    bucket.internal_bucket_name,
  ]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  return haystack.includes(search);
}

function browserBucketsForRequest(url: URL) {
  const search = (url.searchParams.get("search") ?? "").trim().toLowerCase();
  return (isPortalBrowserRequest(url) ? PORTAL_BROWSER_BUCKETS : BROWSER_BUCKETS).filter((bucket) =>
    browserBucketMatchesSearch(bucket, search),
  );
}

function browserFixtureBucketName(bucketName: string): string {
  return PORTAL_STORAGE_SPACES.find((space) => space.internal_bucket_name === bucketName)?.id ?? bucketName;
}

const BROWSER_OBJECTS_BY_BUCKET: Record<string, { prefixes: string[]; objects: Array<Record<string, unknown>> }> = {
  "genomics-2026": {
    prefixes: [
      "raw-data/",
      "raw-data/2024/",
      "raw-data/2024/03/",
      "raw-data/2024/03/01-fastq/",
      "raw-data/2024/03/02-aligned/",
      "raw-data/2024/03/03-variants/",
      "reports/",
    ],
    objects: [
      {
        key: "raw-data/2024/03/sample_001.fastq.gz",
        size: Math.round(2.4 * GB),
        last_modified: "2024-03-12T10:15:43Z",
        etag: "\"portal-sample-001\"",
        storage_class: "STANDARD",
      },
      {
        key: "raw-data/2024/03/sample_002.fastq.gz",
        size: Math.round(2.5 * GB),
        last_modified: "2024-03-12T10:17:00Z",
        etag: "\"portal-sample-002\"",
        storage_class: "STANDARD",
      },
      {
        key: "raw-data/2024/03/README.txt",
        size: Math.round(2.1 * 1024),
        last_modified: "2024-03-12T10:20:00Z",
        etag: "\"portal-readme\"",
        storage_class: "STANDARD",
      },
      {
        key: "reports/q1-analysis.pdf",
        size: Math.round(28 * MB),
        last_modified: "2024-04-02T14:30:00Z",
        etag: "\"portal-report\"",
        storage_class: "STANDARD",
      },
    ],
  },
  photos: {
    prefixes: ["events/"],
    objects: [
      {
        key: "events/team-offsite.jpg",
        size: Math.round(8 * MB),
        last_modified: "2024-02-11T12:30:00Z",
        etag: "\"portal-photo\"",
        storage_class: "STANDARD",
      },
    ],
  },
  datasets: {
    prefixes: ["exports/"],
    objects: [
      {
        key: "exports/dataset.csv",
        size: Math.round(18 * MB),
        last_modified: "2024-01-18T09:00:00Z",
        etag: "\"portal-dataset\"",
        storage_class: "STANDARD",
      },
    ],
  },
  "helios-retail-logs": {
    prefixes: ["daily/", "monthly/"],
    objects: [
      {
        key: "daily/report-2026-03-08.json",
        size: 84_251,
        last_modified: NOW,
        etag: "\"3d4f1a\"",
        storage_class: "STANDARD",
      },
      {
        key: "daily/errors-2026-03-08.log",
        size: 12_520,
        last_modified: NOW,
        etag: "\"7ff129\"",
        storage_class: "STANDARD",
      },
      {
        key: "monthly/summary-2026-02.csv",
        size: 4_932,
        last_modified: NOW,
        etag: "\"8ddba1\"",
        storage_class: "STANDARD_IA",
      },
    ],
  },
  "helios-retail-backups": {
    prefixes: ["snapshots/"],
    objects: [
      {
        key: "snapshots/backup-2026-03-08.tar.gz",
        size: 1024 * 1024 * 380,
        last_modified: NOW,
        etag: "\"backup-001\"",
        storage_class: "STANDARD",
      },
    ],
  },
};

function normalizeBrowserPrefix(value: string | null): string {
  if (!value) return "";
  return value.endsWith("/") ? value : `${value}/`;
}

function listBrowserObjectsForPrefix(
  value: { prefixes: string[]; objects: Array<Record<string, unknown>> },
  rawPrefix: string | null,
) {
  const prefix = normalizeBrowserPrefix(rawPrefix);
  if (!prefix) {
    return {
      prefixes: value.prefixes,
      objects: value.objects,
    };
  }

  const childPrefixes = new Set<string>();
  const objects = value.objects.filter((item) => {
    const key = typeof item.key === "string" ? item.key : "";
    if (!key.startsWith(prefix)) return false;
    const relative = key.slice(prefix.length);
    if (!relative) return false;
    if (relative.includes("/")) {
      const [segment] = relative.split("/");
      if (segment) {
        childPrefixes.add(`${prefix}${segment}/`);
      }
      return false;
    }
    return true;
  });

  const prefixes = value.prefixes
    .filter((candidate) => candidate.startsWith(prefix) && candidate !== prefix)
    .filter((candidate) => {
      const relative = candidate.slice(prefix.length).replace(/\/$/, "");
      return Boolean(relative) && !relative.includes("/");
    });

  childPrefixes.forEach((candidate) => prefixes.push(candidate));

  return {
    prefixes: Array.from(new Set(prefixes)).sort(),
    objects,
  };
}

const CEPH_ENDPOINTS = [
  {
    id: 11,
    name: "Default",
    endpoint_url: "https://s3-default.docs.example.com",
    admin_endpoint: "https://rgw-admin.docs.example.com",
    region: "eu-west-1",
    is_default: true,
    capabilities: {
      admin: true,
      usage: true,
      metrics: true,
      static_website: true,
      sns: true,
      sse: true,
      replication: true,
    },
  },
];

const CEPH_BUCKETS = {
  items: [
    {
      name: "helios-retail-logs",
      owner: "RGW58084876167649330",
      owner_name: "Helios Platform",
      used_bytes: 182_554_321,
      object_count: 1284,
      tags: [
        { key: "env", value: "prod" },
        { key: "team", value: "platform" },
      ],
      features: {
        versioning: { state: "enabled", tone: "active" },
        object_lock: { state: "disabled", tone: "inactive" },
        lifecycle: { state: "configured", tone: "active" },
      },
    },
    {
      name: "northwind-iot-events",
      owner: "RGW93423330686004300",
      owner_name: "Northwind Ops",
      used_bytes: 88_000_000,
      object_count: 4292,
      tags: [{ key: "env", value: "prod" }],
      features: {
        versioning: { state: "disabled", tone: "inactive" },
        lifecycle: { state: "configured", tone: "active" },
      },
    },
  ],
  total: 2,
  page: 1,
  page_size: 50,
  has_next: false,
};

function parseBucketName(pathname: string): string {
  const match = pathname.match(/\/buckets\/(.+?)(?:\/|$)/);
  return decodeURIComponent(match?.[1] ?? "helios-retail-logs");
}

function parseStorageSpaceId(pathname: string): string {
  const match = pathname.match(/\/storage-spaces\/(.+?)(?:\/|$)/);
  return decodeURIComponent(match?.[1] ?? "genomics-2026");
}

function normalizePortalPrefix(value: string | null): string {
  if (!value) return "";
  return value.endsWith("/") ? value : `${value}/`;
}

function listPortalObjectsForPrefix(
  value: { prefixes: string[]; objects: Array<Record<string, unknown>> },
  rawPrefix: string | null,
) {
  const prefix = normalizePortalPrefix(rawPrefix);
  if (!prefix) {
    return {
      prefixes: value.prefixes.filter((candidate) => !candidate.replace(/\/$/, "").includes("/")),
      objects: value.objects.filter((item) => {
        const key = typeof item.key === "string" ? item.key : "";
        return !key.includes("/");
      }),
    };
  }

  const childPrefixes = new Set<string>();
  const objects = value.objects.filter((item) => {
    const key = typeof item.key === "string" ? item.key : "";
    if (!key.startsWith(prefix)) return false;
    const relative = key.slice(prefix.length);
    if (!relative) return false;
    if (relative.includes("/")) {
      const [segment] = relative.split("/");
      if (segment) childPrefixes.add(`${prefix}${segment}/`);
      return false;
    }
    return true;
  });

  const prefixes = value.prefixes
    .filter((candidate) => candidate.startsWith(prefix) && candidate !== prefix)
    .filter((candidate) => {
      const relative = candidate.slice(prefix.length).replace(/\/$/, "");
      return Boolean(relative) && !relative.includes("/");
    });

  childPrefixes.forEach((candidate) => prefixes.push(candidate));
  return {
    prefixes: Array.from(new Set(prefixes)).sort(),
    objects,
  };
}

export function buildBaseRules(): MockRule[] {
  return [
    {
      id: "branding",
      path: /^\/settings\/branding$/,
      body: { primary_color: "#0569f8", login_logo_url: null },
    },
    {
      id: "settings-general",
      path: /^\/settings\/general$/,
      body: GENERAL_SETTINGS,
    },
    {
      id: "settings-runtime-surfaces",
      path: /^\/settings\/runtime-surfaces$/,
      body: {
        admin: true,
        ceph_admin: true,
        storage_ops: true,
        manager: true,
        portal: true,
        browser: true,
      },
    },
    {
      id: "settings-login",
      path: /^\/settings\/login$/,
      body: LOGIN_SETTINGS,
    },
    {
      id: "browser-object-presign",
      method: "POST",
      path: /^\/browser\/buckets\/[^/]+\/presign$/,
      body: {
        url: "data:text/plain,BucketReef%20documentation%20preview",
        method: "GET",
        fields: null,
        headers: null,
        expires_in: 900,
      },
    },
    {
      id: "user-notifications",
      path: /^\/users\/me\/notifications$/,
      body: { items: [], unread_count: 0 },
    },
    {
      id: "execution-contexts",
      path: /^\/me\/execution-contexts$/,
      body: ({ url, user }) => executionContexts(user, url.searchParams.get("workspace") ?? "manager"),
    },
    {
      id: "execution-context-options",
      path: /^\/me\/execution-contexts\/options$/,
      body: ({ url, user }) => executionContextOptions(user, url.searchParams),
    },
    {
      id: "workspace-access",
      path: /^\/me\/workspace-access$/,
      body: ({ user }) => {
        const manager = executionContexts(user, "manager").length;
        const browser = executionContexts(user, "browser").length;
        const portal = user?.account_links.filter(link => link.portal_role).length ?? 0;
        return {
          admin: { available: Boolean(user?.is_admin), context_count: user?.is_admin ? 1 : 0 },
          ceph_admin: { available: Boolean(user?.can_access_ceph_admin), context_count: user?.can_access_ceph_admin ? 1 : 0 },
          storage_ops: { available: Boolean(user?.can_access_storage_ops) && manager > 0, context_count: manager },
          manager: { available: manager > 0, context_count: manager },
          browser: { available: browser > 0, context_count: browser },
          portal: { available: portal > 0, context_count: portal },
          default_workspace: user?.is_admin ? "admin" : manager ? "manager" : portal ? "portal" : browser ? "browser" : user?.can_access_ceph_admin ? "ceph-admin" : null,
        } satisfies WorkspaceAccess;
      },
    },
    {
      id: "manager-context",
      path: /^\/manager\/context$/,
      body: ({ url, user }) => {
        const contextId = url.searchParams.get("context_id") ?? "101";
        const isConnection = contextId.startsWith("conn-");
        const isS3User = contextId.startsWith("s3u-");
        const hasLimits = url.searchParams.get("include_limits") === "true" && !isConnection;
        const hasAccountLimits = hasLimits && !isS3User;
        const s3User = user?.s3_user_details.find(detail => `s3u-${detail.id}` === contextId);
        const canBrowse = !isConnection && (isS3User
          ? Boolean(user?.s3_user_links.find(link => `s3u-${link.s3_user_id}` === contextId)?.allow_manager_browser_data_access)
          : Boolean(user?.account_links.find(link => String(link.account_id) === contextId)?.allow_manager_browser_data_access));
        return {
          feature_states: {
            activity_history: { enabled: true, source: "platform", blocked_reason: null },
            bucket_usage_stats: { enabled: true, source: "platform", blocked_reason: null },
          },
          access_mode: isConnection ? "connection" : isS3User ? "s3_user" : "admin",
          naming_validation_profile: isConnection ? "standard" : "ceph",
          iam_identity: isConnection ? "conn-blueharbor" : isS3User ? s3User?.name ?? null : "helios-admin",
          manager_stats_enabled: true,
          manager_stats_message: null,
          manager_browser_enabled: canBrowse,
          manager_browser_message: canBrowse ? null : "Manager Browser data access is not allowed for this context.",
          manager_bucket_quota_enabled: !isConnection && !isS3User,
          manager_ceph_keys_enabled: isS3User,
          manager_access_key_metadata_enabled: isS3User,
          manager_access_key_expiration_enabled: isS3User,
          manager_private_access_enabled: isS3User,
          manager_private_access_state: null,
          quota_max_size_bytes: hasLimits ? 3 * 1024 ** 3 : null,
          quota_max_objects: hasLimits ? 4000 : null,
          max_buckets: hasLimits ? 4 : null,
          max_users: hasAccountLimits ? 5 : null,
          max_roles: hasAccountLimits ? 6 : null,
          max_groups: hasAccountLimits ? 4 : null,
        } satisfies ManagerContext;
      },
    },
    {
      id: "admin-summary",
      path: /^\/admin\/stats\/summary$/,
      body: {
        total_accounts: 5,
        total_users: 7,
        total_admins: 2,
        total_none_users: 1,
        total_portal_users: 3,
        total_s3_users: 9,
        assigned_accounts: 4,
        unassigned_accounts: 1,
        assigned_s3_users: 6,
        unassigned_s3_users: 3,
        total_endpoints: 2,
        total_ceph_endpoints: 1,
        total_other_endpoints: 1,
        total_connections: 4,
        total_public_connections: 1,
        total_shared_connections: 2,
        total_private_connections: 1,
      },
    },
    {
      id: "admin-dashboard-scope",
      path: /^\/admin\/stats\/dashboard\/scope$/,
      body: { endpoints: [
        { endpoint_id: 11, name: "Ceph Production", storage_enabled: true, traffic_enabled: true },
        { endpoint_id: 12, name: "Ceph Archive", storage_enabled: true, traffic_enabled: true },
      ] },
    },
    {
      id: "admin-dashboard-storage",
      path: /^\/admin\/stats\/dashboard\/storage$/,
      body: { ...ADMIN_STORAGE_STATS,
        cache: { hit: true, expires_at: new Date(Date.parse(NOW) + 1800000).toISOString() },
        coverage: { eligible_count: 2, contributing_count: 2, complete_count: 2, issues: [] },
        measurements: Object.fromEntries(["bucket_count", "object_count", "used_bytes"].map((key) => [key, { contributing_count: 2, complete_count: 2 }])),
      },
    },
    {
      id: "admin-dashboard-traffic",
      path: /^\/admin\/stats\/dashboard\/traffic$/,
      body: { ...managerTrafficPayload("day"), cache: { hit: true, expires_at: new Date(Date.parse(NOW) + 1800000).toISOString() }, coverage: { eligible_count: 2, contributing_count: 2, complete_count: 2, issues: [] } },
    },
    {
      id: "admin-storage-stats",
      path: /^\/admin\/stats\/storage$/,
      body: ADMIN_STORAGE_STATS,
    },
    {
      id: "admin-traffic-stats",
      path: /^\/admin\/stats\/traffic$/,
      body: ({ url }) => managerTrafficPayload(url.searchParams.get("window") ?? "day"),
    },
    {
      id: "admin-audit-logs",
      path: /^\/admin\/audit\/logs$/,
      body: ADMIN_AUDIT_LOGS,
    },
    {
      id: "admin-users",
      path: /^\/admin\/users$/,
      body: {
        items: ADMIN_UI_USERS,
        total: ADMIN_UI_USERS.length,
        page: 1,
        page_size: 25,
        has_next: false,
      },
    },
    {
      id: "admin-users-options",
      path: /^\/admin\/users\/options$/,
      body: {
        items: ADMIN_UI_USERS.map(({ id, email, full_name, avatar, role }) => ({ id, email, full_name, avatar, role })),
        total: ADMIN_UI_USERS.length,
        page: 1,
        page_size: 25,
        has_next: false,
      },
    },
    {
      id: "admin-group-options",
      path: /^\/admin\/groups\/options$/,
      body: { items: [], total: 0, page: 1, page_size: 25 },
    },
    {
      id: "admin-accounts",
      path: /^\/admin\/accounts$/,
      body: {
        items: ADMIN_ACCOUNTS,
        total: ADMIN_ACCOUNTS.length,
        page: 1,
        page_size: 25,
        has_next: false,
      },
    },
    {
      id: "admin-portal-requests",
      path: /^\/admin\/portal-requests$/,
      body: PORTAL_REQUESTS,
    },
    {
      id: "onboarding",
      path: /^\/admin\/onboarding$/,
      body: {
        dismissed: true,
        complete: true,
        endpoint_configured: true,
        storage_access_configured: true,
      },
    },
    {
      id: "health-summary",
      path: /^\/admin\/health\/summary$/,
      body: HEALTH_SUMMARY,
    },
    {
      id: "health-overview",
      path: /^\/admin\/health\/overview$/,
      body: HEALTH_OVERVIEW,
    },
    {
      id: "health-workspace-admin",
      path: /^\/admin\/health\/workspace-overview$/,
      body: WORKSPACE_HEALTH,
    },
    {
      id: "admin-storage-endpoints",
      path: /^\/admin\/storage-endpoints$/,
      body: ADMIN_STORAGE_ENDPOINTS,
    },
    {
      id: "admin-storage-endpoints-meta",
      path: /^\/admin\/storage-endpoints\/meta$/,
      body: {
        managed_by_env: false,
      },
    },
    {
      id: "admin-storage-endpoint-detail",
      path: /^\/admin\/storage-endpoints\/\d+$/,
      body: ({ url }) => {
        const endpointId = Number(url.pathname.split("/").pop());
        return ADMIN_STORAGE_ENDPOINTS.find((endpoint) => endpoint.id === endpointId) ?? null;
      },
    },
    {
      id: "manager-stats-overview",
      path: /^\/manager\/stats\/overview$/,
      body: {
        total_buckets: MANAGER_BUCKET_COUNT,
        total_bytes: MANAGER_TOTAL_BYTES,
        total_objects: MANAGER_TOTAL_OBJECTS,
        bucket_usage: MANAGER_BUCKETS.map((item) => ({ name: item.name, used_bytes: item.used_bytes, object_count: item.object_count })),
        bucket_overview: {
          bucket_count: MANAGER_BUCKET_COUNT,
          non_empty_buckets: MANAGER_BUCKET_COUNT,
          empty_buckets: 0,
          avg_bucket_size_bytes: 123456,
          avg_objects_per_bucket: 312,
          largest_bucket: { name: "helios-retail-backups", used_bytes: 902_122_001, object_count: 342 },
          most_objects_bucket: { name: "helios-retail-logs", used_bytes: 182_554_321, object_count: 1284 },
        },
      },
    },
    {
      id: "manager-usage-stats-aggregate",
      path: /^\/manager\/usage-stats\/latest$/,
      body: {
        aggregate: MANAGER_USAGE_STATS_AGGREGATE,
      },
    },
    {
      id: "manager-usage-trends",
      path: /^\/manager\/stats\/usage-trends$/,
      body: {
        storage: {
          window: "month",
          label: "last 30 days",
          period_start: "2026-02-08",
          used_bytes: Math.max(MANAGER_TOTAL_BYTES - 220 * MB, 0),
          used_objects: MANAGER_TOTAL_OBJECTS - 520,
          bucket_count: null,
          collected_at: "2026-02-08T09:00:00Z",
        },
        objects: {
          window: "month",
          label: "last 30 days",
          period_start: "2026-02-08",
          used_bytes: Math.max(MANAGER_TOTAL_BYTES - 220 * MB, 0),
          used_objects: MANAGER_TOTAL_OBJECTS - 520,
          bucket_count: null,
          collected_at: "2026-02-08T09:00:00Z",
        },
        buckets: {
          window: "month",
          label: "last 30 days",
          period_start: "2026-02-08",
          used_bytes: null,
          used_objects: null,
          bucket_count: Math.max(MANAGER_BUCKET_COUNT - 1, 0),
          collected_at: "2026-02-08T09:00:00Z",
        },
      },
    },
    {
      id: "manager-traffic",
      path: /^\/manager\/stats\/traffic$/,
      body: ({ url }) => managerTrafficPayload(url.searchParams.get("window") ?? "day"),
    },
    {
      id: "manager-health",
      path: /^\/manager\/stats\/endpoint-health$/,
      body: WORKSPACE_HEALTH,
    },
    {
      id: "manager-activity",
      path: /^\/manager\/activity$/,
      body: [
        {
          id: 101,
          created_at: "2026-03-08T08:55:00Z",
          action: "put_bucket_lifecycle",
          entity_type: "bucket",
          entity_id: "helios-retail-logs",
          account_id: 101,
          account_name: "Helios Retail",
          status: "success",
          user_email: "platform.admin@example.com",
        },
        {
          id: 102,
          created_at: "2026-03-08T08:35:00Z",
          action: "create_access_key",
          entity_type: "iam_user",
          entity_id: "backup-operator",
          account_id: 101,
          account_name: "Helios Retail",
          status: "success",
          user_email: "platform.admin@example.com",
        },
      ],
    },
    {
      id: "manager-ceph-keys",
      path: /^\/manager\/ceph\/keys$/,
      body: [
        {
          access_key_id: "AKIAHELIOSIFACE01",
          status: "Active",
          created_at: "2026-01-15T10:00:00Z",
          is_ui_managed: true,
          is_active: true,
          is_private_access_managed: false,
          name: "BucketReef interface",
          notes: "Used by the managed S3 User context",
          expires_at: null,
        },
        {
          access_key_id: "AKIAHELIOSOPS001",
          status: "Active",
          created_at: "2026-03-01T09:30:00Z",
          is_ui_managed: false,
          is_active: true,
          is_private_access_managed: false,
          name: "Operations client",
          notes: "External backup validation",
          expires_at: "2026-06-30T22:00:00Z",
          expiration_state: "scheduled",
        },
        {
          access_key_id: "AKIAHELIOSPRIVATE",
          status: "Active",
          created_at: "2026-03-05T11:00:00Z",
          is_ui_managed: false,
          is_active: true,
          is_private_access_managed: true,
          managed_connection_id: 42,
          name: "My private access",
          notes: null,
          expires_at: null,
        },
      ],
    },
    {
      id: "manager-iam-overview",
      path: /^\/manager\/iam\/overview$/,
      body: {
        iam_users: IAM_USERS.length,
        iam_groups: IAM_GROUPS.length,
        iam_roles: 2,
        iam_policies: IAM_POLICIES.length,
        warnings: [],
      },
    },
    {
      id: "manager-buckets",
      path: /^\/manager\/buckets$/,
      body: MANAGER_BUCKETS,
    },
    {
      id: "manager-bucket-options",
      path: /^\/manager\/buckets\/options$/,
      body: {
        items: MANAGER_BUCKETS.map(({ name }) => ({ name })),
        total: MANAGER_BUCKETS.length,
        page: 1,
        page_size: 25,
        has_next: false,
      },
    },
    {
      id: "manager-iam-users",
      path: /^\/manager\/iam\/users$/,
      body: IAM_USERS,
    },
    {
      id: "manager-iam-users-page",
      path: /^\/manager\/iam\/users\/page$/,
      body: { items: IAM_USERS, next_marker: null },
    },
    {
      id: "manager-iam-groups",
      path: /^\/manager\/iam\/groups$/,
      body: IAM_GROUPS,
    },
    {
      id: "manager-iam-groups-page",
      path: /^\/manager\/iam\/groups\/page$/,
      body: { items: IAM_GROUPS, next_marker: null },
    },
    {
      id: "manager-iam-policies",
      path: /^\/manager\/iam\/policies$/,
      body: IAM_POLICIES,
    },
    {
      id: "manager-iam-policies-page",
      path: /^\/manager\/iam\/policies\/page$/,
      body: { items: IAM_POLICIES, next_marker: null },
    },
    {
      id: "manager-topics",
      path: /^\/manager\/topics$/,
      body: TOPICS,
    },
    {
      id: "manager-topic-policy",
      path: /^\/manager\/topics\/[^/]+\/policy$/,
      body: {
        policy: {
          Version: "2012-10-17",
          Statement: [{ Effect: "Allow", Action: ["SNS:Publish"], Resource: "*", Principal: "*" }],
        },
      },
    },
    {
      id: "manager-topic-config",
      path: /^\/manager\/topics\/[^/]+\/configuration$/,
      body: {
        configuration: {
          "delivery-policy": "default",
        },
      },
    },
    {
      id: "manager-migrations",
      path: /^\/manager\/migrations$/,
      body: {
        items: MANAGER_MIGRATIONS,
      },
    },
    {
      id: "portal-accounts",
      path: /^\/portal\/accounts$/,
      body: PORTAL_ACCOUNTS,
    },
    {
      id: "portal-eligibility",
      path: /^\/portal\/eligibility$/,
      body: {
        eligible: true,
        reasons: [],
      },
    },
    {
      id: "portal-state",
      path: /^\/portal\/state$/,
      body: PORTAL_STATE,
    },
    {
      id: "portal-project-settings",
      path: /^\/portal\/settings$/,
      body: PORTAL_PROJECT_SETTINGS,
    },
    {
      id: "portal-usage",
      path: /^\/portal\/usage$/,
      body: {
        used_bytes: PORTAL_STATE.used_bytes,
        used_objects: PORTAL_STATE.used_objects,
        quota_max_size_bytes: PORTAL_STATE.quota_max_size_bytes,
        quota_max_objects: PORTAL_STATE.quota_max_objects,
      },
    },
    {
      id: "portal-usage-trends",
      path: /^\/portal\/usage-trends$/,
      body: {
        storage: {
          window: "month",
          label: "last 30 days",
          period_start: "2026-02-08",
          used_bytes: Math.max(PORTAL_STATE.used_bytes - 180 * GB, 0),
          used_objects: PORTAL_STATE.used_objects - 420_000,
          bucket_count: null,
          collected_at: "2026-02-08T09:00:00Z",
        },
        objects: {
          window: "month",
          label: "last 30 days",
          period_start: "2026-02-08",
          used_bytes: Math.max(PORTAL_STATE.used_bytes - 180 * GB, 0),
          used_objects: PORTAL_STATE.used_objects - 420_000,
          bucket_count: null,
          collected_at: "2026-02-08T09:00:00Z",
        },
        buckets: {
          window: "month",
          label: "last 30 days",
          period_start: "2026-02-08",
          used_bytes: null,
          used_objects: null,
          bucket_count: Math.max(PORTAL_STORAGE_SPACES.length - 1, 0),
          collected_at: "2026-02-08T09:00:00Z",
        },
      },
    },
    {
      id: "portal-usage-stats-aggregate",
      path: /^\/portal\/usage-stats\/latest$/,
      body: {
        aggregate: PORTAL_USAGE_STATS_AGGREGATE,
      },
    },
    {
      id: "portal-storage-space-usage-stats",
      path: /^\/portal\/storage-spaces\/[^/]+\/usage-stats$/,
      body: PORTAL_STORAGE_SPACE_USAGE_STATS,
    },
    {
      id: "portal-access-keys",
      path: /^\/portal\/access-keys$/,
      body: PORTAL_ACCESS_KEYS_STATE,
    },
    {
      id: "portal-collaborators",
      path: /^\/portal\/collaborators$/,
      body: PORTAL_COLLABORATORS,
    },
    {
      id: "portal-requests",
      path: /^\/portal\/requests$/,
      body: PORTAL_REQUESTS,
    },
    {
      id: "portal-endpoint-health",
      path: /^\/portal\/endpoint-health$/,
      body: WORKSPACE_HEALTH,
    },
    {
      id: "portal-traffic",
      path: /^\/portal\/traffic$/,
      body: ({ url }) => {
        const window = url.searchParams.get("window") ?? PORTAL_TRAFFIC.window;
        const bucket = url.searchParams.get("bucket");
        if (!bucket) return { ...PORTAL_TRAFFIC, window };
        const ranking = PORTAL_TRAFFIC.bucket_rankings[0];
        return {
          ...PORTAL_TRAFFIC,
          window,
          bucket_filter: bucket,
          series: [
            {
              timestamp: PORTAL_TRAFFIC.end,
              bytes_in: ranking.bytes_in,
              bytes_out: ranking.bytes_out,
              ops: ranking.ops,
              success_ops: ranking.success_ops,
            },
          ],
          totals: {
            bytes_in: ranking.bytes_in,
            bytes_out: ranking.bytes_out,
            ops: ranking.ops,
            success_ops: ranking.success_ops,
            success_rate: ranking.success_ratio,
          },
          bucket_rankings: [{ ...ranking, bucket }],
        };
      },
    },
    {
      id: "portal-storage-spaces",
      path: /^\/portal\/storage-spaces$/,
      body: ({ url }) => {
        const search = (url.searchParams.get("search") ?? "").trim().toLowerCase();
        if (!search) return PORTAL_STORAGE_SPACES;
        return PORTAL_STORAGE_SPACES.filter((space) => space.name.toLowerCase().includes(search));
      },
    },
    {
      id: "portal-storage-space-detail",
      path: /^\/portal\/storage-spaces\/[^/]+$/,
      body: ({ url }) => {
        const spaceId = parseStorageSpaceId(url.pathname);
        return PORTAL_STORAGE_SPACES.find((space) => space.id === spaceId) ?? PORTAL_STORAGE_SPACES[0];
      },
    },
    {
      id: "portal-storage-space-settings",
      path: /^\/portal\/storage-spaces\/[^/]+\/settings$/,
      body: {
        versioning_enabled: true,
        versioning_status: "Enabled",
        lifecycle_enabled: true,
        version_history_retention_days: 90,
        can_update: false,
      },
    },
    {
      id: "portal-storage-space-access-summary",
      path: /^\/portal\/storage-spaces\/[^/]+\/access-summary$/,
      body: ({ url }) => {
        const spaceId = parseStorageSpaceId(url.pathname);
        const space = PORTAL_STORAGE_SPACES.find((item) => item.id === spaceId) ?? PORTAL_STORAGE_SPACES[0];
        const isOwner = space.role === "Owner";
        return {
          mode: isOwner ? "restricted" : "private",
          default_account_member_role: null,
          owner: {
            email: "storage.user@example.com",
            display_name: "Storage User",
          },
          effective_member_count: isOwner ? 3 : 1,
          explicit_shares: isOwner
            ? [
                {
                  user_id: 4,
                  email: "alice@example.com",
                  role: "Editor",
                },
                {
                  user_id: 5,
                  email: "bob@example.com",
                  role: "Viewer",
                },
              ]
            : [],
          public_link_count: isOwner ? 1 : 0,
          can_manage_access: isOwner,
          can_create_public_links: isOwner,
        };
      },
    },
    {
      id: "portal-share-candidates",
      path: /^\/portal\/share-candidates$/,
      body: [
        {
          user_id: 4,
          email: "alice@example.com",
          display_name: "Alice Martin",
          access_source: "direct",
          already_shared: false,
        },
        {
          user_id: 5,
          email: "bob@example.com",
          display_name: "Bob Dubois",
          access_source: "group",
          already_shared: false,
        },
        {
          user_id: 6,
          email: "chen@example.com",
          display_name: "Chen Wei",
          access_source: "direct_and_group",
          already_shared: false,
        },
      ],
    },
    {
      id: "portal-storage-space-share-candidates",
      path: /^\/portal\/storage-spaces\/[^/]+\/share-candidates$/,
      body: ({ url }) => {
        const spaceId = parseStorageSpaceId(url.pathname);
        const space = PORTAL_STORAGE_SPACES.find((item) => item.id === spaceId) ?? PORTAL_STORAGE_SPACES[0];
        const isOwner = space.role === "Owner";
        return [
          {
            user_id: 4,
            email: "alice@example.com",
            display_name: "Alice Martin",
            access_source: "direct",
            already_shared: isOwner,
          },
          {
            user_id: 5,
            email: "bob@example.com",
            display_name: "Bob Dubois",
            access_source: "group",
            already_shared: isOwner,
          },
          {
            user_id: 6,
            email: "chen@example.com",
            display_name: "Chen Wei",
            access_source: "direct_and_group",
            already_shared: false,
          },
        ];
      },
    },
    {
      id: "portal-storage-space-objects",
      path: /^\/portal\/storage-spaces\/[^/]+\/objects$/,
      body: ({ url }) => {
        const spaceId = parseStorageSpaceId(url.pathname);
        const value = PORTAL_OBJECTS_BY_SPACE[spaceId] ?? PORTAL_OBJECTS_BY_SPACE["genomics-2026"];
        const filtered = listPortalObjectsForPrefix(value, url.searchParams.get("prefix"));
        return {
          prefix: normalizePortalPrefix(url.searchParams.get("prefix")),
          objects: filtered.objects,
          prefixes: filtered.prefixes,
          is_truncated: false,
          next_continuation_token: null,
        };
      },
    },
    {
      id: "portal-storage-space-object-detail",
      path: /^\/portal\/storage-spaces\/[^/]+\/objects\/detail$/,
      body: ({ url }) => {
        const key = url.searchParams.get("key") ?? "raw-data/2024/03/sample_001.fastq.gz";
        const spaceId = parseStorageSpaceId(url.pathname);
        const value = PORTAL_OBJECTS_BY_SPACE[spaceId] ?? PORTAL_OBJECTS_BY_SPACE["genomics-2026"];
        const object = value.objects.find((item) => item.key === key) ?? value.objects[0];
        return {
          key,
          name: object?.name ?? key.split("/").pop() ?? key,
          size: object?.size ?? Math.round(2.4 * GB),
          last_modified: object?.last_modified ?? "2024-03-12T10:15:43Z",
          content_type: key.endsWith(".txt") ? "text/plain" : "application/gzip",
          storage_class: "STANDARD",
          encryption: "AES256",
          preview_type: key.endsWith(".txt") ? "text" : "unavailable",
          preview_text: key.endsWith(".txt") ? "README for the selected storage space." : null,
          preview_unavailable_reason: key.endsWith(".txt") ? null : "Preview is available only for small text files.",
        };
      },
    },
    {
      id: "portal-storage-space-object-versions",
      path: /^\/portal\/storage-spaces\/[^/]+\/objects\/versions$/,
      body: ({ url }) => {
        const key = url.searchParams.get("key") ?? "raw-data/2024/03/sample_001.fastq.gz";
        return {
          key,
          versioning_status: "Enabled",
          can_restore: true,
          versions: [
            {
              key,
              version_id: "v-current",
              is_latest: true,
              is_delete_marker: false,
              last_modified: "2024-03-12T10:15:43Z",
              size: Math.round(2.4 * GB),
            },
            {
              key,
              version_id: "v-previous",
              is_latest: false,
              is_delete_marker: false,
              last_modified: "2024-03-11T09:30:00Z",
              size: Math.round(2.3 * GB),
            },
          ],
          is_truncated: false,
          next_key_marker: null,
          next_version_id_marker: null,
        };
      },
    },
    {
      id: "portal-storage-space-public-links",
      path: /^\/portal\/storage-spaces\/[^/]+\/public-links$/,
      body: ({ url }) => {
        const spaceId = parseStorageSpaceId(url.pathname);
        const space = PORTAL_STORAGE_SPACES.find((item) => item.id === spaceId) ?? PORTAL_STORAGE_SPACES[0];
        return [
          {
            id: 42,
            storage_space_id: space.id,
            storage_space_name: space.name,
            object_name: "sample_001.fastq.gz",
            url: "/api/portal/public-links/docs-token/download",
            expires_at: "2026-06-10T10:00:00Z",
            status: "Active",
          },
        ];
      },
    },
    {
      id: "portal-storage-space-shares",
      path: /^\/portal\/storage-spaces\/[^/]+\/shares$/,
      body: [
        {
          user_id: 3,
          email: "alice@example.com",
          role: "Editor",
        },
        {
          user_id: 4,
          email: "bob@example.com",
          role: "Viewer",
        },
      ],
    },
    {
      id: "portal-activity",
      path: /^\/portal\/activity$/,
      body: PORTAL_ACTIVITY,
    },
    {
      id: "portal-alerts",
      path: /^\/portal\/alerts$/,
      body: PORTAL_ALERTS,
    },
    {
      id: "portal-cost-me",
      path: /^\/portal\/cost\/me$/,
      body: ({ url }) => ({
        ...PORTAL_COST_ME,
        month: url.searchParams.get("month") ?? PORTAL_COST_ME.month,
      }),
    },
    {
      id: "ceph-endpoints",
      path: /^\/ceph-admin\/endpoints$/,
      body: CEPH_ENDPOINTS,
    },
    {
      id: "ceph-endpoint-access",
      path: /^\/ceph-admin\/endpoints\/\d+\/access$/,
      body: ({ url }) => {
        const endpointId = Number(url.pathname.split("/")[3] ?? 11);
        return {
          endpoint_id: endpointId,
          can_admin: true,
          can_accounts: true,
          can_metrics: true,
          admin_warning: null,
        };
      },
    },
    {
      id: "ceph-buckets",
      path: /^\/ceph-admin\/endpoints\/\d+\/buckets$/,
      body: CEPH_BUCKETS,
    },
    {
      id: "ceph-bucket-ui-tags",
      path: /^\/ceph-admin\/endpoints\/\d+\/bucket-ui-tags$/,
      body: { definitions: [] },
    },
    {
      id: "storage-ops-bucket-ui-tags",
      path: /^\/storage-ops\/bucket-ui-tags$/,
      body: { definitions: [] },
    },
    {
      id: "browser-settings",
      path: /^\/browser\/settings$/,
      body: BROWSER_SETTINGS,
    },
    {
      id: "browser-buckets-config-list",
      path: /^\/browser\/buckets\/config$/,
      body: MANAGER_BUCKETS,
    },
    {
      id: "browser-buckets-list",
      path: /^\/browser\/buckets$/,
      body: ({ url }) => browserBucketsForRequest(url),
    },
    {
      id: "browser-buckets-search",
      path: /^\/browser\/buckets\/search$/,
      body: ({ url }) => {
        const buckets = browserBucketsForRequest(url);
        return {
          items: buckets,
          total: buckets.length,
          page: 1,
          page_size: 50,
          has_next: false,
        };
      },
    },
    {
      id: "browser-usage-summary",
      path: /^\/browser\/usage-summary$/,
      body: ({ url }) => {
        if (isPortalBrowserRequest(url)) return PORTAL_BROWSER_USAGE_SUMMARY;
        return {
          available: false,
          source: "account",
          label: "Account",
        };
      },
    },
    {
      id: "browser-list-objects",
      path: /^\/browser\/buckets\/[^/]+\/objects$/,
      body: ({ url }) => {
        const bucketName = browserFixtureBucketName(parseBucketName(url.pathname));
        const value = BROWSER_OBJECTS_BY_BUCKET[bucketName] ?? BROWSER_OBJECTS_BY_BUCKET["helios-retail-logs"];
        const filtered = listBrowserObjectsForPrefix(
          value,
          url.searchParams.get("prefix"),
        );
        return {
          prefix: url.searchParams.get("prefix") ?? "",
          objects: filtered.objects,
          prefixes: filtered.prefixes,
          is_truncated: false,
          next_continuation_token: null,
        };
      },
    },
    {
      id: "browser-versioning",
      path: /^\/browser\/buckets\/[^/]+\/versioning$/,
      body: {
        status: "Disabled",
        enabled: false,
      },
    },
    {
      id: "browser-versions",
      path: /^\/browser\/buckets\/[^/]+\/versions$/,
      body: {
        prefix: "",
        versions: [],
        delete_markers: [],
        is_truncated: false,
      },
    },
    {
      id: "browser-object-metadata",
      path: /^\/browser\/buckets\/[^/]+\/object-meta$/,
      body: {
        key: "daily/report-2026-03-08.json",
        size: 84_251,
        etag: "\"3d4f1a\"",
        last_modified: NOW,
        content_type: "application/json",
        metadata: {},
      },
    },
    {
      id: "browser-object-tags",
      path: /^\/browser\/buckets\/[^/]+\/object-tags$/,
      body: {
        key: "daily/report-2026-03-08.json",
        tags: [
          { key: "env", value: "prod" },
          { key: "source", value: "docs" },
        ],
      },
    },
    {
      id: "browser-bucket-cors",
      path: /^\/browser\/buckets\/[^/]+\/cors$/,
      body: {
        enabled: true,
        rules: [
          {
            allowed_origins: ["https://app.example.com"],
            allowed_methods: ["GET", "PUT", "POST"],
            allowed_headers: ["*"],
            expose_headers: [],
            max_age_seconds: 600,
          },
        ],
      },
    },
    {
      id: "browser-bucket-cors-status",
      path: /^\/browser\/buckets\/[^/]+\/cors-status$/,
      body: {
        enabled: true,
        rules: [
          {
            allowed_origins: ["https://app.example.com"],
            allowed_methods: ["GET", "PUT", "POST"],
            allowed_headers: ["*"],
            expose_headers: [],
            max_age_seconds: 600,
          },
        ],
      },
    },
    {
      id: "browser-sts-status",
      path: /^\/browser\/sts$/,
      body: {
        available: false,
        error: null,
      },
    },
    {
      id: "browser-sts-credentials",
      path: /^\/browser\/sts\/credentials$/,
      body: {
        access_key_id: "ASIADOCSTS",
        secret_access_key: "secret",
        session_token: "token",
        expiration: NOW,
        endpoint: "https://s3-default.docs.example.com",
        region: "eu-west-1",
      },
    },
    {
      id: "bucket-properties",
      path: /^\/(manager\/buckets|browser\/buckets\/config)\/[^/]+\/properties$/,
      body: {
        versioning_status: "Disabled",
        object_lock: null,
        public_access_block: {
          block_public_acls: false,
          ignore_public_acls: false,
          block_public_policy: false,
          restrict_public_buckets: false,
        },
        lifecycle_rules: [],
        cors_rules: [
          {
            allowed_origins: ["https://app.example.com"],
            allowed_methods: ["GET", "PUT", "POST"],
          },
        ],
      },
    },
    {
      id: "bucket-policy",
      path: /^\/(manager\/buckets|browser\/buckets\/config)\/[^/]+\/policy$/,
      body: {
        policy: {
          Version: "2012-10-17",
          Statement: [{ Effect: "Allow", Action: ["s3:GetObject"], Resource: "*", Principal: "*" }],
        },
      },
    },
    {
      id: "bucket-logging",
      path: /^\/(manager\/buckets|browser\/buckets\/config)\/[^/]+\/logging$/,
      body: {
        enabled: true,
        target_bucket: "helios-retail-logs",
        target_prefix: "access/",
      },
    },
    {
      id: "bucket-website",
      path: /^\/(manager\/buckets|browser\/buckets\/config)\/[^/]+\/website$/,
      body: {
        index_document: "index.html",
        error_document: "error.html",
        redirect_all_requests_to: null,
        routing_rules: [],
      },
    },
  ];
}
