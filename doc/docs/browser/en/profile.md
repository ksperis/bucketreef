# Browser Profile and Connections

Open **Profile** from standalone Browser to manage personal preferences and
sign-in security, and manage private connections.

## Browser preferences

You can choose your avatar, language, theme, default workspace, and whether
compact selector tags appear in the Browser context selector on this browser.

<div class="docs-themed-shot" data-docs-themed-shot>
  <img class="docs-themed-shot__image docs-themed-shot__image--light" data-docs-shot-variant="light" src="/assets/screenshots/user/browser-profile.light.png" alt="Browser profile showing personal preferences in the standalone Browser workspace" loading="lazy">
  <img class="docs-themed-shot__image docs-themed-shot__image--dark" data-docs-shot-variant="dark" src="/assets/screenshots/user/browser-profile.dark.png" alt="Browser profile showing personal preferences in the standalone Browser workspace" loading="lazy">
</div>

## Private S3 connections

When private connections are enabled globally, the **Private S3 connections**
tab appears if you have permission to create them or already own a connection.
Use it to create (when permitted), edit, tag, activate, and remove your own
independent connections. Enable **Browser** on a connection when you want it to
appear as a standalone Browser context.

Native RGW Account and RGW User access is available through the Browser context
selector according to your effective grants. BucketReef manages personal IAM
identities and keys through that lifecycle. The profile inventory does not
include these native accesses; administrators can review and clean up retained
native managed identities through the managed access audit API.

Historical connection-sourced managed accesses that could not be converted to
independent connections during an upgrade remain in the private inventory with
the **Legacy managed access** label. Their cleanup may remove remote credentials
or identities, so review their use before deleting them.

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
