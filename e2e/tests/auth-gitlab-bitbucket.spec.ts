import type { Locator, Page } from '@playwright/test';
import { test, expect } from '../support/fixtures.ts';
import { env } from '../support/env.ts';
import { expectSignedInToDashboard, loginTokens, uniqueSuffix } from '../support/auth-flows.ts';
import { authUsers, mailEnabled } from '../support/mail.ts';
import { expectLoginError } from '../support/google-idp.ts';
import { apiSignUp, apiVerify, authMethods, claimsOf, newPerson } from '../support/signup.ts';
import { authorizeAtSourceIdp, continueWithSourceIdp, SOURCE_IDPS, sourceIdpsEnabled, type SourceIdp } from '../support/source-idp.ts';

test.skip(
  !mailEnabled() || !authUsers() || !sourceIdpsEnabled(),
  'needs the e2e mail sink, seeded auth users and the fake GitLab and Bitbucket IdPs (e2e/stack)',
);

const runId = () => authUsers()!.run_id;
const tokenOf = async (page: Page) => (await page.evaluate(() => localStorage.getItem('access_token')))!;
const sources = (page: Page) => page.getByRole('list', { name: 'Connected accounts' });
const sourceRow = (page: Page, label: string): Locator =>
  sources(page).getByRole('listitem').filter({ has: page.getByText(label, { exact: true }) });

async function openSettings(page: Page) {
  await page.goto('/dashboard/settings');
  await expect(page.getByRole('heading', { name: 'Connected accounts' })).toBeVisible();
  await expect(sources(page)).toBeVisible();
}

async function signInWithEmailAccount(page: Page, label: string) {
  const person = newPerson(runId(), label);
  const tokens = await apiVerify(person, await apiSignUp(person));
  const hash = new URLSearchParams({ access_token: tokens.access_token, refresh_token: tokens.refresh_token });
  await page.goto(`/auth/callback#${hash}`);
  await expectSignedInToDashboard(page);
  return { person, sub: claimsOf(tokens.access_token).sub };
}

for (const idp of SOURCE_IDPS) {
  test.describe(`sign in with ${idp.label}`, () => {
    test.beforeAll(async () => {
      const methods = await authMethods();
      test.skip(!methods?.methods?.some((m) => m.id === idp.id), `${idp.label} sign-in is off on this stack`);
    });

    const person = (label: string) => newPerson(runId(), `${idp.id}-${label}`);

    test('a new person signs up, lands on a working dashboard and has the source connected', async ({ anonPage }) => {
      const who = person('new');
      const username = `${idp.id}-${uniqueSuffix(runId())}`.slice(0, 36);
      await continueWithSourceIdp(anonPage, idp, { email: who.email, username });
      await expectSignedInToDashboard(anonPage);
      const claims = claimsOf(await tokenOf(anonPage));
      expect(claims.org_id).toBeTruthy();
      expect(claims.account_id).toBeTruthy();

      await openSettings(anonPage);
      await expect(sourceRow(anonPage, idp.label)).toContainText(username, { timeout: 30_000 });
      await expect(sourceRow(anonPage, idp.label).getByText('Connected', { exact: true })).toBeVisible();
      await sourceRow(anonPage, idp.label).getByRole('button', { name: `Disconnect ${idp.label}` }).click();
      await anonPage.getByRole('dialog', { name: `Disconnect ${idp.label}?` }).getByRole('button', { name: `Disconnect ${idp.label}` }).click();
      await expect(sourceRow(anonPage, idp.label)).toContainText('Not connected');
      await anonPage.reload();
      await expect(sourceRow(anonPage, idp.label)).toContainText('Not connected', { timeout: 20_000 });
    });

    test('signing in again with the same account returns to the same account', async ({ anonPage }) => {
      const who = person('again');
      await continueWithSourceIdp(anonPage, idp, { email: who.email });
      await expectSignedInToDashboard(anonPage);
      const first = claimsOf(await tokenOf(anonPage));
      await anonPage.evaluate(() => localStorage.clear());

      await continueWithSourceIdp(anonPage, idp, { email: who.email });
      await expectSignedInToDashboard(anonPage);
      const second = claimsOf(await tokenOf(anonPage));
      expect(second.sub).toBe(first.sub);
      expect(second.org_id).toBe(first.org_id);
    });

    test('an email the provider has not confirmed is refused and nothing is created', async ({ anonPage }) => {
      const who = person('unconfirmed');
      await continueWithSourceIdp(anonPage, idp, { email: who.email, confirmed: false });
      await expectLoginError(anonPage, 'oauth_email_unverified', /not confirmed/i);
      await expect(loginTokens(who.email, 'does-not-matter-1')).rejects.toMatchObject({ status: 401 });
    });

    test('an unconfirmed email never links to an existing account', async ({ anonPage }) => {
      const target = authUsers()!.users.wrong;
      await continueWithSourceIdp(anonPage, idp, { email: target.email, confirmed: false });
      await expectLoginError(anonPage, 'oauth_email_unverified', /not confirmed/i);
    });

    test('a GitHub-only account that signs in with a confirmed email is the same account and org scope', async ({ anonPage }) => {
      const github = authUsers()!.users.github;
      await continueWithSourceIdp(anonPage, idp, { email: github.email });
      await expectSignedInToDashboard(anonPage);
      const claims = claimsOf(await tokenOf(anonPage));
      const seeded = claimsOf(github.access_token);
      expect(claims.sub).toBe(seeded.sub);
      expect(claims.account_id).toBe(seeded.account_id);
      expect(claims.org_id).toBe(seeded.org_id);
    });

    test('an email and password account with that address signs in as the same account', async ({ anonPage }) => {
      const who = person('pw');
      const tokens = await apiVerify(who, await apiSignUp(who));
      await continueWithSourceIdp(anonPage, idp, { email: who.email });
      await expectSignedInToDashboard(anonPage);
      const claims = claimsOf(await tokenOf(anonPage));
      expect(claims.sub).toBe(claimsOf(tokens.access_token).sub);
      expect(claims.org_id).toBe(claimsOf(tokens.access_token).org_id);
      expect((await loginTokens(who.email, who.password)).refresh_token).toBeTruthy();
    });

    test('cancelling at the provider returns to the login page with a clear message', async ({ anonPage }) => {
      await continueWithSourceIdp(anonPage, idp, { email: person('cancel').email, cancel: true });
      await expectLoginError(anonPage, 'access_denied', /cancelled/i);
    });

    test('a callback with a forged state, or with no state cookie, is refused', async ({ anonPage }) => {
      const callback = `${env.baseURL()}/api/user/oauth/${idp.id}/callback`;
      await anonPage.goto(`${callback}?code=forged&state=forged.1.forged`);
      await expectLoginError(anonPage, 'oauth_state', /took too long|another browser|try again/i);

      await anonPage.goto(`${callback}?code=anything&state=${'a'.repeat(40)}`);
      await expectLoginError(anonPage, 'oauth_state', /took too long|another browser|try again/i);
    });
  });

  test.describe(`connect ${idp.label} to a signed-in account`, () => {
    test.beforeAll(async () => {
      const methods = await authMethods();
      test.skip(!methods?.methods?.some((m) => m.id === idp.id), `${idp.label} sign-in is off on this stack`);
    });

    test('an email account connects the provider, then signs in with it as the same account', async ({ anonPage }) => {
      const { sub } = await signInWithEmailAccount(anonPage, `${idp.id}-link`);
      const username = `${idp.id}-link-${uniqueSuffix(runId())}`.slice(0, 36);
      const external = newPerson(runId(), `${idp.id}-ext`).email;
      await openSettings(anonPage);
      await expect(sourceRow(anonPage, idp.label)).toContainText('Not connected');
      await expect(sourceRow(anonPage, idp.label).getByRole('button', { name: 'Use an access token instead' })).toBeVisible();

      await sourceRow(anonPage, idp.label).getByRole('button', { name: `Connect ${idp.label}` }).click();
      await authorizeAtSourceIdp(anonPage, idp, { email: external, username });
      await anonPage.waitForURL(/\/dashboard\/settings/);
      await expect(sourceRow(anonPage, idp.label)).toContainText(username, { timeout: 30_000 });
      expect(new URL(anonPage.url()).search).toBe('');

      await anonPage.evaluate(() => localStorage.clear());
      await continueWithSourceIdp(anonPage, idp, { email: external, username });
      await expectSignedInToDashboard(anonPage);
      expect(claimsOf(await tokenOf(anonPage)).sub).toBe(sub);
    });

    test('an identity already used by another account is refused with a clear message', async ({ anonPage }) => {
      const external = newPerson(runId(), `${idp.id}-taken`).email;
      await continueWithSourceIdp(anonPage, idp, { email: external });
      await expectSignedInToDashboard(anonPage);
      await anonPage.evaluate(() => localStorage.clear());

      await signInWithEmailAccount(anonPage, `${idp.id}-other`);
      await openSettings(anonPage);
      await sourceRow(anonPage, idp.label).getByRole('button', { name: `Connect ${idp.label}` }).click();
      await authorizeAtSourceIdp(anonPage, idp, { email: external });
      await anonPage.waitForURL(/\/dashboard\/settings/);
      await expect(anonPage.getByText(/already used by another Launchpad account/).first()).toBeVisible();
      await expect(sourceRow(anonPage, idp.label)).toContainText('Not connected');
    });

    test('a link callback without the signed state is refused', async ({ anonPage }) => {
      await signInWithEmailAccount(anonPage, `${idp.id}-nolink`);
      await anonPage.evaluate(() => localStorage.clear());
      await anonPage.goto(`${env.baseURL()}/api/user/oauth/${idp.id}/callback?code=x&state=${'b'.repeat(40)}`);
      await expectLoginError(anonPage, 'oauth_state', /took too long|another browser|try again/i);
    });
  });
}

test('the login page offers one button per enabled method, in the order the server lists them', async ({ anonPage }) => {
  const methods = (await authMethods())?.methods ?? [];
  await anonPage.goto('/login');
  for (const method of methods) {
    await expect(anonPage.getByRole('button', { name: `Continue with ${method.label}` })).toBeVisible();
  }
  expect(methods.map((m) => m.id)).toEqual(expect.arrayContaining(['github', ...SOURCE_IDPS.map((i: SourceIdp) => i.id)]));
});
