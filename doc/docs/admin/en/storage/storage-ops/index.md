# Workspace: Storage Ops

## When to use

Use **Storage Ops** for cross-context bucket operations on S3-compatible backends, outside Ceph-only administration.

## Dashboard

The dashboard remains a single compact summary of authorized contexts, accounts, S3 users, connections and endpoints. **Open buckets** opens the existing operational workbench.

## Prerequisites

- UI role `ui_user`, `ui_admin`, or `ui_superadmin` with `can_access_storage_ops` entitlement.
- `storage_ops_enabled` feature enabled.
- At least one authorized manager context (`account`, S3 user, or connection).

## Steps

1. Open `/storage-ops`.
2. Review the dashboard summary card to see how many authorized accounts,
   S3 users, and S3 connections are managed by Storage Ops, including
   shared/private connection counts and unique endpoints.
3. Go to **Buckets**.
4. Use the same workbench patterns as Ceph Admin Buckets:
   - quick search,
   - advanced filter,
   - dynamic columns,
   - click a bucket name to open its S3 API configuration,
   - select one or more rows and open **Actions…** for grouped selection and
     S3 API operations,
   - bulk preview/apply,
   - export from **Actions… > Selection > Export selection…**.
   - quota and usage columns are available as single-line atomic columns so on-screen review and CSV export stay aligned.
   - the **Notifications** column can be added to inspect bucket notification
     configuration across supported contexts.
   - the **Notification topic names** detail column can be enabled from the
     Notifications column group for cross-context topic audits.
   - other feature-detail columns can be enabled for Object Lock, block public
     access, CORS, logging, website hosting, bucket policy, and server-side
     encryption audits.
   - bucket notification configurations can be added, updated, previewed, or
     deleted in bulk from the same action flow as lifecycle rules.
   - bucket quota values remain available for inventory and export, but quota
     writes are intentionally unavailable from Storage Ops.
   - selected buckets can run usage-stat calculations, with the latest snapshot
     available from each bucket configuration drawer on the **Usage stats** tab.
   - bucket configuration opens in a wide drawer while the workbench remains
     mounted. Deep links use
     `/storage-ops/buckets?configure=<bucket>&configure_ctx=<execution-context>`.
     The current row is marked independently from checkbox selection, and
     **Previous** / **Next** navigate across the loaded rows without changing
     the selected buckets. Direct URLs require `configure_ctx`; Storage Ops
     never chooses a different execution context implicitly.
5. In **Advanced filter**, use the compact **Context** and **Endpoint**
   selectors to pick authorized scopes directly. Their quick filters match
   names, types, and standard tags, and **Select filtered** / **Deselect
   filtered** apply to the currently filtered list.
   The shared feature-detail filters also support lifecycle rule status, such
   as locating buckets with disabled lifecycle rules, and notification rule
   details such as topic name, event, prefix/suffix filters, and EventBridge
   presence. They also support audit-oriented details such as Object Lock
   retention, logging target prefix, website documents, CORS method/origin
   pairs, policy statement counts, and server-side encryption algorithm or KMS
   key.
6. During long bulk actions (copy, preview, apply, and large exports), follow the in-page progress bars to track completion and failures.
7. Use **Context**, **Kind**, and **Endpoint** columns to distinguish identical bucket names across contexts.
8. Bucket listings are cached for up to 30 minutes per authorized context. Use **Refresh** in the bucket workbench to reload the current view with a fresh read from storage.
9. Every listing carries an inventory coverage report for the authorized
   contexts it retained. When a context fails to list or cannot be resolved, a
   warning marks the inventory as partial, the JSON export records the same
   coverage block, and a legitimately empty result is never confused with a
   failed context. When usage metrics cannot be fetched for a context, the
   warning and the affected rows mark those metrics as unavailable.

Row selections are intentionally limited to the current mounted list and are
not restored from another tab or after a reload. The bulk configuration
clipboard is also scoped to the current tab.

## Expected result

You can search and operate on large bucket sets across authorized accounts, S3 users, and connections from one operational surface.

## Limits / feature flags

!!! note
    UI tags are persistent BucketReef metadata, namespaced separately from Ceph
    Admin and keyed by physical endpoint, tenant, and bucket name. They are
    private to the current Storage Ops user and remain distinct from S3 Tags.
    Storage Ops exposes the Notifications feature-state filter globally; each
    bucket status still follows the SNS capability of its underlying context.
    Feature-detail columns are opt-in and loaded only when selected or exported.

!!! warning
    Storage Ops cannot update bucket quotas. Use the eligible Account or RGW
    User context in Manager, or the dedicated Ceph Admin workflow.

## Related pages

- [Use cases for storage administrators](../../getting-started/use-cases.md)
- [Workspace: Ceph Admin](../ceph-admin/index.md)
- [Feature: Bucket usage stats](../bucket-usage.md)
- [How-to: Use UI tags in Storage Ops](ui-tags.md)
- [How-to: Use Advanced Filter in Ceph Admin](../ceph-admin/advanced-filter.md)

## Visual example

<div class="docs-themed-shot" data-docs-themed-shot>
  <img class="docs-themed-shot__image docs-themed-shot__image--light" data-docs-shot-variant="light" src="/assets/screenshots/user/workspace-storage-ops.light.png" alt="Storage Ops workspace with cross-context bucket operations" loading="lazy">
  <img class="docs-themed-shot__image docs-themed-shot__image--dark" data-docs-shot-variant="dark" src="/assets/screenshots/user/workspace-storage-ops.dark.png" alt="Storage Ops workspace with cross-context bucket operations" loading="lazy">
</div>
