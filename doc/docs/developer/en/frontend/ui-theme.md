# UI Theme Guidelines

The frontend theme is anchored by the shared shell and UI tokens in
`frontend/src/index.css`, plus reusable class exports in
`frontend/src/components/ui/styles.ts`.

## Tokens

- The default brand color is Reef Blue `#0569f8`. Runtime branding derives the
  complete light and dark primary scales from the configured Admin color.
- Admin branding presets stay in blue, cyan, indigo, and violet families so
  primary actions remain visually distinct from semantic success, warning, and
  danger states. Custom accent colors remain accepted, but the Admin UI warns
  when a saturated custom color overlaps those semantic hue families.
- Reef Coral `#fc572c` is a decorative brand accent reserved for
  authentication backgrounds. It is not a warning, error, or destructive
  action color; keep success, warning, and danger on their semantic tokens.
- Use primary shade `700` for foreground links and accents in light mode and
  shade `200` in dark mode. Primary buttons may use the base or strong primary
  token with white text.
- Use `shell-*` tokens only for the app shell, topbar, sidebar, and their
  controls.
- Topbar Documentation, Theme and Notifications use `shell-utility-button`:
  identical icon-only controls with a muted background, 36px desktop geometry
  and 44px mobile/coarse-pointer targets. Keep their order before the account
  menu. `TopbarUtilityHint` provides hover and keyboard-focus labels, dismissible
  with Escape; notifications suppress the hint while their menu is open.
- Use `ui-*` tokens for workspace content, cards, panels, forms, tables,
  dialogs, toolbars, and inline states.
- Prefer `--ui-surface`, `--ui-surface-muted`, `--ui-border`,
  `--ui-border-soft`, `--ui-text`, `--ui-text-muted`, `--ui-hover`,
  `--ui-selected-bg`, `--ui-focus-ring`, and `--ui-shadow-soft` over local
  Tailwind color chains.
- Charts read their axis lines, tick labels, and grid lines from the shared
  chart reading palette (`chartPalette.ts`), which mirrors `--ui-text-muted`
  and `--ui-border` in light and dark, and their tooltips from the same
  surface tokens. Keep series on their business colors and distinguish them
  with legend text, symbols, or line styles rather than color alone; within a
  chart, a legend marker and its series mark share one definition.

## Primitives

- Cards and panels: start with `ui-surface-card`, `ui-surface-muted`,
  `uiCardClass`, `uiCardMutedClass`, `uiPanelClass`, or
  `uiPanelMutedClass`.
- Tables: use `ui-data-table`, `uiDataTableClass`, and
  `uiTableContainerClass` before adding page-specific table classes.
  `components/list/listPresentation.css` owns the shared `--list-*` tokens;
  the former `manager-table` and `compact-table` style layers are retired.
- Toolbars and filters: use `ListToolbar`,
  `uiToolbarClass`, `uiToolbarSecondaryClass`, shared compact toolbar classes,
  and `ActiveFiltersBar`.
- Compact operational summaries: use `InlineSummary` for label/value pairs.
- Buttons: use `UiButton`, `uiButtonBaseClass`, `uiButtonVariants`, or
  `uiIconButtonClass`; keep custom button chains for exceptional states only.
  In listings, use `ListActionButton`/`ListActionLink` and `ListActions` instead.
  Use `ListActionAnchor` when native navigation is required, such as opening
  another workspace in a separate tab.
  They own geometry, focus, disabled/loading states and semantic variants
  without changing the default form-button scale.
- Forms: use `ui-control`, `uiInputClass`, `uiLabelClass`, and
  `uiCheckboxClass`. Use `SettingsSwitch` for binary settings, reserving
  checkboxes for selections and acknowledgements. Switches use theme primary
  for on and `--ui-text-muted` for the neutral off track; green remains a
  semantic success color, not a fixed switch color.
  `UiField` owns label/help/error associations and merges additional description
  IDs from its caller. Standard inputs, selects and textareas retain all those
  descriptions and never suppress a field error with an explicit false ARIA
  state. `ui-control[aria-invalid="true"]` uses the semantic danger border;
  errors must also have visible text. Modal actions keep 44px touch targets;
  fields in compact settings follow the field scale below.
  For resource identifiers, show format errors immediately for non-empty values,
  defer required-field errors until submission, and clear them as the value is
  corrected. Use the shared `resourceNames` validators and `UiInput`/`UiField`;
  do not introduce local red-border classes. Block submission with the same rules.
  IAM inline-policy rules use `ManagerContext.naming_validation_profile` (`ceph`
  or `standard`), reset on context changes; unknown providers use the standard
  profile. Ceph Tentacle User/Group inline-policy names accept `:=,.@-` in
  addition to ASCII letters/digits, whereas Role inline policies only require a
  non-empty name. Standard IAM names accept `_+=,.@-`, with 64 characters for
  Users/Roles and 128 for Groups/Policies. RGW UID parsing retains qualified
  tenant/namespace forms and has no invented IAM length/alphabet restriction.
  Standard SNS topic names accept ASCII letters/digits, `_` and `-` up to 256
  characters; existing AWS FIFO API requests additionally require `.fifo` and
  `FifoTopic=true`. The UI continues to create standard topics. API write-side
  checks return field-located 422 errors and validate all inline policies before
  creating the principal, including managed private access. Existing read models
  and identifiers are not revalidated. The UI/API test suites share the naming
  vectors in `backend/tests/fixtures/resource_names.json`. Manager bucket creation
  and Portal `named_bucket` creation
  retains exactly what was typed or pasted: no lowercasing, character replacement,
  trimming or silent length truncation. Its existing S3/DNS validator marks the
  field invalid immediately and only valid unchanged names reach the create call.
  Portal rejects invalid named identifiers on the API write model and returns a
  conflict for an existing name instead of generating a suffix. Generic Portal
  spaces keep their display-label normalization and generated UUID identifier.
  `size="compact"` on `UiInput`, `UiSelect` and `UiTextarea` uses the shared
  `ui-control-compact` class: 12px text, an 18px line height and a 28px minimum
  height, increasing to 44px on mobile or coarse pointers. This explicit size
   class takes precedence over the standard `ui-control` typography. Compact
   settings use the field scale below; do not recreate compact field sizing at
   individual call sites.
- Selection: line tabs use a 3px primary underline and primary `700` text in
  light mode / `200` in dark mode. Tabs remain at least 32px high on desktop
  (1024px and above) and 44px below that breakpoint. `SettingsSwitch` uses a
  36 x 20px track inside a 36 x 32px desktop target, or a minimum 44 x 44px
  target below 1024px. Sidebar labels and icons, including Profile, retain the
  neutral shell text color in both themes; the shared selected background and
  vertical primary marker carry the active state. Keep shell backgrounds on
  `shell-*` tokens and content backgrounds on `ui-*` tokens.
- Use primary `500` in light mode and `400` in dark mode for active tab/sidebar
  markers and switch tracks. The lighter dark-mode shade keeps these small
  indicators legible, including with darker custom branding colors.
- Keyboard focus on line tabs and switches uses an opaque primary `700` / `200`
  outline so it remains visible on both themes and with custom branding.
- Modals and menus: use `Modal`, `uiMenuClass`, `uiMenuItemClass`, shell menu
  classes in the topbar, and `AnchoredPortalMenu` for positioned menus.
  `components/modal.css` bounds the entire dialog to the dynamic viewport,
  removes inherited list/form spacing from its overlay and lets the body scroll
  within the remaining height. Long titles wrap; exceptionally tall headers
  scroll within half the available height. The close action keeps a 44px target
  below 1024px or with a coarse pointer. Settings dialogs and shared confirmations
  use the compact spacing contract. Do not compensate for viewport issues with
  page-specific modal sizes.
- Destructive confirmations reuse `ConfirmActionDialog`, including Admin
  connection, endpoint, RGW account and RGW user deletion. Put optional deletion
  choices in its `options` slot (disabled while loading), resource constraints
  in `warning` with `warningTone="warning"`, and request failures in `error`.
  Keep resource counters, identifiers and backend deletion guards intact.
- Admin RGW creation reuses `AdminRgwCreateFields`; creation and import share
  `AdminRgwEndpointField` and named, field-adjacent validation. Use `SettingsForm`
  with `presentation="dialog"` inside `SettingsDialog`, or its page footer for
  a workflow page. `submitDisabled` blocks submission without freezing editable
  choices; `busy` freezes the draft and dismissal until the request completes.
  Keep successful import forms clean after clearing their identifiers.
- Badges and tags: use `UiBadge` / `UiTagBadge` and their shared
  `uiBadgeShapeClass` (4px radius, 1px border), pale tone fill and medium text,
  without shadows. Preserve semantic tones and custom tag palettes in both
  themes; contextual markers use `primary`. Keep list-specific compact sizes.
  Browser's small content badges retain their 10px `ui-badge` typography. In
  Ceph Admin and Storage Ops filters and list cells, the shared
  `bucket-ops-ui-tags` treatment uses 10px text, 20px desktop badges and 4px
  gaps.

## Patterns To Avoid

- Do not add workspace-scoped themes when a shared token or primitive fits.
- Avoid `bg-gradient-*`, `backdrop-blur`, `shadow-xl`, `shadow-2xl`,
  `rounded-xl`, and `rounded-2xl` on standard workspace surfaces.
- Keep strong shadows, translucent overlays, and larger radii for justified
  cases: authentication screens, popovers, overlays, alerts, and
  temporary operation states.
- Do not use visual refactors to change backend contracts, permissions, IAM/S3
  semantics, routes, or execution context behavior.

## Documentation Theme

The published MkDocs theme prioritizes reading and a simple documentation tree.
It retains the BucketReef logo and blue accent, with its own neutral surfaces
and spacing rather than mirroring the application's workspace density.

- `doc/docs/assets/stylesheets/docs-theme.css` owns shared `--docs-*` tokens
  for the main theme and screenshot controls, with light and dark palettes.
- Use white article surfaces, light gray navigation, fine borders, 4px radii,
  and no decorative shadows. Callouts retain their semantic colors.
- Use Arial/Helvetica without external font loading, readable body text,
  moderate heading weights, and a wider, plainly indented navigation tree.
- Keep Material's responsive navigation and search. Tables and code must scroll
  locally when needed, with visible keyboard focus on interactive controls.
- Documentation styling does not alter the application theme or persisted
  Admin branding settings.
- Follow [Docs Maintenance](../documentation/maintenance.md#visual-theme-maintenance) for
  exact typography/layout defaults and the required build, screenshot, and
  desktop/mobile interaction checks.

## Compact settings tokens

`components/settings/compactSettings.css` owns the opt-in settings geometry:
`--settings-content-width` (1120px), `--settings-title-width` (230px),
`--settings-section-gap` (12px top/bottom), `--settings-column-gap` (16px),
`--settings-row-height` (40px minimum, about 48–52px for a short label and
description), `--settings-row-padding` (6px) and
`--settings-control-height` (28px desktop / 44px below 1024px or with a coarse
pointer). Below 768px, opt-in settings fields use the shared
`--ui-mobile-field-height` (38px), 4px row padding, 10px section spacing
and 8px field gaps. Settings buttons, switches and segmented options retain
44px targets.
Change shared tokens instead of copying dimensions into page-specific styles.
Rows may grow for translated labels; do not clip text.

Compact sections, inline status badges and the sticky action area use the
existing surface, border, text and primary palette tokens. Page-level sticky
action bars use `ui-page-sticky-actions`. While a bar is present outside a
`hidden` tab, the main scrollport drops its bottom padding so `bottom: 0`
reaches the visible edge without revealing scrolling content below the bar.
Workflow panels also remove their bottom padding so the bar stays flush with
the panel border at the end of the form, without negative bottom margins.
Pages without a visible bar retain their normal bottom gutter; sidebar and
dialog footers keep their own scroll containers. Validate at the top, middle
and end of a long form, after switching tabs, and after cancelling a draft.
Branding previews
scope generated primary variables to their demonstration container; they must
not call the global branding runtime until a server save succeeds. Check both
light and dark themes and a custom accent. Switches represent binary settings;
checkboxes remain for multiple selections and acknowledgements. Inheritable
booleans use an explicit three-state selector, with a separate Customize switch
for numeric and list overrides.

The compact presentation is explicit. Nonmigrated consumers keep the default
`SettingsLayout` presentation. Account Portal overrides, Storage Space settings
and Manager/Ceph Admin bucket configuration use the compact presentation. The former
Portal alias facade and unused card/form helpers have been removed; import the
canonical components directly.

Manager and Ceph Admin bucket configuration use the shared
`BucketFeatureGrid`/`BucketFeatureSection` pattern for Properties, Permissions
and Advanced. This is a bucket-specific capability view rather than the generic
settings-page layout. Simple capabilities use half-width cards on desktop and
one column on narrow viewports. Collection capabilities span the complete grid
and expose their inventory with `DataTableShell` or the shared `ui-data-table`
foundation.

`BucketFeatureSection` has two canonical presentations: `simple` and
`collection`. Configured cards use a subtle primary-token border and background;
inactive cards keep the normal surface; unavailable cards use the muted surface;
unsaved drafts use the warning state. Every card exposes an explicit status or
configuration-count badge. Common actions may stay directly on the card or
collection row, while detailed Visual/JSON editing remains in the feature editor
dialog. Direct list mutations must persist the complete S3 configuration so
advanced or unknown fields are preserved. Use `SettingsButton`,
`SettingsSwitch`, named `SettingsChoiceRow` controls and the shared table
responsive behavior; do not nest an extra muted card around collection tables.
Mutation success feedback remains a compact badge owned by
`BucketFeatureSection`; errors and warnings retain the shared inline-message
treatment.
The page uses the line variant of `PageTabs` with named tabs/panels and native
arrow-key navigation; refresh uses the same settings action presentation.
Transactional bucket JSON tabs use labelled `UiTextarea` fields and stay focused
on the current draft without example insertion controls. Examples in other
workflows use the shared controls, explicit expanded state and wrapping
theme-aware text.
Repeated rules or statements inside transactional bucket editors use one subtle
muted surface per item so adjacent entries remain easy to scan. Keep that as the
only outer frame: use soft internal dividers for field groups instead of nesting
additional cards inside each rule.

Each section keeps its own native S3 save boundary. An announced **Unsaved
changes** badge identifies its draft; **Configured** describes configuration,
not endpoint health. A neutral state must not imply a successful empty read.
The section's native fieldset locks every field, save/delete action and example
insertion while loading or mutating, and for unsupported features. Keep errors
readable instead of fading the whole section. Feature controllers retain
payloads, permission checks, literal tag values and confirmation behavior.
Tag draft comparisons and the bucket metadata adapter preserve key/value
whitespace. Only a completely empty new tag row is omitted from submission;
a value without a key remains visible with an error, and duplicate literal keys
are rejected. Do not normalize two distinct keys into the same tag.

Admin UI User and UI Group editors also use the compact settings sections and
`SettingsForm` footer. `AdminUserIdentityFields` owns the shared user identity
fields, while `AdminAccessToggleSection` presents all direct or inherited access
switches. Preserve the distinct grant semantics and the Manager-before-Browser
tab order. Pending saves freeze the draft and return controls; group close
guards include pending association selections and image changes. The user
Authentication tab keeps its immediate actions and Done footer: it must never
submit the parent profile draft.

Admin RGW account editing uses a keyed `AdminAccountEditor`, compact sections
and the shared native settings form across its account tabs. Use `InlineSummary`
for observed usage and saved quota limits; do not nest usage cards inside the
form. Users and groups share `AdminAccountAssociations` and existing role
selectors. Keep hidden tab wrappers free from display/grid classes so inactive
fields cannot remain visible. The Portal settings form stays outside the
account form and reports its pending state to the workflow.

Advanced association settings reuse `SettingsDraftDialog`, compact rows and a
switch. Apply remains a draft action. The dialog's native submit stops event
propagation, and `disabled` freezes its fields, actions and close paths when
the owning workflow is saving. Keep the same explicit permission guidance for
account and RGW-user associations.

Admin storage endpoint creation, editing and view use the same compact sections
through `StorageEndpointEditor` and its three domain field components. Keep
provider radio choices, binary switches, labelled inputs, visible command
examples and credential statuses on the shared settings/UI primitives. One
native form and action bar owns all tabs; configuration/tag API boundaries and
read-only access remain explicit in the controller rather than in local styles.

OIDC and LDAP provider pages use `SettingsWorkflowForm` with a plain, wide
surface and compact sections. `AuthProviderIdentityFields`,
`AuthProviderSecretField` and `AuthProviderToggle` share labelled controls,
stored-secret presentation and associated environment-lock hints. Keep API
field names when checking locks, including text adapters for scopes and domains.
Locked secrets use labelled read-only output; editable replacements stay empty
with an explanatory hint. Explicit secret removal remains an acknowledgement.
The form controller owns submission, pending and navigation guards, including
the entire passkey verification promise. Consultation hides Save; failed loads
offer Retry without an editable fallback. Feature adapters retain payloads,
identity-linking policy and independent provider/global-settings saves.

The Authentication tab uses the same compact sections for passkeys, passwords,
external identities and sessions. Its native fieldsets submit their own immediate
action on Enter and freeze both their fields and the parent editor navigation
while an operation or passkey verification is pending. Loading errors offer a
read-only retry; mutation errors remain beside the action or inside its existing
confirmation through `ConfirmActionDialog.error`. Keep the exact WebAuthn guard
detection, explicit verification and single retry contract in
`useRecentWebAuthnStepUp`; its dialog uses `SettingsDialog` and shared actions.

API token creation also uses `SettingsDialog`, native fieldsets and compact
checkbox choices. Validate required names, scopes and whole-day expiry beside
their fields; blank expiry delegates to the server default. Freeze the draft and
close paths during creation, including explicit passkey verification. Keep the
one-time secret panel and use shared `SettingsButton` actions for copying or
hiding the newly created token. Copied examples resolve the configured API base
against the current origin rather than assuming a local backend address.

Short editable dialogs can compose `SettingsFormDialog`, which reuses
`SettingsDialog`, `SettingsForm` and `ModalActions`. Portal membership and quota
requests, space creation/import, public links and raw-log exports use this
composition. It owns the 12px field spacing, native form validation, translated
Cancel/Done controls, first-field focus, inline submission errors and pending
fieldset/close locks. The async submit callback must return its promise so the
dialog can suppress repeated submissions until it settles.

Mount one instance per draft and supply a stable `draftKey` containing only
editable values. Closing a changed draft uses the shared discard confirmation;
route departures and reloads are protected too. `onClose("navigation")` must
clear local state without rewriting the destination URL. After a successful
save that navigates, unmount the dialog before navigation so the saved draft
does not trigger a discard prompt. A completed public-link dialog keeps its
copy action and Done control, clears its dirty state and hides creation.
Callers retain API payloads, permission checks, field validation and resource
context; membership identity/reason fields are shared in `PortalRequestFields`.
Page-history load errors stay outside these dialogs; submission errors stay
inside, alongside the retained draft so the user can retry.
Browser bucket/folder creation uses the same dialog composition. Creation hooks
own validation, S3 requests and post-create refresh; presentation owns close
confirmation, focus and navigation guards. Pass the submit promise through
without `void` wrappers. Preserve bucket-name normalization and literal parent
prefixes, spaces and repeated separators in folder keys.

The SSE-C editor has multiple actions and composes `SettingsForm` with
`useSettingsFormController`. Secondary actions use `runAction` so Generate,
Clear and Enable share the pending lock and cannot overlap. Its hook owns the
accepted draft baseline because generation immediately activates a key. Keep
Show/Hide, memory-only scope, key validation and the manual-copy handoff; do not
change signing or encryption semantics to match presentation.

Manual Browser copy uses `SettingsDialog`, a labelled read-only `UiTextarea`,
selected text, shared actions and an announced result. A missing clipboard API
and a rejected clipboard permission both open the same fallback for paths and
presigned URLs. A failed presign must not open a copy dialog with no URL.

Read-only collection dialogs compose `ListDialog`: it shares `SettingsDialog`
geometry, an unframed `ListToolbar`, loaded counts, refresh/pagination controls,
and announced loading, error and empty states. Retain existing rows while
loading or after pagination failures; an initial failure must not look like an empty
collection. The modal body owns vertical scrolling, with no extra height-limited
list nested inside it. Descriptions and long identifiers wrap within the dialog.
Browser prefix versions and multipart uploads use responsive `DataTableShell`
rows with this composition. Counts describe loaded rows, not a server total;
exports retain the exact keys, versions and prefix. Keep row-action confirmation
and execution in the existing callers.

The Browser operations overview uses the same collection chrome while retaining
its timeline cards, group pagination and operation-specific actions. Use shared
listing buttons and badges, `aria-pressed` for filters, `aria-expanded` for file
groups and a named progress bar. Closing this read-only view never cancels work.

Advanced object Properties, Access & Protection and Archive tabs use compact
`SettingsSection` rows. `SettingsOperationSection` composes one native form per
operation, named fields, a shared settings button and a pending fieldset lock.
It suppresses duplicate submissions until the returned promise settles; callers
own validation, errors, persistence and execution context. Keep read-only status
outside the operation, and do not add sticky footers to each drawer section.
Standard and custom metadata share one Save metadata action below both groups;
tags, storage class, ACL, legal hold, retention and archive requests retain their
own save boundaries. Refresh/retry remains available for read-only properties,
but cannot race a pending save. An initial failed read cannot enable empty edits.
Signed URLs and required headers use labelled, read-only theme-aware textareas;
preserve SSE-C warnings, exact values and memory-only handling.

Independent object operations expose dirty state through the optional `dirty`
property of `SettingsOperationSection`. Keep the draft baselines in the object
controller: a shared visual primitive must not decide which fields a save owns.
Refresh preserves dirty sections and updates clean values; only the submitted
snapshot is accepted after a write. A read failure must not clear the dirty
navigation guard or permit another write with an unverified VersionId.

Browser bulk attributes, restore-to-date and old-version cleanup also use
`SettingsFormDialog` because their targets belong to the current selection or
prefix. Keep the target summary visible and use `UiInput`, `UiSelect` and
`UiTextarea` with associated labels. Conditional attribute groups share the
same 12px field rhythm and soft separators; metadata fields use two columns
when space allows. Restore preview keys wrap without normalizing or truncating
the object key. Operation hooks retain S3 payloads, version rules, cancellation
and partial-result summaries. Return their apply promise to lock fields, close
paths and repeated submissions while an operation runs. A dry-run result does
not complete the draft: the user can review it and run the restore.

Browser context changes, like Manager context changes, navigate through `ctx`
before changing provider state or stored preferences. The catalogue derives the
executor after navigation is accepted, so a keyed outlet cannot erase a draft
before its route guard runs. Do not expose an eager context-state setter.
Native bucket/prefix history entries may keep the same URL. While any modal
owns the Browser interaction, reject those local history transitions too;
otherwise Back can silently change the targets beneath a pending operation.
The modal's Close/Cancel controls keep their existing draft confirmation.

Contextual drawers yield Escape and focus trapping whenever `hasOpenModal()` is
true, including pending dialogs with Escape disabled. A covered drawer must not
close or rewrite its object URL while the user operates a child dialog.

Editable workflow pages use `SettingsWorkflowForm`, combining `WorkflowPage`,
compact settings sections and the shared sticky `SettingsForm` footer.
`useSettingsFormController` gives these pages and `SettingsFormDialog` the same
native submission, pending lock, discard and navigation contract. A loading
page freezes fields and submission but permits leaving; read failures expose a
retry action and must not make a fallback draft writable.

Manager SNS creation uses `SettingsFormDialog`; attributes and policy use
`SettingsWorkflowForm`. Each editor owns its load and draft, ignores late
responses after unmount, and accepts a new baseline only after loading or
saving succeeds. Submission errors retain the current draft. Capture the topic
ARN and execution context when opening an action: a context-selector update
must not retarget an existing draft or remove it before navigation confirmation.
Manager's context selector navigates to the new `ctx` before the provider changes
the executor; eager selection must not remount its keyed outlet before a draft
or pending-operation guard can decide. Clean editors close when the context
changes. Topic deletion uses a controlled
`ConfirmActionDialog` so failures remain visible and retryable, with dismissal
and navigation locked during the request. Keep native SNS attributes, policy
JSON and executor parameters in the feature layer.

Manager IAM user, group, role and policy creation, plus role trust-policy editing,
use `SettingsWorkflowForm` with a plain surface. Their identity, managed-policy
selection and inline-policy fields retain the same compact section layout.
The shared wrapper owns the native submit, pending caption, sticky footer and
close/route/reload guards; feature handlers retain IAM documents, attachments,
validation and one-time access-key presentation. Errors appear once inside the
active form. Do not reintroduce local close guards around these forms.

Manager bucket creation follows the same `SettingsWorkflowForm` contract with
General and Protection sections on one page. Keep the execution context visible,
associate labels with the bucket name and optional LocationConstraint, and use
the shared switches and action footer. The feature layer retains S3 name
normalization, endpoint-default placement and versioning payloads. Failed
creation retains the draft; pending creation and list refresh lock resubmission,
closing and context navigation.

Feature-rule inspection retains the specialized grouped `FeatureRulesTable`.
Its JSON opens in a `SettingsDialog` with a labelled, read-only `UiTextarea`,
using theme colors and wrapping long values for narrow screens. Context or
feature changes clear the previous inspection and rows; failed inventory loads
use the error state rather than the filtered-empty state.

Portal external-tool access creation uses `SettingsWorkflowForm` with compact
Recipient and Access sections. `SettingsChoiceRow` supports named native radio
groups as well as independent checkboxes; keep the input's native keyboard
behavior and the same row presentation. Creation retains the personal IAM key
limit, owner/manager space eligibility, external scope and one-time secret panel.
The form guards dirty drafts and pending creation; retries keep the recipient,
space and permission. A tools page is mounted for one project so late reads
cannot replace another project's keys or expose the previous creation result.

`PortalToolConnectionDialog` owns its space load and ignores results after it
closes. It uses `SettingsDialog`, shared controls and compact application rows.
Load spaces only when the configurator is needed; retain selection on reopening
and show copy/download feedback inside the dialog. Keep existing-key scope,
endpoint addressing and secret-free download generation in feature helpers.

Portal space creation, import and collaborator invitation reuse
`PortalAccessModeFields` and `PortalShareCandidatePicker`. The team default role
appears only for Team access. The picker uses a named `ListToolbar`, shared
checkboxes and settings controls; keep one selection count and wrap identities
instead of truncating them. Existing grants remain disabled and show their role.
`PortalAddPeopleWorkflow` owns the space-scoped catalogue and selected roles,
with explicit loading failures, retry and the shared draft/pending guard.

`PortalCollaboratorRequestDialog` reuses the membership identity fields and
settings form controller. Render its form in a DOM portal and stop settings
form submit propagation so it cannot submit the enclosing invitation. The
enclosing workflow aggregates the child dirty/busy state into one navigation
guard; explicit dialog cancellation guards only the membership request draft.
Keep Admin membership requests distinct from space invitations.

Browser bucket/prefix history must use router navigation and router user state.
Raw `history.pushState` entries duplicate the router index and can bypass a
later page's unsaved-change blocker, including after leaving the embedded
Portal file explorer. Preserve literal prefixes and let the router own exits
from the explorer.

Portal folder restoration and history cleanup use `PortalOperationLayout`: a
plain `WorkflowPage`, compact metadata, the shared sticky action bar and a
pending-operation navigation guard. Progress uses `UiProgressBar` with no
percentage until the candidate total is final. Results use `InlineSummary`,
retain partial counts and disclose truncated failure details; avoid nested
metric cards or local progress animations. Stopping is an operation control,
not a destructive action, and does not undo work already completed.

`usePortalStreamOperation` owns one stream per mounted space, rejects duplicate
starts, aborts on unmount and ignores late responses. Defer automatic cleanup
start past React's mount probe to avoid a start followed by immediate abort.
Keep manual cleanup behind its existing confirmation; do not automatically
retry interrupted or failed operations. Only completed cleanup results announce
success; canceled or failed results remain visible with their partial counts.

`useSettingsRemoteDraft` is shared by SNS and IAM role editing. Mount it for one
resource and execution context, provide a stable load callback, and disable
editing/submission until the remote baseline is available. Its retry control
must remain operable after a read failure. A closed editor ignores late load
responses. Role names and paths remain read-only during trust-policy editing.

Bucket selection dialogs in Ceph Admin and Storage Ops use `SettingsDialog`,
`ModalOptions` and `ModalActions` for the same compact geometry. Configuration
backups use `SettingsFormDialog`: selected features survive capability-list
refreshes, unavailable features cannot be submitted, and pending downloads
freeze both the form and closing. Selection exports remain immediate format
actions with progress in the workbench.

UI tag operations retain custom drafts until the operation succeeds, show
submission errors inside the dialog and guard closing/navigation. Existing-tag
actions do not discard a separate new-tag draft. The selection-action hook
returns an error message on failure and `null` on success so the dialog can
retain its draft without changing tag API payloads or target resolution.
Tag settings popovers share the menu surface and compact settings controls;
they own Tab and Escape until closed and return focus to their tag trigger.
Hide a tag popover while its visibility confirmation is open so the topmost
confirmation owns Escape.

Comparison confirmations use `ConfirmActionDialog` and its detail/impact
slots. Manager remediation must retain the source and target execution
contexts, exact object keys, cutoff and destructive/truncation warnings.
Ceph Admin navigation confirmations retain the full object key. Confirmation
only starts the existing workflow; its execution and progress stay in the page.

`OneTimeSecretPanel` owns the compact handoff presentation for generated API
tokens and S3 keys across Admin, Manager, Ceph Admin and Portal. Reuse its warning
palette, standard badge, labelled value groups and shared copy controls. Each
copy reports success or a recoverable failure beside that value; Portal supplies
localized feedback. Keep values intact and selectable, including long strings,
and keep workflow-specific actions and secret lifetimes in the caller.

Settings typography is also tokenized: titles 14px/20px at weight 600, labels
13px/18px at weight 500, body/inputs 13px/18px at weight 400, descriptions and
buttons 12px/16px at weight 400. Use `settings-section-title`, `settings-label`,
`settings-body`, `settings-description` and `SettingsButton`; do not depend on
ad-hoc tiny text utilities or change the global `UiButton` defaults.
Dialog and action-bar spacing comes from `--settings-dialog-padding-x/y`,
`--settings-field-gap` and `--settings-actions-padding`. Heights are minimums,
so longer translated labels and validation messages can wrap without clipping.

## Listing tokens and exceptions

Selection actions use the listing button scale, including the bucket workbench
and migration bucket selection. `ui-list-selection-bar` shares the toolbar's
8px vertical and 12px horizontal padding (6px/10px below 768px), with 12px/18px text and 28px desktop
controls (44px on mobile or coarse pointers). Keep filters, selection and the
table adjacent; add spacing explicitly around progress cards rather than
applying a general vertical stack to the listing card.

Active filters share the toolbar padding and listing typography. Removable filter
badges include their inner button within the 28px desktop height; on touch layouts,
the remove button itself retains a 44px target.

The `--list-*` scale centralizes 12px/18px text, 400/500/600 weights, 36px
minimum rows, 12px/4px cell padding, 28px controls with 8px inline padding,
6px action corners and 4px badge corners. Below 768px or with a coarse pointer,
controls use 44px targets, with a 36px minimum for spaced secondary text actions
below 768px (40px on wider coarse-pointer layouts). Compact list fields use
`--ui-mobile-field-height` (38px) below 768px. Text actions in listing page
headers use a 36px minimum on compact inventory pages and a 40px minimum
on other listing pages below 768px. Keep other primary, icon-only, selection,
menu and explicitly touch-sized controls at 44px, including embedded search actions.
All list actions inside dialogs, drawers and mobile option sheets retain 44px
targets. Shared `UiButton`, `UiButtonLink`, `UiIconButton` and `UiSegmentedControl`
also use minimum 44px targets below 1024px or with a coarse pointer. Do not use arbitrary `text-[12px]` utilities as a
substitute for the semantic classes; the global typography layer may normalize
those utilities differently.

Surfaces, borders, hover, selection and focus derive from `--ui-*`; primary
variants use the runtime brand scale. Success/warning/danger action colors and
association category colors are centralized in `listPresentation.css`.
`ListBadge` reuses `UiBadge` semantic palettes, while custom S3 tag colors remain
owned by the existing tag contract. Avatars, progress tracks and status dots
retain their geometric meaning.

A page may set column widths, scrolling, grouped-row geometry or Browser
density. It must not override action fonts, padding, corner radius or colors
with local chains. Desktop `ListActions` stays on a single line; mobile groups
wrap in secondary tables. Main inventory tables opt into `compactMobile`
on `DataTableShell` with `mobileActions` and optional `mobileDetail` columns.
The mobile layout uses continuous rows, left selection, one 44px trailing
action, and a shared More menu to disclose actions and secondary metadata.
Collapsed rows show the identity and description with at most two metadata
columns, prioritizing columns marked `mobileLayout="compact"` and then table
order. Additional selected columns remain available through details. A single navigation action
uses a chevron. Compact mobile rows start at 56px, use one bottom separator,
and grow with wrapping content. Tapping non-interactive row content invokes the
same explicitly declared default action as the desktop row, when available;
selection, secondary controls, disabled actions and text selection retain their
own behavior. `PageHeader`/`PageShell` opt in with `actionPresentation="listing"` and
page context inputs reuse `ui-list-control`, so unrelated form headers and
controls keep their existing appearance. The static `listings:check` guard
keeps listing geometry in the shared stylesheet and its reviewed allowlist owns
the accepted raw table render sites.


### Consultation toolbar scope

`ListToolbar` and `ListPageSection` require `page` or `section`. Their
`data-list-variant` and `ui-list-toolbar-*` classes own the heading, search,
filter, tools, count and secondary zones. Search is 18rem maximum, flexible
on desktop. Below 768px the search and optional options button share one
44px row, with the result count below. Search-only fields use 38px when
they have no embedded action. The shared bottom sheet groups filters,
sort, column visibility and list actions; its fields have 44px touch targets
and a numeric badge indicates active filters. Filter selects on desktop are
bounded to 14rem and their labels remain inline. Use the form primitives' labels rather than
local uppercase spans. `UiField` marker classes change presentation only
inside these toolbar zones; ordinary forms retain their existing defaults.
Mobile sort controls use `ui-list-mobile-sort`; they are hidden while table
column headers are visible. Table cell and row-action geometry is independent
of these header variants. Browser does not opt into the new header zones.


## Compact dashboard geometry

`components/compactDashboard.css` owns the explicitly adopted dashboard scale:
12px gaps, 12px vertical / 16px horizontal panel padding, 14px/20px semibold
panel titles, 12px/18px text, and 22px/28px metric values. Dashboard actions
wrap when necessary and use 28px minimum height, 12px normal-weight text and
6px corners; targets are at least 44px on mobile or any coarse pointer.
Badges retain shared semantic/theme colors and 4px corners.

Use `WorkspaceDashboardCard.titleAccessory` for a control next to the heading,
without changing its accessible name. `WorkspaceDashboardInfo` keeps metric
scope, coverage, dates and collection notes in a themed, viewport-clamped tooltip.
It opens on hover or focus, stays open across the pointer gap, and can be pinned
by click or touch. Escape, a second click or an outside click dismisses it. Keep
partial or unavailable badges visible on the card; move explanations into the
tooltip rather than repeating them under every metric.

At 1280px and above, the operational grid is 2:1; the secondary activity/map
grid is 1:1. Both stack below that breakpoint. Summary links use six columns,
three from 768px, and two below. Endpoint rows are at least 36px on desktop
and expand with long text. The map retains its explicit 220px height. This
geometry is distinct from settings and listing geometry; changes must not
implicitly restyle nonadopting consumers or global UiButton defaults.

Manager and Portal explicitly pass `presentation="compact"` to the KPI row.
Its minimum is 120px rather than the legacy 164px, with 32px icon bubbles,
20px icons, 12px/18px labels and 22px/28px values. Heights grow with content;
never clamp translated trends or drop quota details to fit. The storage chart
retains its 92px drawing area and the data-type donut its 128px height.
Compact storage charts use the primary theme token without changing their
points or semantic distribution colors. Navigation cards, health cards and
data-type cards retain their original defaults outside this explicit adoption.
Use dashboard action links for buttons and `WorkspaceDashboardLinkRow` for
rich shortcuts; retain plain identity links and their accessible touch areas.

Manager/Portal rows opt into `ui-dashboard-equal-row` for stretching their
cards to the tallest content in each actual grid row; separate rows remain
independent and single-column cards keep their natural height. Apply
`ui-dashboard-equal-cell` to intermediate grid cells and unavailable frames
to carry the stretch through to the panel, including the data-type card.
These classes set no fixed height and do not stretch panel contents. Keep
content at the top and leave extra space below it rather than distributing
rows or actions vertically, and keep the incident heading inside its panel so
its content stays at the top.
KPI minimum heights and chart drawing areas stay unchanged; other dashboard
consumers retain their defaults.
