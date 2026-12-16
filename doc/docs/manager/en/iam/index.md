# Feature: IAM

## When to use

Use this guide for tenant IAM administration (users, groups, roles, policies).

## Prerequisites

- Access to Manager IAM pages.
- Endpoint IAM capability enabled.

## Before you start

Select the account or connection that owns the IAM resources. IAM changes should map to native IAM concepts and should not be used to compensate for missing UI access.

Ceph RGW S3 User keys are not IAM user keys. When you are working in a managed
S3 User context, use [Feature: Ceph access keys in Manager](access-keys.md)
instead.

## Steps

1. Open `/manager/users`, `/manager/groups`, `/manager/roles`, or `/manager/iam/policies`.
2. Create or edit IAM resources.
   - On Ceph endpoints where managed-policy creation is unavailable, Manager
     still lists the existing managed policies that the provider exposes. Use
     those policies for attachments, or use inline policies on users, groups,
     and roles. Manager shows an informational banner on the Policies page when
     managed-policy creation is unavailable.
   - Selecting a user, group, or role opens its resource workspace directly.
     Use the tabs to keep the resource in context while changing its related
     settings: **General**, **Keys**, **Groups/Members**, **Trust policy**, and
     **Policies** appear when they apply to that resource type.
   - For native IAM users and groups, **General** shows the provider ARN and IAM
     path. You can rename the identity or change its path. After a rename,
     Manager follows the new provider name automatically and keeps the active
     resource tab when possible.
   - Portal-managed identities are read-only on the Details page and protected
     by the Manager API. Use the Portal workflow to manage them. Browser personal
     IAM identities are also protected against renaming, path changes, deletion,
     and all generic key mutations, including key creation and expiration.
     Manager can still edit their native IAM policies and ordinary group
     memberships. These changes apply immediately to Browser storage permissions.
     Both the user's Groups tab and the group's Members tab follow the same
     membership restrictions. Protected members remain visible, and the member
     picker excludes users whose memberships Manager cannot change.
     The user's **Policies** tab follows the same restrictions. For protected
     users, attached and inline policies remain available for review only.
     Private Connection protections in Profile remain unchanged. Portal technical IAM groups
     (`bkr-portal-manager` and `bkr-portal-user`) also reject generic creation,
     deletion, membership and policy mutations in Manager.
   - For roles, provide the trust policy explicitly when creating the role, then
     edit it together with **Maximum session duration** as needed. BucketReef
     does not grant any principal by default. Ceph RGW follows the IAM range of
     3600 to 43200 seconds; BucketReef uses 3600 seconds when the provider omits
     the field.
   - Role tags are native IAM tags. Ceph RGW can expose multiple values for the
     same tag key; Manager preserves those values. Removing a key removes all
     of its values, and editing one value replaces the complete set for that
     key.
3. Attach/detach policies from the resource **Policies** tab.
4. Manage user membership from **Groups** on a user or **Members** on a group.
5. Manage IAM access keys from the user **Keys** tab. When **Access-key names and
   notes** is enabled globally and for the selected RGW Account, **New key**
   accepts an optional name and notes. Existing keys can be updated with
   **Edit details**. This metadata is stored only by BucketReef and does not
   change the IAM credential or its permissions.
6. Verify resulting access with your standard IAM validation process.

Personal Browser credentials are available through administrator-granted
**Personal IAM** associations.

The Users view is the main IAM entry point and keeps the provider ARN, group and
policy summary, and user-level actions visible together.

<div class="docs-themed-shot" data-docs-themed-shot>
  <img class="docs-themed-shot__image docs-themed-shot__image--light" data-docs-shot-variant="light" src="/assets/screenshots/user/feature-iam.light.png" alt="Manager IAM users list with provider ARNs, groups, policies and user actions" loading="lazy">
  <img class="docs-themed-shot__image docs-themed-shot__image--dark" data-docs-shot-variant="dark" src="/assets/screenshots/user/feature-iam.dark.png" alt="Manager IAM users list with provider ARNs, groups, policies and user actions" loading="lazy">
</div>

## Expected result

IAM resources are managed with native IAM semantics.

After an IAM mutation, Manager reads the resource back from the provider and
shows the provider state. If a multi-step role update fails after an earlier
step succeeded, the editor reloads that provider state before you retry; it
does not present an in-memory rollback that never happened in Ceph RGW.

## You are done when

The intended user, group, role, policy, or access key appears in Manager and a separate access check confirms the expected storage permissions.

## If you do not see this action

Check endpoint IAM capability, Manager access, and the selected execution context.

## Limits / feature flags

!!! note
    IAM UI is unavailable when selected context endpoint reports `iam = false`.

!!! note
    Managed IAM policy creation depends on the selected provider. Current Ceph
    RGW endpoints can expose their built-in managed policies for attachment
    while reporting managed-policy creation as unavailable. In that case,
    attach an existing managed policy or use inline policies on users, groups,
    and roles.

    If the endpoint does not implement the initial `ListPolicies` request,
    Manager displays the known Ceph built-in policies with search and
    pagination. Other provider failures, including denied access and failed
    continuation requests, are reported as errors.

!!! note
    IAM paths must be `/` or start and end with `/`, and are limited to 512
    characters. User and group names keep the native IAM naming rules already
    enforced by Manager.

!!! note
    Ordinary **Create user** and **New key** actions display a secret once
    for manual use. They do not create private S3 connections in Manager.

!!! note
    Access-key names and notes are an optional BucketReef extension. The global
    Manager setting and the selected RGW Account opt-in must both be enabled.
    Disabling either gate hides the metadata without deleting it; re-enabling
    both gates exposes the saved values again.

!!! note
    Access-key expiration is independently opt-in and is available only when
    BucketReef can disable the individual key in the storage provider. For Ceph
    RGW IAM keys, BucketReef schedules a real provider-side `Inactive` change;
    the UI does not treat a local expiration label as an access restriction.
    Already scheduled expirations remain effective if the opt-in is later
    disabled.

## Related pages

- [Workspace: Manager](../index.md)
- [Feature: Buckets](../buckets/index.md)
- [Feature: Ceph access keys in Manager](access-keys.md)
