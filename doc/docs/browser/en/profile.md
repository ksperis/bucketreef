# Browser Profile and Connections

Open **Profile** from standalone Browser to manage personal preferences and
sign-in security, view managed S3 access, and manage private connections.

## Browser preferences

You can choose your avatar, language, theme, default workspace, and whether
compact selector tags appear in the Browser context selector on this browser.

<div class="docs-themed-shot" data-docs-themed-shot>
  <img class="docs-themed-shot__image docs-themed-shot__image--light" data-docs-shot-variant="light" src="/assets/screenshots/user/browser-profile.light.png" alt="Browser profile showing personal preferences in the standalone Browser workspace" loading="lazy">
  <img class="docs-themed-shot__image docs-themed-shot__image--dark" data-docs-shot-variant="dark" src="/assets/screenshots/user/browser-profile.dark.png" alt="Browser profile showing personal preferences in the standalone Browser workspace" loading="lazy">
</div>

## Private S3 connections

When enabled for your account, the **Private S3 connections** tab lets you
create, edit, tag, activate, and remove your own connections. Enable **Browser**
on a connection when you want it to appear as a standalone Browser context.

## Managed S3 access

The **S3 access** tab shows personal managed access to RGW Accounts and RGW Users
even when private S3 connections are disabled. It lists one row per resource.
BucketReef stores and maintains the credentials. Use
**Open Browser** to access the resource or retry provisioning after an error.
The Browser context selector shows the effective access mode for that context.

When private S3 connections are enabled, **Remove my access link** withdraws
the link you created in Manager. A direct or group grant can still provide
Browser access. When the last link using your personal key is removed,
BucketReef revokes that key and keeps the identity and its policies. If you
regain access, BucketReef issues a fresh key on the next use.

## Security

Use **Security** to manage your password when applicable, passkeys, recovery
codes, open sessions, and linked external identities. Store renewed recovery
codes before leaving their one-time delivery screen.

Changing profile preferences does not widen S3 access. Each Browser operation
still uses the credentials of the selected context.

## Related pages

- [Browser guide](index.md)
- [Start here](getting-started/index.md)
- [Feature availability](help/feature-availability.md)
