import type { BucketTag, BucketWebsiteConfiguration } from "../api/bucketContracts";
import type { CephAdminBucket } from "../api/cephAdminBuckets";
import { bucketView, demoStorageSpaceStatus, newBucket } from "./state";
import { spaceRole, DemoError, done, json, listing, scopedAccount, scopedBrowserAccount, scopedBrowserBucket, scopedBrowserBuckets, scopedBucket, textField, usesDemoPortalBrowser, type DemoRequest } from "./http";
import { objectListing } from "./objects";
import { demoBrowserCorsStatus } from "./cors";

export function buckets(c: DemoRequest): Response | undefined {
  const { state, method, path, body } = c;
  const ceph = path.match(/^\/ceph-admin\/endpoints\/(\d+)\/buckets(?:\/([^/]+)(?:\/([^/]+))?)?$/);
  const match = path.match(/^\/(manager|browser)\/buckets(?:\/config)?(?:\/([^/]+)(?:\/([^/]+))?)?$/);
  if (!match && !ceph) return undefined;
  const name = ceph?.[2] ?? match?.[2]; const resource = ceph?.[3] ?? match?.[3];
  if (name === "compare" && !resource && method === "POST") {
    throw new DemoError(403, "Bucket Compare is disabled in the static demo");
  }
  const endpointId = ceph ? Number(ceph[1]) : undefined;
  const browser = match?.[1] === "browser";
  const account = ceph ? undefined : browser ? scopedBrowserAccount(c) : scopedAccount(c);
  if (!name || name === "stream" || (ceph && name === "query") || (match?.[1] === "browser" && name === "search")) {
    const selected = browser && account
      ? scopedBrowserBuckets(c, account)
      : state.buckets.filter(b => endpointId ? b.endpointId === endpointId : b.accountId === account!.id);
    if (ceph) {
      // The workbench reads and the advanced-search stream carry the same
      // structured JSON body; both resolve through this one listing.
      if (method === "GET" || (method === "POST" && (name === "query" || name === "stream"))) {
        const cephViews: CephAdminBucket[] = selected.map(bucketView).map(view => ({
          name: view.name,
          tenant: null,
          owner: view.owner ?? null,
          owner_name: view.owner_name ?? null,
          owner_suspended: null,
          used_bytes: view.used_bytes ?? null,
          object_count: view.object_count ?? null,
          quota_max_size_bytes: view.quota_max_size_bytes ?? null,
          quota_max_objects: view.quota_max_objects ?? null,
          owner_used_bytes: null,
          owner_object_count: null,
          owner_quota_max_size_bytes: null,
          owner_quota_max_objects: null,
          tags: view.tags ?? null,
          features: view.features ?? null,
          column_details: null,
          ui_tags: [],
        }));
        return listing(cephViews, c, { stats_available: true, stats_warning: null });
      }
      return undefined;
    }
    if (method === "GET") {
      let views = selected.map(bucketView);
      if (browser && account && usesDemoPortalBrowser(c, account)) {
        views = views.map(b => {
          const space = state.spaces.find(s => s.bucketName === b.name)!;
          return { ...b, display_name: space.name, internal_bucket_name: b.name, workspace_label: "Storage Space", role: spaceRole(c, space), status: demoStorageSpaceStatus(space, b) };
        });
      }
      return match?.[1] === "browser" ? listing(views, c) : json(views);
    }
    if (method === "POST" && match?.[1] === "manager") {
      const name = textField(body, "name"); if (!/^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$/.test(name)) throw new DemoError(422, "Use a valid S3 bucket name (3–63 characters)");
      if (state.buckets.some(b => b.name === name)) throw new DemoError(409, "This bucket already exists");
      const bucket = newBucket(name, account!, Boolean(body.versioning)); state.buckets.push(bucket); return json(bucketView(bucket), 201);
    }
    return undefined;
  }
  const bucket = browser ? scopedBrowserBucket(c, name) : scopedBucket(c, name, endpointId);
  if (ceph && resource === "metadata" && method === "GET") {
    if ((bucket.tenant || "") !== (c.url.searchParams.get("tenant") || "")) {
      throw new DemoError(404, "Bucket not found");
    }
    return json({ creation_date: bucket.creation_date ?? null });
  }
  if (browser && resource === "cors" && method === "GET") {
    const origin = c.url.searchParams.get("origin");
    const status = demoBrowserCorsStatus(bucket.config.cors, origin);
    // Demo transfers use same-origin URLs or local blobs, so bucket CORS cannot block them.
    return json({ ...status, enabled: origin === location.origin || status.enabled });
  }
  if (!resource && method === "DELETE" && match?.[1] === "manager") {
    if (bucket.objects.some(o => o.versions.length)) throw new DemoError(409, "Bucket is not empty. History cleanup is disabled in the demo; create an empty bucket to try deletion.");
    state.buckets = state.buckets.filter(b => b !== bucket); return done();
  }
  if ((resource === "stats" || resource === "detail") && method === "GET") return json(bucketView(bucket));
  if (resource === "objects" && method === "GET" && (ceph || match?.[1] === "manager")) return json(objectListing(bucket, c.url));
  if (resource === "properties" && method === "GET") return json({
    versioning_status: (bucket.config.versioning as { status: string }).status,
    object_lock: bucket.config["object-lock"], public_access_block: bucket.config["public-access-block"],
    lifecycle_rules: ((bucket.config.lifecycle as { rules: Record<string, unknown>[] }).rules).map(rule => ({ id: rule.ID, status: rule.Status, prefix: "" })),
    cors_rules: (bucket.config.cors as { rules: unknown[] }).rules,
  });
  if (match?.[1] === "browser" && method !== "GET") throw new DemoError(403, "Browser technical settings are read-only");
  if (resource === "quota" && method === "PUT") {
    const size = body.max_size_bytes ?? null;
    const objects = body.max_objects ?? null;
    const hasLimits = size !== null || objects !== null;
    if (
      Object.keys(body).some(key => !["enabled", "max_size_bytes", "max_objects"].includes(key)) ||
      typeof body.enabled !== "boolean" ||
      body.enabled !== hasLimits ||
      (size !== null && (typeof size !== "number" || !Number.isInteger(size) || size < 0)) ||
      (objects !== null && (typeof objects !== "number" || !Number.isInteger(objects)))
    ) {
      throw new DemoError(422, "Invalid bucket quota.");
    }
    bucket.quota_max_size_bytes = size;
    bucket.quota_max_objects = objects;
    return done();
  }
  if (resource === "tags") {
    if (method === "GET") return json({ tags: bucket.tags ?? [] });
    if (method === "PUT") { bucket.tags = body.tags as BucketTag[]; return done(); }
    if (method === "DELETE") { bucket.tags = []; return done(); }
  }
  if (resource === "versioning" && method === "PUT") { bucket.config.versioning = { enabled: Boolean(body.enabled), status: body.enabled ? "Enabled" : "Suspended" }; return done(); }
  if (resource === "website" && method === "GET") {
    // IndexedDB stores an unconfigured website as {}.
    const website = bucket.config.website;
    return json({
      index_document: website.index_document ?? null,
      error_document: website.error_document ?? null,
      redirect_all_requests_to: website.redirect_all_requests_to ?? null,
      routing_rules: website.routing_rules ?? [],
    } satisfies BucketWebsiteConfiguration);
  }
  if (resource && Object.hasOwn(bucket.config, resource)) {
    if (method === "GET") return json(bucket.config[resource]);
    if (match?.[1] === "browser") throw new DemoError(403, "Browser technical settings are read-only");
    if (method === "PUT") { bucket.config[resource] = body; return json(body); }
    if (method === "DELETE") {
      const empty = ["lifecycle", "cors", "encryption"].includes(resource) ? { rules: [] } : resource === "policy" ? { policy: null } : ["notifications", "replication"].includes(resource) ? { configuration: {} } : {};
      bucket.config[resource] = empty; return done();
    }
  }
  return undefined;
}
