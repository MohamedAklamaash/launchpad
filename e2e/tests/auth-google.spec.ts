import type { Page } from '@playwright/test';
import { test, expect } from '../support/fixtures.ts';
import { api } from '../support/api.ts';
import { env } from '../support/env.ts';
import { expectSignedInToDashboard, loginTokens } from '../support/auth-flows.ts';
import { authUsers, mailEnabled } from '../support/mail.ts';
import { continueWithGoogle, expectLoginError, googleIdpEnabled, type IdpFault } from '../support/google-idp.ts';
import { apiSignUp, apiVerify, authMethods, claimsOf, newPerson, organizationIds } from '../support/signup.ts';

test.skip(!mailEnabled() || !authUsers() || !googleIdpEnabled(), 'needs the e2e mail sink, seeded auth users and the fake Google IdP (e2e/stack)');

const runId = () => authUsers()!.run_id;

test.beforeAll(async () => {
  const methods = await authMethods();
  test.skip(!methods?.google, 'GOOGLE_SIGNIN_ENABLED is off on this stack');
});

const tokenOf = async (page: Page) => (await page.evaluate(() => localStorage.getItem('access_token')))!;
const googleEmail = (label: string) => newPerson(runId(), label).email;

test.describe('sign in with Google', () => {
  test('a new person signs in and lands on a working dashboard', async ({ anonPage }) => {
    const email = googleEmail('g-new');
    await continueWithGoogle(anonPage, { email, name: 'Gina Google' });
    await expectSignedInToDashboard(anonPage);

    const token = await tokenOf(anonPage);
    expect(claimsOf(token).org_id).toBeTruthy();
    expect(claimsOf(token).account_id).toBeTruthy();
    expect((await organizationIds(token)).length).toBeGreaterThan(0);
  });

  test('signing in again with the same Google account returns to the same account', async ({ anonPage }) => {
    const email = googleEmail('g-again');
    await continueWithGoogle(anonPage, { email, sub: `sub-${email}` });
    await expectSignedInToDashboard(anonPage);
    const first = claimsOf(await tokenOf(anonPage));
    await anonPage.evaluate(() => localStorage.clear());

    await continueWithGoogle(anonPage, { email, sub: `sub-${email}` });
    await expectSignedInToDashboard(anonPage);
    const second = claimsOf(await tokenOf(anonPage));
    expect(second.sub).toBe(first.sub);
    expect(second.org_id).toBe(first.org_id);
  });

  test('an email Google reports as unverified is refused and nothing is created', async ({ anonPage }) => {
    const email = googleEmail('g-unverified');
    await continueWithGoogle(anonPage, { email, verified: false });
    await expectLoginError(anonPage, 'google_email_unverified', /not verified/i);
    await expect(loginTokens(email, 'does-not-matter-1')).rejects.toMatchObject({ status: 401 });
  });

  const faults: [IdpFault, string][] = [
    ['wrong_audience', 'an ID token issued to another client'],
    ['expired', 'an expired ID token'],
    ['bad_signature', 'an ID token signed by an unknown key'],
    ['wrong_issuer', 'an ID token from another issuer'],
  ];
  for (const [fault, label] of faults) {
    test(`${label} is rejected`, async ({ anonPage }) => {
      await continueWithGoogle(anonPage, { email: googleEmail(`g-${fault}`), fault });
      await anonPage.waitForURL(/\/login\?error=/, { timeout: 30_000 });
      expect(new URL(anonPage.url()).searchParams.get('error')).toBe('oauth_failed');
      expect(await anonPage.evaluate(() => localStorage.getItem('access_token'))).toBeNull();
    });
  }

  test('an ID token with the wrong nonce is rejected as a state failure', async ({ anonPage }) => {
    await continueWithGoogle(anonPage, { email: googleEmail('g-nonce'), fault: 'wrong_nonce' });
    await expectLoginError(anonPage, 'oauth_state', /took too long|another browser|try again/i);
  });

  test('cancelling at Google returns to the login page with a clear message', async ({ anonPage }) => {
    await continueWithGoogle(anonPage, { email: googleEmail('g-cancel'), cancel: true });
    await expectLoginError(anonPage, 'access_denied', /cancelled/i);
  });

  test('a callback with a forged state is refused', async ({ anonPage }) => {
    await anonPage.goto(`${env.baseURL()}/api/user/google/callback?code=forged&state=forged.1.forged`);
    await expectLoginError(anonPage, 'oauth_state', /took too long|another browser|try again/i);
  });

  test('a callback without any state cookie is refused even with a plausible state', async ({ anonPage }) => {
    await continueWithGoogle(anonPage, { email: googleEmail('g-cookie'), cancel: true });
    await anonPage.waitForURL(/\/login\?error=/);
    await anonPage.context().clearCookies();
    await anonPage.goto(`${env.baseURL()}/api/user/google/callback?code=anything&state=${'a'.repeat(40)}`);
    await expectLoginError(anonPage, 'oauth_state', /took too long|another browser|try again/i);
  });
});

test.describe('one human, several ways in', () => {
  test('email and password then Google with the same address: one account, one organization scope', async ({ anonPage }) => {
    const person = newPerson(runId(), 'link');
    const password = await apiVerify(person, await apiSignUp(person));
    const created = await api<{ id?: string; organization_id?: string }>('/organizations', { token: password.access_token, body: { name: `Link Org ${person.userName}`.slice(0, 60) } });

    await continueWithGoogle(anonPage, { email: person.email, name: person.userName });
    await expectSignedInToDashboard(anonPage);
    const google = await tokenOf(anonPage);

    const a = claimsOf(password.access_token);
    const b = claimsOf(google);
    expect(b.account_id).toBe(a.account_id);
    expect(b.sub).toBe(a.sub);
    expect(b.org_id).toBe(a.org_id);
    const googleOrgs = await organizationIds(google);
    expect(googleOrgs).toEqual(await organizationIds(password.access_token));
    expect(googleOrgs).toContain((created.id ?? created.organization_id)!);
    expect((await loginTokens(person.email, person.password)).refresh_token).toBeTruthy();
  });

  test('a GitHub-only account that signs in with Google (verified email) is the same account and org scope', async ({ anonPage }) => {
    const github = authUsers()!.users.github;
    await continueWithGoogle(anonPage, { email: github.email, name: github.user_name });
    await expectSignedInToDashboard(anonPage);
    const google = claimsOf(await tokenOf(anonPage));
    const seeded = claimsOf(github.access_token);
    expect(google.sub).toBe(seeded.sub);
    expect(google.account_id).toBe(seeded.account_id);
    expect(google.org_id).toBe(seeded.org_id);
  });

  test('an unverified Google email never links to an existing account', async ({ anonPage }) => {
    const target = authUsers()!.users.wrong;
    await continueWithGoogle(anonPage, { email: target.email, verified: false });
    await expectLoginError(anonPage, 'google_email_unverified', /not verified/i);
  });

  test('pre-hijack: an unverified sign-up for the victim address is dead once the victim signs in with Google', async ({ anonPage }) => {
    const victim = newPerson(runId(), 'victim');
    const attackerCode = await apiSignUp(victim);

    await continueWithGoogle(anonPage, { email: victim.email, name: 'The Real Victim' });
    await expectSignedInToDashboard(anonPage);
    const victimClaims = claimsOf(await tokenOf(anonPage));
    expect(victimClaims.account_id).toBeTruthy();

    await expect(loginTokens(victim.email, victim.password)).rejects.toMatchObject({ status: 401 });
    await expect(apiVerify(victim, attackerCode)).rejects.toMatchObject({ status: 400 });
    await expect(loginTokens(victim.email, victim.password)).rejects.toMatchObject({ status: 401 });
  });
});
