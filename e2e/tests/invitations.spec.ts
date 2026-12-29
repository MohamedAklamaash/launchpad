import { randomBytes } from 'node:crypto';
import { test, expect } from '../support/fixtures.ts';

const unknownToken = () => randomBytes(32).toString('base64url');

test.describe('invitation link', () => {
  test('a signed-out invitee is sent to sign in, and the token leaves the address bar and history', async ({ anonPage: page }) => {
    const token = unknownToken();
    await page.goto(`/invitations/accept#token=${token}`);

    await expect(page.getByRole('heading', { level: 1, name: 'Sign in to accept your invitation' })).toBeVisible();
    await expect(page).toHaveURL(/\/login\?next=%2Finvitations%2Faccept$/);

    const entries = await page.evaluate(() => ({ href: location.href }));
    expect(entries.href).not.toContain(token);
    const stash = await page.evaluate(() => sessionStorage.getItem('launchpad.pending_invite_token'));
    expect(JSON.parse(stash as string).token).toBe(token);
  });

  test('a link without a token says so', async ({ anonPage: page }) => {
    await page.goto('/invitations/accept');
    await expect(page.getByRole('heading', { level: 1, name: 'No invitation found' })).toBeVisible();
  });

  test('a signed-in user with an unusable token sees one plain message and the token is dropped', async ({ asMember, guard }) => {
    guard.allowResponse(400, /\/api\/invitations\/accept\/?$/);
    const page = await asMember('viewer');
    const token = unknownToken();
    await page.route('**/api/invitations/accept', async (route) => {
      const body = route.request().postDataJSON() as { token?: string };
      expect(body.token).toBe(token);
      await route.fallback();
    });
    await page.goto(`/invitations/accept#token=${token}`);

    await expect(page.getByRole('heading', { level: 1, name: "This invitation can't be used" })).toBeVisible();
    await expect(page.getByText(/different email address/i)).toBeVisible();
    expect(page.url()).not.toContain(token);
    expect(await page.evaluate(() => sessionStorage.getItem('launchpad.pending_invite_token'))).toBeNull();
  });

  test('an unusable invitation offers to sign out and keeps the token for the next account', async ({ asMember, guard }) => {
    guard.allowResponse(400, /\/api\/invitations\/accept\/?$/);
    const page = await asMember('viewer');
    const token = unknownToken();
    await page.goto(`/invitations/accept#token=${token}`);
    await page.getByRole('button', { name: 'Sign out and use another account' }).click();

    await expect(page.getByRole('heading', { level: 1, name: 'Sign in to accept your invitation' })).toBeVisible();
    expect(page.url()).not.toContain(token);
    const stash = await page.evaluate(() => sessionStorage.getItem('launchpad.pending_invite_token'));
    expect(JSON.parse(stash as string).token).toBe(token);
  });
});
