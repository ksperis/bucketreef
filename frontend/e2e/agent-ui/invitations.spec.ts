/* Copyright (c) 2026 Laurent Barbe; Licensed under the Apache License, Version 2.0 */
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { collectApplicationErrors } from "../helpers/application-errors";
import { E2E_FRONTEND_BASE_URL, E2E_USER_EMAIL, E2E_USER_PASSWORD } from "../helpers/config";

const mailpitOrigin = process.env.E2E_MAILPIT_HTTP_ORIGIN!;
const password = "An invitation test password";
const anonymousStorage = { cookies: [], origins: [] };
const relayAccepted = "Invitation email accepted by the relay.";
const unavailable = "This invitation link is unavailable. Ask the person who invited you for help.";

type MailpitAddress = { Address: string };
type MailpitSummary = { ID: string; To: MailpitAddress[] };

async function findMessage(inbox: APIRequestContext, email: string, previousId?: string) {
  const response = await inbox.get(`${mailpitOrigin}/api/v1/search`, { params: { query: `to:${email}` } });
  expect(response.status(), "Mailpit message search").toBe(200);
  const { messages } = await response.json() as { messages: MailpitSummary[] | null };
  return messages?.find((item) => item.ID !== previousId && item.To.some(({ Address }) => Address === email));
}

async function receivedInvitation(inbox: APIRequestContext, email: string, organization?: string, previousId?: string) {
  let summary: MailpitSummary | undefined;
  await expect.poll(async () => {
    summary = await findMessage(inbox, email, previousId);
    return Boolean(summary);
  }, { message: "SMTP invitation reached Mailpit", timeout: 10_000 }).toBe(true);

  const response = await inbox.get(`${mailpitOrigin}/api/v1/message/${summary!.ID}`);
  expect(response.status(), "Read captured invitation").toBe(200);
  const message = await response.json() as { Subject: string; To: MailpitAddress[]; Text: string };
  expect(message.To.map(({ Address }) => Address)).toEqual([email]);
  expect(message.Subject).toBe("Your BucketReef invitation");
  expect(message.Text.includes("48 hours"), "Message describes the expiry").toBe(true);
  if (organization) {
    expect(message.Text.includes(`Organization: ${organization}`), "Message names the organization").toBe(true);
  }
  const expectedPrefix = `${E2E_FRONTEND_BASE_URL}/accept-invitation#token=`;
  const link = message.Text.split(/\s+/).find((word) => word.startsWith(expectedPrefix));
  expect(Boolean(link && /^[A-Za-z0-9_-]+$/.test(link.slice(expectedPrefix.length))), "Message contains a valid local link").toBe(true);
  return { link: link!, id: summary!.ID };
}

async function sessionHeaders(page: Page) {
  const csrf = (await page.context().cookies()).find(({ name }) => name === "csrf_token");
  expect(Boolean(csrf), "Browser session has a CSRF cookie").toBe(true);
  return { Origin: E2E_FRONTEND_BASE_URL, "X-CSRF-Token": csrf!.value };
}

async function createOrganization(page: Page, name: string) {
  const response = await page.request.post("/api/admin/organizations", { headers: await sessionHeaders(page), data: { name } });
  expect(response.status()).toBe(201);
  return (await response.json() as { id: number }).id;
}

async function findUiUser(page: Page, email: string) {
  const response = await page.request.get("/api/admin/users", { params: { search: email } });
  expect(response.status()).toBe(200);
  const { items } = await response.json();
  return items.find((user: { email: string }) => user.email === email);
}

async function signIn(page: Page, email: string, secret: string) {
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[type="password"]').fill(secret);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect.poll(async () => (await page.request.get("/api/auth/session")).status()).toBe(200);
}

async function openInvitation(page: Page, link: string) {
  try {
    await page.goto(link);
  } catch {
    throw new Error("Could not open the captured invitation in the browser.");
  }
  await expect(page.getByRole("heading", { name: "Accept invitation" })).toBeVisible();
  await expect.poll(async () => new URL(page.url()).hash === "", {
    message: "The browser removed the invitation token from the address bar",
  }).toBe(true);
}

async function submitPassword(page: Page) {
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByLabel("Confirm password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Activate account", exact: true }).click();
}

async function verifyRecipient(page: Page, link: string, email: string, organizationId: number | null, dark: boolean) {
  const errors = collectApplicationErrors(page);
  await openInvitation(page, link);
  if (dark) await expect(page.locator("html")).toHaveClass(/\bdark\b/);
  else await expect(page.locator("html")).not.toHaveClass(/\bdark\b/);
  expect((await page.request.get("/api/auth/session")).status()).toBe(401);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(2);
  await submitPassword(page);
  await expect(page.getByText("Your account is active. Sign in with your new password.")).toBeVisible();
  expect((await page.request.get("/api/auth/session")).status(), "Acceptance must not log the recipient in").toBe(401);
  await openInvitation(page, link);
  await submitPassword(page);
  await expect(page.getByText(unavailable)).toBeVisible();
  await page.getByRole("link", { name: "Return to sign in" }).click();
  await signIn(page, email, password);
  const me = await page.request.get("/api/users/me");
  expect(me.status()).toBe(200);
  expect(await me.json()).toMatchObject({
    email, role: "ui_user", organization_id: organizationId,
    is_active: true, account_links: [], s3_user_links: [], group_details: [], s3_connection_details: [],
  });
  expect((await page.request.get("/api/admin/users")).status()).toBe(403);
  expect(await (await page.request.get("/api/organizations")).json()).toEqual([]);
  expect(errors.length, "No application errors in the recipient browser").toBe(0);
}

async function inviteFromAdmin(page: Page, email: string) {
  await page.goto("/admin/users");
  await page.getByRole("button", { name: "Create user", exact: true }).click();
  await page.getByRole("radio", { name: /Email invitation/ }).check();
  await expect(page.getByLabel("Password", { exact: true })).toHaveCount(0);
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByRole("button", { name: "Send invitation", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Email invitation", exact: true })).toBeVisible();
}

async function createLocalUser(page: Page, email: string, secret: string) {
  await page.goto("/admin/users");
  await page.getByRole("button", { name: "Create user", exact: true }).click();
  await page.getByRole("radio", { name: /Local account/ }).check();
  await page.getByRole("radio", { name: /Administrator-set password/ }).check();
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "Create", exact: true }).click();
  await expect(page.getByText("User created")).toBeVisible();
}

async function openPasswordResetRegion(page: Page, email: string) {
  await page.goto("/admin/users");
  await page.getByRole("row").filter({ hasText: email }).getByRole("button", { name: "Edit", exact: true }).click();
  await page.getByRole("tab", { name: "Security", exact: true }).click();
  const region = page.getByRole("tabpanel", { name: "Security" }).getByRole("region", { name: "Password reset" });
  await expect(region).toBeVisible();
  return region;
}

async function receivedResetLink(inbox: APIRequestContext, email: string, previousId?: string) {
  let summary: MailpitSummary | undefined;
  await expect.poll(async () => {
    summary = await findMessage(inbox, email, previousId);
    return Boolean(summary);
  }, { message: "SMTP reset email reached Mailpit", timeout: 10_000 }).toBe(true);

  const response = await inbox.get(`${mailpitOrigin}/api/v1/message/${summary!.ID}`);
  expect(response.status(), "Read captured reset email").toBe(200);
  const message = await response.json() as { Subject: string; To: MailpitAddress[]; Text: string };
  expect(message.To.map(({ Address }) => Address)).toEqual([email]);
  expect(message.Subject).toBe("Your BucketReef password reset");
  expect(message.Text.includes("30 minutes"), "Message describes the expiry").toBe(true);
  const expectedPrefix = `${E2E_FRONTEND_BASE_URL}/reset-password#token=`;
  const link = message.Text.split(/\s+/).find((word) => word.startsWith(expectedPrefix));
  expect(Boolean(link && /^[A-Za-z0-9_-]+$/.test(link.slice(expectedPrefix.length))), "Message contains a valid local link").toBe(true);
  return { link: link!, id: summary!.ID };
}

async function consumeResetLink(page: Page, link: string, secret: string) {
  await page.goto(link);
  await expect(page.getByRole("heading", { name: "Reset your password" })).toBeVisible();
  await expect.poll(async () => new URL(page.url()).hash === "", {
    message: "The browser removed the reset token from the address bar",
  }).toBe(true);
  await page.getByLabel("Password", { exact: true }).fill(secret);
  await page.getByLabel("Confirm password", { exact: true }).fill(secret);
  await page.getByRole("button", { name: "Reset password", exact: true }).click();
  await expect(page.getByText("Your password has been reset. Sign in with your new password.")).toBeVisible();
}

async function setPublicPasswordResetRequest(page: Page, enabled: boolean) {
  const headers = await sessionHeaders(page);
  const current = await page.request.get("/api/admin/settings", { headers });
  expect(current.status(), "Read the application settings").toBe(200);
  const revision = current.headers()["x-app-settings-revision"] ?? "";
  expect(Boolean(revision), "The settings document carries a revision").toBe(true);
  const document = await current.json();
  document.general.allow_public_password_reset_request = enabled;
  const saved = await page.request.put("/api/admin/settings", {
    headers: { ...headers, "X-App-Settings-Revision": revision },
    data: document,
  });
  expect(saved.status(), "Save the application settings").toBe(200);
  expect((await saved.json()).general.allow_public_password_reset_request).toBe(enabled);
}

test("delivers Admin and Organization invitations, consumes links once, and recovers from SMTP refusal", async ({
  browser, page, request,
}) => {
  const errors = collectApplicationErrors(page);
  const organizationName = "Invitation Research";
  const standardEmail = "invited.ui@example.com";
  const memberEmail = "invited.member@example.com";
  const correctedMemberEmail = "corrected.member@example.com";
  const failureEmail = "invited.retry@example.com";
  const desktop = await browser.newContext({
    baseURL: E2E_FRONTEND_BASE_URL, colorScheme: "dark", storageState: anonymousStorage,
  });
  const mobile = await browser.newContext({
    baseURL: E2E_FRONTEND_BASE_URL, colorScheme: "light", storageState: anonymousStorage,
    viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
  });
  try {
    await test.step("Admin creates an inactive account and the recipient activates it from the SMTP inbox", async () => {
      await inviteFromAdmin(page, standardEmail);
      await expect(page.getByText(relayAccepted)).toBeVisible();
      expect(await findUiUser(page, standardEmail)).toMatchObject({ is_active: false, has_local_password: false });
      const { link } = await receivedInvitation(request, standardEmail);
      await verifyRecipient(await desktop.newPage(), link, standardEmail, null, true);
      await page.getByRole("button", { name: "Revoke invitation", exact: true }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Revoke invitation", exact: true }).click();
      await expect(page.getByText("This invitation has already been accepted. Disable the account from its record to remove access.")).toBeVisible();
    });

    await test.step("An organization delegate corrects an invitation and manages the activated member", async () => {
      const organizationId = await createOrganization(page, organizationName);
      const otherId = await createOrganization(page, "Private organization");
      const delegate = await findUiUser(page, E2E_USER_EMAIL);
      expect(delegate.role).toBe("ui_user");
      const grant = await page.request.put(`/api/admin/organizations/${organizationId}/administrators/user/${delegate.id}`, {
        headers: await sessionHeaders(page),
      });
      expect(grant.status()).toBe(204);

      const delegatePage = await mobile.newPage();
      const delegateErrors = collectApplicationErrors(delegatePage);
      await delegatePage.goto("/login");
      await signIn(delegatePage, E2E_USER_EMAIL, E2E_USER_PASSWORD);
      expect((await delegatePage.request.get(`/api/organizations/${otherId}`)).status()).toBe(404);
      await delegatePage.goto(`/organization/${organizationId}/members`);
      await delegatePage.getByRole("button", { name: "Create member", exact: true }).click();
      const dialog = delegatePage.getByRole("dialog", { name: "Create member" });
      await dialog.getByLabel("Account setup").selectOption("invitation");
      await expect(dialog.getByLabel("Password", { exact: true })).toHaveCount(0);
      await dialog.getByLabel("Email", { exact: true }).fill(memberEmail);
      await dialog.getByRole("button", { name: "Send invitation", exact: true }).click();
      await expect(delegatePage.getByText(relayAccepted)).toBeVisible();
      expect(await delegatePage.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(2);
      const first = await receivedInvitation(request, memberEmail, organizationName);
      const invitation = delegatePage.getByRole("tabpanel", { name: "Security" })
        .getByRole("region", { name: "Email invitation" });
      await invitation.getByRole("button", { name: "Resend invitation", exact: true }).click();
      const replacement = await receivedInvitation(request, memberEmail, organizationName, first.id);
      expect(first.link !== replacement.link, "Resending issues a fresh link").toBe(true);
      await delegatePage.getByRole("tab", { name: "Profile", exact: true }).click();
      await delegatePage.getByLabel("Email", { exact: true }).fill(correctedMemberEmail);
      await delegatePage.getByRole("button", { name: "Save and resend invitation" }).click();
      await expect(delegatePage.getByRole("tab", { name: "Security", exact: true })).toHaveAttribute("aria-selected", "true");
      const corrected = await receivedInvitation(request, correctedMemberEmail, organizationName);

      const recipientContext = await browser.newContext({
        baseURL: E2E_FRONTEND_BASE_URL, colorScheme: "light", storageState: anonymousStorage,
        viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true,
      });
      try {
        const recipient = await recipientContext.newPage();
        await openInvitation(recipient, replacement.link);
        await submitPassword(recipient);
        await expect(recipient.getByText(unavailable)).toBeVisible();
        await verifyRecipient(recipient, corrected.link, correctedMemberEmail, organizationId, false);
      } finally {
        await recipientContext.close();
      }

      const activatedMember = await findUiUser(page, correctedMemberEmail);
      const delegateHeaders = await sessionHeaders(delegatePage);
      const group = await delegatePage.request.post(`/api/organizations/${organizationId}/groups`, {
        headers: delegateHeaders, data: { name: "Groupe recherche", user_ids: [activatedMember.id] },
      });
      expect(group.status()).toBe(201);
      expect((await delegatePage.request.patch("/api/users/me", {
        headers: delegateHeaders, data: { ui_language: "fr" },
      })).status()).toBe(200);
      await delegatePage.setViewportSize({ width: 1100, height: 800 });
      await delegatePage.reload();
      await expect(delegatePage.locator("html")).toHaveAttribute("lang", "fr");
      await delegatePage.getByRole("button", { name: "Afficher", exact: true }).click();
      await expect(delegatePage.getByRole("tab", { name: "Profil", exact: true })).toHaveAttribute("aria-selected", "true");
      await expect(delegatePage.getByLabel("Email", { exact: true })).toHaveAttribute("readonly");
      await delegatePage.getByRole("tab", { name: "Sécurité", exact: true }).click();
      const accepted = delegatePage.getByRole("tabpanel", { name: "Sécurité" })
        .getByRole("region", { name: "Invitation par e-mail" });
      await expect(accepted.getByText("Invitation acceptée", { exact: true })).toBeVisible();
      await expect(accepted.getByRole("button", { name: "Renvoyer l’invitation" })).toHaveCount(0);
      await delegatePage.getByRole("button", { name: "Désactiver", exact: true }).click();
      await delegatePage.getByRole("dialog").getByRole("button", { name: "Désactiver", exact: true }).click();
      await delegatePage.getByRole("button", { name: "Réactiver", exact: true }).click();
      await delegatePage.getByRole("dialog").getByRole("button", { name: "Réactiver", exact: true }).click();
      await expect(delegatePage.getByRole("tabpanel").getByText("Actif", { exact: true })).toBeVisible();
      await delegatePage.getByRole("tab", { name: "Groupes", exact: true }).click();
      await delegatePage.getByRole("link", { name: "Groupe recherche", exact: true }).click();
      await expect(delegatePage.getByRole("tab", { name: "Général", exact: true })).toHaveAttribute("aria-selected", "true");
      const groupAccess = delegatePage.getByRole("tab", { name: "Accès aux ressources", exact: true });
      await groupAccess.click();
      await expect(groupAccess).toHaveAttribute("aria-selected", "true");
      await expect(delegatePage.getByRole("tabpanel", { name: "Accès aux ressources" })).toContainText("Aucun droit d’accès.");
      expect(delegateErrors.length, "No application errors in the Organization workspace").toBe(0);
    });

    await test.step("A guaranteed SMTP refusal leaves a recoverable inactive account", async () => {
      const chaos = `${mailpitOrigin}/api/v1/chaos`;
      const enabled = await request.put(chaos, { data: { Recipient: { ErrorCode: 550, Probability: 100 } } });
      expect(enabled.status()).toBe(200);
      let failedUserId: number;
      try {
        await inviteFromAdmin(page, failureEmail);
        await expect(page.getByText("Account created. The invitation email could not be sent.")).toBeVisible();
        const refused = await findUiUser(page, failureEmail);
        expect(refused).toMatchObject({ is_active: false, has_local_password: false, invitation: { delivery: "failed" } });
        failedUserId = refused.id;
        expect(Boolean(await findMessage(request, failureEmail)), "Rejected mail never reached the inbox").toBe(false);
      } finally {
        expect((await request.put(chaos, { data: {} })).status()).toBe(200);
      }

      await page.getByRole("button", { name: "Back to users", exact: true }).click();
      await page.getByRole("row").filter({ hasText: failureEmail }).getByRole("button", { name: "Edit", exact: true }).click();
      await page.getByRole("tab", { name: "Security", exact: true }).click();
      const invitation = page.getByRole("tabpanel", { name: "Security" })
        .getByRole("region", { name: "Email invitation" });
      await invitation.getByRole("button", { name: "Resend invitation", exact: true }).click();
      await expect(invitation.getByText(relayAccepted)).toBeVisible();
      expect((await findUiUser(page, failureEmail)).id).toBe(failedUserId);
      const { link } = await receivedInvitation(request, failureEmail);
      await invitation.getByRole("button", { name: "Revoke invitation", exact: true }).click();
      await page.getByRole("dialog").getByRole("button", { name: "Revoke invitation", exact: true }).click();
      await expect(page.getByText("Invitation revoked", { exact: true }).filter({ visible: true })).toBeVisible();
      const anonymous = await desktop.newPage();
      await desktop.clearCookies();
      await openInvitation(anonymous, link);
      await submitPassword(anonymous);
      await expect(anonymous.getByText(unavailable)).toBeVisible();
      expect(await findUiUser(page, failureEmail)).toMatchObject({ id: failedUserId, is_active: false });
    });
    expect(errors.length, "No application errors in the Admin workspace").toBe(0);
  } finally {
    await desktop.close();
    await mobile.close();
  }
});

test("delivers Admin password reset links once, revokes old sessions, and recovers from SMTP refusal", async ({
  browser, page, request,
}) => {
  const errors = collectApplicationErrors(page);
  const email = "reset.admin@example.com";
  const originalPassword = "An original reset password";
  const newPassword = "A renewed reset password";
  const ownerContext = await browser.newContext({
    baseURL: E2E_FRONTEND_BASE_URL, colorScheme: "light", storageState: anonymousStorage,
  });
  const recipientContext = await browser.newContext({
    baseURL: E2E_FRONTEND_BASE_URL, colorScheme: "light", storageState: anonymousStorage,
  });
  let owner: Page;
  try {
    await test.step("Admin creates a local account and its owner signs in", async () => {
      await createLocalUser(page, email, originalPassword);
      expect(await findUiUser(page, email)).toMatchObject({ is_active: true, has_local_password: true });
      owner = await ownerContext.newPage();
      collectApplicationErrors(owner);
      await owner.goto("/login");
      await signIn(owner, email, originalPassword);
    });

    await test.step("A guaranteed SMTP refusal fails the delivery and a resend succeeds", async () => {
      const chaos = `${mailpitOrigin}/api/v1/chaos`;
      expect((await request.put(chaos, { data: { Recipient: { ErrorCode: 550, Probability: 100 } } })).status()).toBe(200);
      try {
        const failed = await openPasswordResetRegion(page, email);
        await failed.getByRole("button", { name: "Send reset link", exact: true }).click();
        await expect(failed.getByText("The reset email could not be sent.")).toBeVisible();
        expect(Boolean(await findMessage(request, email)), "Refused reset mail never reached the inbox").toBe(false);
      } finally {
        expect((await request.put(chaos, { data: {} })).status()).toBe(200);
      }
      const resent = await openPasswordResetRegion(page, email);
      await resent.getByRole("button", { name: "Resend reset link", exact: true }).click();
      await expect(resent.getByText("Reset email accepted by the relay.")).toBeVisible();
    });

    await test.step("The single-use link resets the password and revokes the previous session", async () => {
      const { link, id } = await receivedResetLink(request, email);
      const recipient = await recipientContext.newPage();
      await consumeResetLink(recipient, link, newPassword);
      await expect.poll(async () => (await owner.request.get("/api/users/me")).status(), {
        message: "Consuming the link revokes the previous session",
      }).toBe(401);
      await recipient.goto(link);
      await expect(recipient.getByRole("button", { name: "Reset password", exact: true })).toBeVisible();
      await recipient.getByLabel("Password", { exact: true }).fill(newPassword);
      await recipient.getByLabel("Confirm password", { exact: true }).fill(newPassword);
      await recipient.getByRole("button", { name: "Reset password", exact: true }).click();
      await expect(recipient.getByText("This password reset link is unavailable. Request a new one from the sign-in page.")).toBeVisible();

      await owner.goto("/login");
      await owner.locator("#login-email").fill(email);
      await owner.locator("#login-password").fill(originalPassword);
      await owner.getByRole("button", { name: "Sign in", exact: true }).click();
      await expect(owner.getByRole("alert")).toBeVisible();
      expect((await owner.request.get("/api/auth/session")).status()).toBe(401);
      await owner.locator("#login-email").fill(email);
      await owner.locator("#login-password").fill(newPassword);
      await owner.getByRole("button", { name: "Sign in", exact: true }).click();
      await expect.poll(async () => (await owner.request.get("/api/auth/session")).status()).toBe(200);

      const used = await openPasswordResetRegion(page, email);
      await expect(used.getByText("Reset link used")).toBeVisible();
      await expect(used.getByRole("button", { name: /reset link/i })).toHaveCount(0);
      expect(Boolean(await findMessage(request, email, id)), "No second reset mail was sent").toBe(false);
    });
    expect(errors.length, "No application errors in the Admin workspace").toBe(0);
  } finally {
    await ownerContext.close();
    await recipientContext.close();
  }
});

test("gates the public password reset flow behind the Admin setting", async ({ browser, page, request }) => {
  const errors = collectApplicationErrors(page);
  const email = "reset.public@example.com";
  const newPassword = "A public reset password";
  const anonymous = await browser.newContext({
    baseURL: E2E_FRONTEND_BASE_URL, colorScheme: "light", storageState: anonymousStorage,
  });
  try {
    const login = await anonymous.newPage();
    await login.goto("/login");
    await test.step("The login page hides the request while the setting is off", async () => {
      await createLocalUser(page, email, "An initial public password");
      await expect(login.getByRole("button", { name: "Forgot your password?" })).toHaveCount(0);
    });

    await test.step("Enabling the setting exposes a non-enumerating request and a usable link", async () => {
      await setPublicPasswordResetRequest(page, true);
      await login.reload();
      await expect(login.getByRole("button", { name: "Forgot your password?" })).toBeVisible();
      await login.getByRole("button", { name: "Forgot your password?" }).click();
      await login.locator("#forgot-email").fill(email);
      await login.getByRole("button", { name: "Send reset link", exact: true }).click();
      await expect(login.getByText("If a BucketReef account matches this address, a password reset link is on its way.")).toBeVisible();
      const { link } = await receivedResetLink(request, email);
      await consumeResetLink(login, link, newPassword);
      await login.goto("/login");
      await signIn(login, email, newPassword);
    });

    await test.step("Disabling the setting hides the request again", async () => {
      await setPublicPasswordResetRequest(page, false);
      await login.goto("/login");
      await expect(login.getByRole("button", { name: "Forgot your password?" })).toHaveCount(0);
    });
    expect(errors.length, "No application errors in the Admin workspace").toBe(0);
  } finally {
    await anonymous.close();
  }
});
