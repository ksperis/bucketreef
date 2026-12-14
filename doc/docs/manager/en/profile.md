# Manager Profile and Personal Connections

Open **Profile** from Manager when you want to change personal preferences,
secure your sign-in, or manage storage connections that belong only to you.

## Preferences

From **Profile and preferences** you can choose your avatar, language, theme,
default workspace, quota-email preference, and whether selector tags appear in
the Manager context selector on this browser.

<div class="docs-themed-shot" data-docs-themed-shot>
  <img class="docs-themed-shot__image docs-themed-shot__image--light" data-docs-shot-variant="light" src="/assets/screenshots/user/manager-profile.light.png" alt="Manager profile showing personal preferences while the active account context remains visible" loading="lazy">
  <img class="docs-themed-shot__image docs-themed-shot__image--dark" data-docs-shot-variant="dark" src="/assets/screenshots/user/manager-profile.dark.png" alt="Manager profile showing personal preferences while the active account context remains visible" loading="lazy">
</div>

## Private S3 connections

When private connections are enabled globally, the **Private S3 connections**
tab appears if you can create private connections or already own one. It lets
you create (when permitted), edit, tag, enable, disable, and remove independent
connections. A connection can be enabled separately for Manager and Browser.

The former Manager personal-access provisioning workflow has been removed.
Eligible historical connections are converted into independent connections
during upgrade. Retained connection-sourced managed accesses carry the
**Legacy managed access** label. You can change their presentation and
availability, but cannot edit or reveal their managed secret. Deleting them
runs remote cleanup, which may remove remote access keys and identities. If
cleanup fails, use **Retry cleanup**.

Native RGW Account and RGW User managed accesses are handled through their
Browser grants and do not appear in Profile.

## Security

Use **Security** for your password when applicable, passkeys, recovery codes,
open sessions, and linked external identities. Recovery-code renewal invalidates
the old codes and existing sessions, so save the newly displayed codes before
leaving the delivery screen.

## Manager notifications

Quota notifications can appear for accounts or RGW users you administer. Their
visibility follows your current access; losing Manager access removes unrelated
notifications from your effective view.

## Related pages

- [Manager guide](index.md)
- [Start here](getting-started/index.md)
- [Feature availability](help/feature-availability.md)
