import type { DemoState, DemoBucket, DemoUser } from "./state";
import { personaIds, settings, type Persona } from "./state";
import type { S3Account } from "../api/accounts";
import type { AccountBrowserMode, S3UserBrowserMode } from "../api/accountAccess";
import type { DemoSpace } from "./state";
import { demoS3UserBuckets } from "./s3Users";
import { resolveDemoAccountGrant } from "./accountGrants";
import { resolveDemoAccountManagerBrowserAccess } from "./managerBrowserAccess";

export { resolveDemoAccountGrant } from "./accountGrants";

export type DemoRequest = { state: DemoState; url: URL; path: string; method: string; body: Record<string, unknown>; request: Request; formData?: FormData; persona: Persona; user: DemoUser };
export class DemoError extends Error {
  constructor(public status: number, message: string) { super(message); }
}
export function requireRgwUserManagerAccess(link: unknown): boolean {
  if (!link || typeof link !== "object" || !("manager_access" in link) || typeof link.manager_access !== "boolean") {
    throw new DemoError(422, "Manager access must be specified");
  }
  return link.manager_access;
}
export function validateFeatureOverrideKeys(
  patch: unknown,
  allowedKeys: readonly string[],
): void {
  if (patch === undefined || patch === null) return;
  for (const key of Object.keys(patch as Record<string, unknown>)) {
    if (!allowedKeys.includes(key)) {
      throw new DemoError(422, `Unsupported feature override "${key}"`);
    }
  }
}
export function json(value: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json", "Cache-Control": "no-store", "X-BucketReef-Demo": "local", ...headers } });
}
export function done(): Response { return new Response(null, { status: 204 }); }
export function required<T>(value: T | null | undefined, message = "Demo resource not found"): T {
  if (value === undefined || value === null) throw new DemoError(404, message);
  return value;
}
export function textField(body: Record<string, unknown>, key: string): string {
  const value = body[key];
  if (typeof value !== "string" || !value.trim()) throw new DemoError(422, `${key} is required`);
  return value.trim();
}
export function accountGrant(c: DemoRequest, account: S3Account, userId = c.user.id) {
  const { manager_role, portal_role } = resolveDemoAccountGrant(c.state, account, userId);
  return { manager_role, portal_role };
}
export function demoBrowserAccountMode(state: DemoState, user: DemoUser, account: S3Account): AccountBrowserMode | null {
  const { general } = settings;
  if (!general.browser_enabled || !general.browser_root_enabled) return null;
  const { sources } = resolveDemoAccountGrant(state, account, user.id);
  const modes = new Set(sources.map(({ link }) => link.browser_mode));
  if (general.managed_rgw_accounts_enabled) {
    if (general.allow_shared_identity_access && modes.has("account_root")) return "account_root";
    if (modes.has("personal_iam")) return "personal_iam";
  }
  return general.portal_enabled && general.browser_portal_enabled && modes.has("portal") ? "portal" : null;
}

export function demoBrowserS3UserMode(state: DemoState, user: DemoUser, id: number): S3UserBrowserMode | null {
  const { general } = settings;
  if (!general.browser_enabled || !general.browser_root_enabled || !general.managed_rgw_users_enabled) return null;
  const links = [...user.s3_user_links, ...state.groups.filter((group) =>
    group.user_details.some((member) => member.id === user.id)).flatMap((group) => group.s3_user_links)];
  const modes = new Set(links.filter((link) => link.s3_user_id === id).map((link) => link.browser_mode));
  if (general.allow_shared_identity_access && modes.has("shared_key")) return "shared_key";
  return modes.has("personal_key") ? "personal_key" : null;
}
export function spaceRole(c: DemoRequest, space: DemoSpace) {
  const account = required(c.state.accounts.find(a => a.id === space.accountId));
  if (accountGrant(c, account).portal_role === "portal_manager") return "Manager";
  if (space.owner_user_id === c.user.id) return "Owner";
  if (space.visibility === "private") return null;
  return space.shares.find(s => s.user_id === c.user.id)?.role ?? (space.share_scope === "account" ? space.account_member_role ?? "Viewer" : null);
}
export function scopedAccount(c: DemoRequest) {
  const selectorParam = c.path.startsWith("/portal/") ? "account_id" : "context_id";
  const raw = c.url.searchParams.get(selectorParam);
  if (!raw) throw new DemoError(422, "An explicit account context is required in the demo");
  const id = Number(raw.replace(/^(?:portal-)?(?:account-|acc-)?/, ""));
  const account = required(c.state.accounts.find(a => a.id === id || a.rgw_account_id === raw));
  if (c.persona === "manager" && !accountGrant(c, account).manager_role) throw new DemoError(403, "This account is not linked to the demo manager");
  if ((c.persona === "member" || c.persona === "project-manager") && !accountGrant(c, account).portal_role) throw new DemoError(403, "This project is not linked to the selected demo identity");
  return account;
}
export function scopedBrowserAccount(c: DemoRequest) {
  const raw = browserContextId(c);
  const surface = c.request.headers.get("X-S3-Workspace");
  if (!settings.general.browser_enabled || (!surface && !settings.general.browser_root_enabled)
    || (surface === "manager-browser" && !settings.general.browser_manager_enabled)) {
    throw new DemoError(403, "Browser is disabled");
  }
  if (raw.startsWith("conn-")) {
    const connectionId = Number(raw.slice("conn-".length));
    const connection = required(c.state.connections.find(candidate => candidate.id === connectionId));
    const groupIds = new Set(c.user.group_details.map((group) => group.id));
    const allowed = connection.is_shared
      ? settings.general.shared_s3_connections_enabled && (
        connection.user_details.some((member) => member.id === c.user.id && member.browser_access)
        || connection.group_details.some((group) => groupIds.has(group.id) && group.browser_access)
      )
      : settings.general.private_s3_connections_enabled && connection.created_by_user_id === c.user.id && connection.access_browser;
    if (!allowed || !connection.is_active) {
      throw new DemoError(403, "This Browser connection is not available to the selected demo identity");
    }
    const backingAccountId = required(connection.demo_backing_account_id, "This demo connection has no simulated storage backing");
    return required(c.state.accounts.find(account => account.id === backingAccountId));
  }
  if (raw.startsWith("s3u-") && !surface) {
    const rgwUser = required(c.state.s3Users.find((item) => item.id === Number(raw.slice(4))));
    if (!demoBrowserS3UserMode(c.state, c.user, rgwUser.id)) throw new DemoError(403, "This RGW user is unavailable in Browser");
    return required(c.state.accounts.find((account) => account.id === rgwUser.accountId));
  }
  const account = required(c.state.accounts.find((item) => item.id === Number(raw)));
  const grant = accountGrant(c, account);
  const allowed = surface === "manager-browser" ? resolveDemoAccountManagerBrowserAccess(c.state, account, c.user).allowed
    : surface === "portal" ? settings.general.portal_enabled && settings.general.browser_portal_enabled && grant.portal_role
    : demoBrowserAccountMode(c.state, c.user, account);
  if (!allowed) throw new DemoError(403, "This account is unavailable in this Browser workspace");
  return account;
}
export function usesDemoPortalBrowser(c: DemoRequest, account: S3Account): boolean {
  const surface = c.request.headers.get("X-S3-Workspace");
  return surface === "portal" || (!surface && browserContextId(c) === String(account.id)
    && demoBrowserAccountMode(c.state, c.user, account) === "portal");
}

export function scopedBrowserBuckets(c: DemoRequest, account = scopedBrowserAccount(c)): DemoBucket[] {
  const raw = browserContextId(c);
  if (raw.startsWith("s3u-")) {
    const rgwUser = required(c.state.s3Users.find((item) => item.id === Number(raw.slice(4))));
    return demoS3UserBuckets(c.state, rgwUser);
  }
  const buckets = c.state.buckets.filter((bucket) => bucket.accountId === account.id);
  return usesDemoPortalBrowser(c, account)
    ? buckets.filter((bucket) => c.state.spaces.some((space) => space.bucketName === bucket.name && !space.archived_at && spaceRole(c, space)))
    : buckets;
}

export function browserContextId(c: DemoRequest): string {
  const raw = c.url.searchParams.get("context_id");
  if (!raw) throw new DemoError(422, "An explicit Browser context is required in the demo");
  return raw;
}
export function scopedBucket(c: DemoRequest, name: string, endpointId?: number): DemoBucket {
  const bucket = required(c.state.buckets.find(b => b.name === decodeURIComponent(name)));
  if (endpointId !== undefined) {
    if (bucket.endpointId !== endpointId) throw new DemoError(404, "Bucket not found on this endpoint");
  } else if (bucket.accountId !== scopedAccount(c).id) throw new DemoError(404, "Bucket not found in this context");
  return bucket;
}
export function scopedBrowserBucket(c: DemoRequest, name: string): DemoBucket {
  return required(scopedBrowserBuckets(c).find(candidate => candidate.name === decodeURIComponent(name)), "Bucket not found in this Browser context");
}
export function page<T>(items: T[], url: URL, body?: Record<string, unknown>) {
  // Structured reads carry their query in the JSON body; URL reads keep it in
  // the search params. The demo serves both shapes from one pager.
  const read = (key: string): string | null => {
    const fromBody = body?.[key];
    if (fromBody !== undefined && fromBody !== null) return String(fromBody);
    return url.searchParams.get(key);
  };
  const search = (read("search") ?? read("query") ?? "").toLowerCase();
  let matches = search ? items.filter(item => JSON.stringify(item).toLowerCase().includes(search)) : [...items];
  const sort = read("sort_by");
  if (sort) matches = matches.sort((a, b) => String((a as Record<string, unknown>)[sort] ?? "").localeCompare(String((b as Record<string, unknown>)[sort] ?? "")) * (read("sort_dir") === "desc" ? -1 : 1));
  const size = Math.max(1, Math.min(Number(read("page_size")) || 50, 1000));
  const current = Math.max(1, Number(read("page")) || 1);
  return { items: matches.slice((current - 1) * size, current * size), total: matches.length, page: current, page_size: size, has_next: current * size < matches.length };
}
export function listing(
  items: unknown[],
  c: DemoRequest,
  extra: Record<string, unknown> = {},
): Response {
  const data = { ...page(items, c.url, c.method === "POST" ? c.body : undefined), ...extra };
  return c.path.endsWith("/stream") ? streamResult(data) : json(data);
}
function streamResult(value: unknown): Response {
  return new Response(`event: result\ndata: ${JSON.stringify(value)}\n\n`, { headers: { "Content-Type": "text/event-stream", "Cache-Control": "no-store" } });
}
export function currentUser(state: DemoState, persona: Persona): DemoUser { return required(state.users.find(u => u.id === personaIds[persona])); }
export function safeFields(body: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(Object.entries(body).filter(([key]) => !/password|secret|token|credentials/i.test(key)));
}
