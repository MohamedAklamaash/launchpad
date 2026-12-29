import type { Page } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { api, listOf } from '../support/api.ts';
import { accessTokenOf, expectSignedInToDashboard } from '../support/auth-flows.ts';
import { type AuthUser, authUsers, linksIn, mailCount, mailEnabled, waitForMail } from '../support/mail.ts';

test.skip(!mailEnabled() || !authUsers(), 'needs the e2e mail sink and seeded auth users (e2e/stack)');

const INVITE_SUBJECT = /invited to join/i;
const ORG_NAME = process.env.E2E_ORG_NAME || 'Acme Robotics';
const users = () => authUsers()!.users;

async function orgIdOf(page: Page): Promise<string> {
  const orgs = listOf<{ id?: string; organization_id?: string; name: string }>(
    await api('/organizations', { token: await accessTokenOf(page) }),
  );
  const org = orgs.find((o) => o.name === ORG_NAME);
  if (!org) throw new Error(`organization ${ORG_NAME} not found`);
  return (org.id ?? org.organization_id)!;
}

async function inviteByEmail(owner: Page, email: string): Promise<string> {
  const seen = await mailCount(email);
  await owner.goto(`/dashboard/organizations/${await orgIdOf(owner)}/members`);
  await owner.getByLabel('Email', { exact: true }).fill(email);
  await owner.getByRole('button', { name: 'Invite', exact: true }).click();
  await expect(owner.getByText(`Invitation sent to ${email}`).first()).toBeVisible();
  const mail = await waitForMail(email, seen, INVITE_SUBJECT);
  const link = linksIn(mail).find((l) => l.includes('/invitations/accept'));
  if (!link) throw new Error('invitation email has no accept link');
  expect(new URL(link).origin).toBe(new URL(owner.url()).origin);
  expect(new URL(link).hash).toMatch(/^#token=[A-Za-z0-9_-]{43}$/);
  return link;
}

async function signInAs(page: Page, user: AuthUser): Promise<void> {
  const hash = new URLSearchParams({ access_token: user.access_token, refresh_token: user.refresh_token });
  await page.goto(`/auth/callback#${hash}`);
}

async function expectJoined(page: Page, role: string): Promise<void> {
  await expectSignedInToDashboard(page);
  await expect(page.getByText(`You joined ${ORG_NAME} as ${role}.`)).toBeVisible();
}

async function expectListedAsMember(owner: Page, user: AuthUser): Promise<void> {
  await owner.goto(`/dashboard/organizations/${await orgIdOf(owner)}/members`);
  await expect(owner.getByText(user.user_name).first()).toBeVisible();
}

test.describe.configure({ mode: 'serial' });

test.describe('organization invitation by email', () => {
  test('a signed-out invitee opens the link, signs in, and joins; the owner sees the new member', async ({ page, anonPage }) => {
    const invitee = users().existing;
    const link = await inviteByEmail(page, invitee.email);

    await anonPage.goto(link);
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Sign in to accept your invitation' })).toBeVisible();
    expect(anonPage.url()).not.toContain('token=');

    await signInAs(anonPage, invitee);
    await expectJoined(anonPage, 'developer');
    await expectListedAsMember(page, invitee);
  });

  test('an invitee who is already signed in joins straight from the link', async ({ page, anonPage }) => {
    const invitee = users().member;
    const link = await inviteByEmail(page, invitee.email);

    await signInAs(anonPage, invitee);
    await expectSignedInToDashboard(anonPage);
    await anonPage.goto(link);
    await expectJoined(anonPage, 'developer');
  });

  test('inviting someone who is already a member is refused with a clear message, and a used link says it cannot be used', async ({ page, anonPage, guard }) => {
    guard.allowResponse(409, /\/api\/organizations\/[^/]+\/invitations/);
    guard.allowResponse(400, /\/api\/invitations\/accept/);
    const member = users().member;
    await page.goto(`/dashboard/organizations/${await orgIdOf(page)}/members`);
    await page.getByLabel('Email', { exact: true }).fill(member.email);
    await page.getByRole('button', { name: 'Invite', exact: true }).click();
    await expect(page.getByText(/already belongs to a member/i).first()).toBeVisible();

    await signInAs(anonPage, member);
    await expectSignedInToDashboard(anonPage);
    await anonPage.goto('/invitations/accept#token=' + 'A'.repeat(43));
    await expect(anonPage.getByRole('heading', { level: 1, name: "This invitation can't be used" })).toBeVisible();
  });

  test('the wrong account is told so, can switch accounts, and the right one joins with the same link', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/invitations\/accept/);
    const invitee = users().newbie;
    const link = await inviteByEmail(page, invitee.email);

    await signInAs(anonPage, users().wrong);
    await expectSignedInToDashboard(anonPage);
    await anonPage.goto(link);
    await expect(anonPage.getByRole('heading', { level: 1, name: 'This invitation was sent to a different email' })).toBeVisible();
    await expect(anonPage.getByText(/This invitation was sent to a\*\*\*@e2e\.example\./)).toBeVisible();
    await expectAccessible(anonPage, 'invitation sent to a different email');
    expect(anonPage.url()).not.toContain('token=');

    await anonPage.getByRole('button', { name: 'Sign out and use another account' }).click();
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Sign in to accept your invitation' })).toBeVisible();

    await signInAs(anonPage, invitee);
    await expectJoined(anonPage, 'developer');
  });

  test('a revoked invitation cannot be used', async ({ page, anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/invitations\/accept/);
    const invitee = users().wrong;
    const link = await inviteByEmail(page, invitee.email);
    await page.getByRole('button', { name: `Revoke invitation for ${invitee.email}` }).click();
    await expect(page.getByText('Invitation revoked').first()).toBeVisible();

    await signInAs(anonPage, invitee);
    await expectSignedInToDashboard(anonPage);
    await anonPage.goto(link);
    await expect(anonPage.getByRole('heading', { level: 1, name: "This invitation can't be used" })).toBeVisible();
    await expect(anonPage.getByText(/expired/i).first()).toBeVisible();
  });

  test('an expired invitation cannot be used', async ({ anonPage, guard }) => {
    guard.allowResponse(400, /\/api\/invitations\/accept/);
    await signInAs(anonPage, users().expired);
    await expectSignedInToDashboard(anonPage);
    await anonPage.goto(`/invitations/accept#token=${authUsers()!.expired_token}`);
    await expect(anonPage.getByRole('heading', { level: 1, name: "This invitation can't be used" })).toBeVisible();
  });

  test('a network failure shows Try again, and trying again joins', async ({ page, anonPage }) => {
    const invitee = users().retry;
    const link = await inviteByEmail(page, invitee.email);
    let blocked = false;
    await anonPage.route('**/api/invitations/accept', (route) => {
      if (blocked) return route.fallback();
      blocked = true;
      return route.abort('failed');
    });

    await signInAs(anonPage, invitee);
    await expectSignedInToDashboard(anonPage);
    await anonPage.goto(link);
    await expect(anonPage.getByRole('heading', { level: 1, name: 'Something went wrong' })).toBeVisible();
    await anonPage.getByRole('button', { name: 'Try again' }).click();
    await expectJoined(anonPage, 'developer');
  });
});
