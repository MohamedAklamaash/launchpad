import type { Locator, Page } from '@playwright/test';
import { test, expect } from '../support/fixtures.ts';
import { expectSignedInToDashboard, uniqueSuffix } from '../support/auth-flows.ts';
import { authUsers, mailEnabled } from '../support/mail.ts';
import { authorizeAtGithub, continueWithGithub, githubIdpEnabled } from '../support/github-idp.ts';
import { continueWithGoogle, googleIdpEnabled } from '../support/google-idp.ts';
import { apiSignUp, apiVerify, claimsOf, newPerson } from '../support/signup.ts';

test.skip(
  !mailEnabled() || !authUsers() || !githubIdpEnabled() || !googleIdpEnabled(),
  'needs the e2e mail sink, seeded auth users and the fake GitHub and Google IdPs (e2e/stack)',
);

const runId = () => authUsers()!.run_id;
const tokenOf = async (page: Page) => (await page.evaluate(() => localStorage.getItem('access_token')))!;

async function signInWithEmailAccount(page: Page, label: string) {
  const person = newPerson(runId(), label);
  const tokens = await apiVerify(person, await apiSignUp(person));
  const hash = new URLSearchParams({ access_token: tokens.access_token, refresh_token: tokens.refresh_token });
  await page.goto(`/auth/callback#${hash}`);
  await expectSignedInToDashboard(page);
  return { person, sub: claimsOf(tokens.access_token).sub };
}

async function signOutLocally(page: Page) {
  await page.evaluate(() => localStorage.clear());
  await page.goto('about:blank');
}

const sources = (page: Page) => page.getByRole('list', { name: 'Connected sources' });
const sourceRow = (page: Page, label: string): Locator =>
  sources(page).getByRole('listitem').filter({ has: page.getByText(label, { exact: true }) });

async function openTokenDialog(row: Locator, label: string) {
  const useToken = row.getByRole('button', { name: `Use a token for ${label}` });
  const button = (await useToken.count()) > 0 ? useToken : row.getByRole('button', { name: `Connect ${label}` });
  await button.click();
}

async function openSettings(page: Page) {
  await page.goto('/dashboard/settings');
  await expect(page.getByRole('heading', { name: 'Connected sources' })).toBeVisible();
  await expect(sources(page)).toBeVisible();
}

const githubLogin = (label: string) => `octo-${label}-${uniqueSuffix(runId())}`.toLowerCase().slice(0, 36);

async function connectGithub(page: Page, login: string) {
  await sourceRow(page, 'GitHub').getByRole('button', { name: 'Connect GitHub' }).click();
  await authorizeAtGithub(page, { login, email: `${login}@gh.example`, verified: true });
  await page.waitForURL(/\/dashboard\/settings/);
}

test.describe('connected sources', () => {
  test('GitHub is offered to an email account, not connected yet', async ({ anonPage }) => {
    await signInWithEmailAccount(anonPage, 'cs-list');
    await openSettings(anonPage);

    await expect(sourceRow(anonPage, 'GitHub')).toContainText('Not connected');
    await expect(sourceRow(anonPage, 'GitHub').getByRole('button', { name: 'Connect GitHub' })).toBeVisible();
  });

  test('an email and password account connects GitHub, signs in with GitHub as the same account, and disconnects', async ({ anonPage }) => {
    const { sub } = await signInWithEmailAccount(anonPage, 'cs-pw');
    const login = githubLogin('pw');
    await openSettings(anonPage);

    await connectGithub(anonPage, login);
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(`Connected as ${login}`, { timeout: 20_000 });
    expect(new URL(anonPage.url()).search).toBe('');

    await signOutLocally(anonPage);
    await continueWithGithub(anonPage, { login, email: `${login}@gh.example`, verified: true });
    await expectSignedInToDashboard(anonPage);
    expect(claimsOf(await tokenOf(anonPage)).sub).toBe(sub);

    await openSettings(anonPage);
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(`Connected as ${login}`, { timeout: 20_000 });
    await sourceRow(anonPage, 'GitHub').getByRole('button', { name: 'Disconnect GitHub' }).click();
    await expect(sourceRow(anonPage, 'GitHub')).toContainText('Not connected');
    await anonPage.reload();
    await expect(sourceRow(anonPage, 'GitHub')).toContainText('Not connected', { timeout: 20_000 });
  });

  test('a Google account connects a GitHub whose email differs and stays one account', async ({ anonPage }) => {
    const email = newPerson(runId(), 'cs-google').email;
    await continueWithGoogle(anonPage, { email, name: 'Gina Google' });
    await expectSignedInToDashboard(anonPage);
    const sub = claimsOf(await tokenOf(anonPage)).sub;
    const login = githubLogin('google');
    await openSettings(anonPage);

    await connectGithub(anonPage, login);
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(`Connected as ${login}`, { timeout: 20_000 });

    await signOutLocally(anonPage);
    await continueWithGithub(anonPage, { login, email: `${login}@gh.example`, verified: true });
    await expectSignedInToDashboard(anonPage);
    expect(claimsOf(await tokenOf(anonPage)).sub).toBe(sub);
  });

  test('a GitHub account already used by another Launchpad account is refused with a plain message', async ({ anonPage }) => {
    const login = githubLogin('shared');
    await signInWithEmailAccount(anonPage, 'cs-first');
    await openSettings(anonPage);
    await connectGithub(anonPage, login);
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(`Connected as ${login}`, { timeout: 20_000 });

    await signOutLocally(anonPage);
    await signInWithEmailAccount(anonPage, 'cs-second');
    await openSettings(anonPage);
    await connectGithub(anonPage, login);

    await expect(anonPage.getByText('already used by another Launchpad account').first()).toBeVisible();
    await expect(sourceRow(anonPage, 'GitHub')).toContainText('Not connected');
  });

  test('cancelling at GitHub connects nothing', async ({ anonPage }) => {
    await signInWithEmailAccount(anonPage, 'cs-cancel');
    await openSettings(anonPage);

    await sourceRow(anonPage, 'GitHub').getByRole('button', { name: 'Connect GitHub' }).click();
    await authorizeAtGithub(anonPage, { login: 'unused', cancel: true });

    await anonPage.waitForURL(/\/dashboard\/settings/);
    await expect(anonPage.getByText(/you cancelled at GitHub/).first()).toBeVisible();
    await expect(sourceRow(anonPage, 'GitHub')).toContainText('Not connected');
  });

  test('a link callback without the state cookie connects nothing', async ({ anonPage }) => {
    await signInWithEmailAccount(anonPage, 'cs-forged');
    await anonPage.goto('/api/user/callback/link?code=forged&state=forged.1.2.3');

    await anonPage.waitForURL(/\/dashboard\/settings/);
    await expect(anonPage.getByText(/took too long|another browser/).first()).toBeVisible();
    await expect(sourceRow(anonPage, 'GitHub')).toContainText('Not connected');
  });

  test('a token provider connects and disconnects from the same list', async ({ anonPage }) => {
    await signInWithEmailAccount(anonPage, 'cs-gitlab');
    await openSettings(anonPage);
    const gitlab = sourceRow(anonPage, 'GitLab');
    test.skip((await gitlab.count()) === 0, 'SOURCE_PROVIDERS_ENABLED is off on this stack');

    await openTokenDialog(gitlab, 'GitLab');
    const dialog = anonPage.getByRole('dialog');
    await dialog.getByLabel('Access token').fill('glpat-e2e-demo-token-0000');
    await dialog.getByRole('button', { name: 'Connect GitLab' }).click();
    await expect(gitlab).toContainText('Connected as', { timeout: 20_000 });

    await gitlab.getByRole('button', { name: 'Disconnect GitLab' }).click();
    await expect(gitlab).toContainText('Not connected');
  });

  test('the repository picker merges every connected source, labels rows and filters by source', async ({ page }) => {
    await openSettings(page);
    const gitlab = sourceRow(page, 'GitLab');
    test.skip((await gitlab.count()) === 0, 'SOURCE_PROVIDERS_ENABLED is off on this stack');
    if (await gitlab.getByRole('button', { name: 'Disconnect GitLab' }).count()) {
      await gitlab.getByRole('button', { name: 'Disconnect GitLab' }).click();
    }
    await openTokenDialog(gitlab, 'GitLab');
    await page.getByRole('dialog').getByLabel('Access token').fill('glpat-e2e-demo-token-0000');
    await page.getByRole('dialog').getByRole('button', { name: 'Connect GitLab' }).click();
    await expect(gitlab).toContainText('Connected as', { timeout: 20_000 });

    await page.goto('/dashboard/applications/new');
    const sourceFilter = page.getByRole('group', { name: 'Source' });
    await expect(sourceFilter).toBeVisible({ timeout: 20_000 });
    await expect(sourceFilter.getByRole('button', { name: 'GitHub' })).toBeVisible();
    await expect(sourceFilter.getByRole('button', { name: 'GitLab' })).toBeVisible();
    await expect(page.getByRole('option', { name: /hello-launchpad/ }).first()).toBeVisible();

    await sourceFilter.getByRole('button', { name: 'GitLab' }).click();
    await expect(sourceFilter.getByRole('button', { name: 'GitLab' })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('option').filter({ hasText: 'GitHub' })).toHaveCount(0);

    await openSettings(page);
    await sourceRow(page, 'GitLab').getByRole('button', { name: 'Disconnect GitLab' }).click();
    await expect(sourceRow(page, 'GitLab')).toContainText('Not connected');
  });

  test('a legacy GitHub account with no account id signs in with Google as its own row', async ({ anonPage }) => {
    const legacy = authUsers()!.users.legacy;
    test.skip(!legacy, 'this stack was seeded without the legacy account');

    await continueWithGoogle(anonPage, { email: legacy.email, name: 'Legacy Person' });
    await expectSignedInToDashboard(anonPage);

    const claims = claimsOf(await tokenOf(anonPage));
    expect(claims.sub).toBe(claimsOf(legacy.access_token).sub);
    expect(claims.account_id).toBeTruthy();
  });
});
