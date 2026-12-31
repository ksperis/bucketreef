# Organizations

## Delegated administration

When enabled for the installation and the runtime, **Organization** appears
in the workspace selector for delegated UI users. If you administer more
than one organization, select which one to manage. Allocations show assigned
quota, outstanding reservations and capacity available for new commitments.
An allocation requiring reconciliation hides its available capacity until
the provider verifies the native state. Unavailable usage does not mean that
the allocation is empty.

The delegated workspace keeps one deep-linkable URL per organization.
`/organization` opens the organization selected last, or the first delegated
one, and lands on its **Dashboard**. The workspace navigation offers
**Dashboard**, **Allocation**, **Members**, **Groups**, **RGW Accounts**, **RGW
Users** and **Activity**, and the organization selector in the header switches
between the organizations you are delegated to. A URL naming an organization
outside your effective delegations shows an explicit refusal and never another
organization's data.

The dashboard opens with a compact overview of the organization: measured
storage against total allocated capacity, assigned capacity, native RGW
resources, members and groups. The **Storage allocations** card then repeats
the per-allocation capacity state — capacity, assigned, reserved, available
and measured usage — and flags allocations requiring reconciliation or
operations pending verification. The **Organization report** card carries the
usage coverage, the oldest sample, the cost estimate when cost is enabled,
the cost month selector and the CSV export. Member, group and native resource
summaries, recent control-plane activity and quick links to the delegated
pages complete the page, and the header refreshes the report and audit.
The dashboard and the **Allocation** page stay read-only: provisioning
happens from the **RGW Accounts** and **RGW Users** pages, and quota changes
from the resource editor.

The **Allocation** page reports the capacity state of every allocation:
capacity, assigned, reserved, available and measured usage with its coverage
state. An allocation requiring reconciliation hides its available capacity
until the provider verifies the native state.

The **Members** page lists the organization's ordinary users with their
identity, email and status. **Create member** mints a local ordinary UI user
for the organization: the delegate chooses the email, the optional display
name and either sets an initial password or chooses **Email invitation**. Creation
keeps the ordinary role and does not add storage grants. Email uniqueness is
global, so an existing platform identity is refused. The member editor has four
tabs:

- **Profile** edits the display name for an ordinary local member. An established
  sign-in address stays read-only.
- **Security** shows the account status and the **Email invitation** section.
  Disabling an active member revokes their sessions and workspace access. A
  delegate can re-enable a local member only when the latest member audit
  event proves that this organization disabled the current version of the
  account. Older deactivations, provider deactivations, organization
  administrators and federated identities stay under provider control.
- **Groups** edits the member's organization membership: **Add UI groups**
  offers the editable groups the member does not belong to yet, linked rows
  open their editors, and **Save** applies one membership delta. Membership of
  a group managed by the provider stays read-only.
- **Resource access** shows direct and inherited Manager, Portal and Browser
  grants. Edit a direct grant here, or follow its group link to edit an
  inherited grant at the source. Provider-managed grants are read-only.

The **Groups** page lists organization groups with their members. **New group**
and **Edit** open the group editor: use **General** for the name and description
and **Members** to select people from the organization. The **Resource access**
tab on a saved group edits its grants. Membership of a group managed by the
provider stays read-only. Deleting a group also removes its workspace grants.

For an invited member, the account stays inactive until the recipient chooses
their password using a single-use link valid for **48 hours**. While the
invitation is open, correct a mistyped email address in **Profile** to replace
the old link and send a new one to the corrected address. The **Email invitation**
section in **Security** is visible for every member. Use it to check delivery,
resend a fresh link, or revoke an open invitation. An inactive invitee cannot
be re-enabled manually. Organization suspension blocks acceptance.
Invitations use the platform's [SMTP relay](../operations/quota-monitoring.md#smtp-configuration);
after a delivery failure, retry from the same member record.

The **RGW Accounts** and **RGW Users** pages list the native identities of
the organization in a flat inventory derived from its allocations: name,
RGW identifier, allocation endpoint, storage quota and usage state, with a
search and a filter when several allocations carry the kind. **Create RGW
account** and **Create RGW user** open a creation dialog with the allocation,
name, description, email contact, storage quota and object quota; creation
reserves capacity in the allocation ledger and confirms the quota in RGW
before publishing the local resource. Each row's **Edit** opens the same
editor layout as Admin, with **General** for identity details, the stored email
contact and storage quota, **User access** for workspace grants, and **Delete**
for confirmed native deletion. Quota changes are tracked within the available
capacity and deletion succeeds only while the RGW identity is empty. Key
management stays a provider operation.

An Organization Admin needs an active browser session and an explicit
organization grant. Mutations require recent authentication through the
existing verification flow. The `/api/organizations` routes do not accept
Admin API tokens or access-key sessions. A global administrator calling
these routes also needs an explicit organization grant. Once any RGW identity
belongs to a storage allocation, access-key login is disabled platform-wide,
so browser sessions become the only way to sign in, administrators included.

Delegated administrators can manage in-scope groups and workspace grants,
create local ordinary members with a password or invitation, edit local profiles,
disable existing ordinary members and reverse eligible delegated deactivations,
provision native identities, change their
finite byte quotas, and delete an allocated RGW identity once it is empty.
They cannot change allocation capacity, select an endpoint or a tenant,
transfer resources, recover established accounts, create federated or privileged
identities, modify the members of
delegation groups, grant shared credentials, or delete RGW data.
Reconciliation remains a provider operation. An explicit workspace grant is
required to use storage.
To grant one, open **User access** on an Account or User, use **Add UI users**
or **Add UI groups** to pick the recipient, then save the Manager, Portal or
Browser grant appropriate to the resource on its row. The **Resource access**
tab of a member or group shows the same table from the other side and edits
the grants it receives on allocated RGW identities. The recipient then opens
that workspace and selects the native context there.

## Reporting, alerts and activity

The organization report reads the existing hourly Usage History samples and
daily Cost measurements. An allocated Account is measured by its native
Account ID; a standalone User is measured by its qualified UID. Only the
canonical endpoint is counted. Usage shows how many resources have a sample
and how many have a sample from the last two hours. An observed subtotal with
partial or stale coverage is not a complete usage total.

Cost uses the existing global and per-endpoint rates if Cost is enabled.
Monthly estimates include only completed days after verified onboarding.
Storage is prorated by the number of days in the month. Missing storage or
traffic measurements are identified by their coverage in resource-days.
These are estimates, not invoices. The CSV export includes only the selected
organization, the observed period and its coverage. Pre-onboarding history
remains in provider reports and is not attributed to the organization.

The quota monitor sends in-app allocation alerts to active Organization Admins
with quota notifications enabled and to opted-in platform administrators
watching all quotas. It uses the installation's quota notification threshold
against assigned plus reserved capacity. Capacity and drift alerts are
deduplicated per day; failed provisioning and pending/uncertain operations
are deduplicated per operation state. Workspace access is checked again
when loading notifications, so revoked delegates lose access to their
organization alerts.

**Audit trail** shows organization control-plane actions and reconciliation
results in a journal table: date, actor, raw action identifier, status with
the previous ledger state, references and the quota delta when present.
Filter by allocation and result, or search the journal; member grants remain
visible from the member sheet and the resource editor. Object activity remains in
native S3 logs. BucketReef does not move historical activity between
organizations.

Quota, provisioning and deletion requests use a request UUID. An HTTP `202`
means the outcome is still being verified. The requester can read it using
`GET /api/organizations/{org}/allocations/{allocation}/operations/{request_id}`.
Reuse that UUID with the same input after a lost response, including when a
completed deletion has already removed the resource. **Refresh status** checks
the allocation that owns the pending operation, even when it has no free
capacity. A failed operation allows a new request. For an uncertain deletion,
the assigned bytes stay in use until BucketReef verifies native absence.
Provisioning and quota increases retain their reservations while uncertain.
BucketReef rechecks the grant before starting native provisioning or dispatching
a quota change. Once native creation starts, it finishes applying the safety
quota and records the verified result even if delegation is revoked in the meantime.

Use **Admin → Organizations** to govern which UI principals and storage
resources belong to an organization. The **UI Users**, **UI Groups**, **RGW
Accounts**, and **RGW Users** lists mark attached principals and allocated
native identities with a compact organization badge beside their name, show it
in the matching editor headers, and filter by organization from their toolbars. The page opens as the standard
Admin listing: search by name or description, sortable name and status columns,
activation state and allocation count per row, with pagination. **New
organization** or a row's **Edit** opens the full-page editor with **General**,
**Members and administrators**, and **Allocations** tabs. The selected
organization stays in the URL, so the editor can be deep-linked and reloaded.
Organization administrators receive an explicit delegation; they do not get
Manager, Browser, or Portal access from that delegation. Grant storage access
through the usual workspace associations.

## Set up an organization

1. Create a named, active organization. In **General → Managed Tenants**, turn
   on **Organizations** when you are ready to enable delegated administration.
2. Register each [qualified Ceph endpoint](../storage/backends/ceph-rgw.md#ceph-compatibility-for-storage-allocations)
   and add a finite capacity allocation. The allocation menu lists every Ceph
   endpoint: ineligible ones stay visible, disabled with their reason (no
   topology declared or partial identity). An allocation scopes either a
   standalone zone or a multisite realm; an organization can have one
   allocation per backend endpoint and one per realm. Assigned capacity is the
   sum of confirmed native quotas; reserved capacity covers pending changes.
   Neither number is the current storage usage.
3. Use the existing **UI Users** and **UI Groups** workflows to create principals.
   In **Members and administrators**, the **Administrators** and **Members**
   sections list the linked principals with their identity, type, and state.
   Use **Add UI users** or **Add UI groups** to search the catalog and link
   several principals at once; the backend revalidates each principal when the
   change is applied and reports incompatible links instead of previewing them
   first. Assigning a UI user revokes the user's application sessions and
   tokens.
4. Grant organization administration to a member, a group from the organization,
   or a global UI user from the **Administrators** section. Global delegates
   remain outside the organization and can receive separate grants to multiple
   organizations. Revoke a delegation from the same section.

## Onboard existing RGW resources

For an already managed RGW Account or standalone RGW User, select its allocation
and open **Provider controls**. Preview the attachment and check its native
quota and the remaining allocation capacity. Apply the attachment after
resolving incompatible workspace grants, Portal identities and shares, pending
requests, jobs, or legacy entries that reference the same native identity.
Account onboarding checks registered standalone User records against RGW to
identify account members. The API revalidates the preview
against the current database and RGW state. Attachment does not import the
identity again, change credentials, move data, or change the native quota.

New native identities are provisioned by the organization's delegated
administrators from the **RGW Accounts** and **RGW Users** pages with a
finite storage quota;
BucketReef confirms the quota in RGW before publishing the local resource. A
platform administrator without an organization grant cannot provision inside
an allocation: create the account or user through the native Admin workflows,
then attach it here — attachment reads the native quota and records it in the
ledger. The **Allocations** tab keeps the provider actions only: capacity,
attachment, reconciliation and pending operations. Its resource list is
read-only; the existing Admin and Ceph Admin quota paths cannot change an
allocated resource's aggregate quota, and quota edits live on the delegated
resource editor.

## Recover from drift or partial operations

Use **Pending operations** to identify the native identity and operation ID.
If RGW already applied the target quota or completed deletion, **Reconcile**
checks that outcome without issuing the mutation again. Drift on a confirmed
resource has no automatic resync: correct the native quota in RGW back to the
recorded limit, then **Reconcile** clears the drift flag. Quota increases
stay blocked until the allocation reconciles.

An operation being applied records a processing lease renewed at its
checkpoints, and the scheduler interrupts only operations whose lease
expired: a slow operation stays in progress. Its interrupted outcome stays
uncertain with the reservation retained until native verification resolves
it.

For an uncertain operation the provider has reverted outside BucketReef: an
expired lease cannot cancel an RGW call that was already in flight, so wait
until there are no native writes in flight and use **Verify external
recovery**. BucketReef verifies the original quota or the absence of the
newly provisioned RGW identity and its account root. It retains the
reservation if it cannot prove that state. It does not automatically purge a
partially created resource. For an interrupted deletion that RGW did not
complete, the provider must finish the native cleanup and reconcile. The
assigned quota stays in place until the native identity and, for an Account,
its root are verified absent.

## Leaving the pilot

Suspend the organization or revoke its delegations to stop administration.
Suspension also blocks access to its scoped BucketReef workspaces. Turning off
Organizations disables delegation and preserves scope boundaries and quotas.
None of these actions deletes RGW data or revokes credentials already issued by
RGW. Retire external credentials using the provider's normal procedure.

Delete an allocated native identity after emptying it. Delegated
administrators use **Delete** in the RGW Accounts or RGW Users resource
editor; the deletion runs as a tracked operation and is refused while
the RGW identity still holds data. Account deletion needs a verified
inventory of users and topics; on the qualified RGW release, enable IAM and
notification APIs so BucketReef can obtain that proof. If preflight fails,
the confirmed quota stays assigned and the requester can submit a new
request after correcting the cause. Capacity is released only after
BucketReef verifies native deletion.

Remove empty allocations and organizations after resolving pending operations.
The pilot does not allow in-place transfers or detachments.
