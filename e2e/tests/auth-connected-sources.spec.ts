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

const sources = (page: Page) => page.getByRole('list', { name: 'Connected accounts' });
const sourceRow = (page: Page, label: string): Locator =>
  sources(page).getByRole('listitem').filter({ has: page.getByText(label, { exact: true }) });

async function openSettings(page: Page) {
  await page.goto('/dashboard/settings');
  await expect(page.getByRole('heading', { name: 'Connected accounts' })).toBeVisible();
  await expect(sources(page)).toBeVisible();
}

async function disconnect(page: Page, label: string) {
  await sourceRow(page, label).getByRole('button', { name: `Disconnect ${label}` }).click();
  await page.getByRole('dialog', { name: `Disconnect ${label}?` }).getByRole('button', { name: `Disconnect ${label}` }).click();
}

async function connectWithToken(page: Page, label: string, token: string) {
  const row = sourceRow(page, label);
  const instead = row.getByRole('button', { name: 'Use an access token instead' });
  if (await instead.count()) await instead.click();
  else await row.getByRole('button', { name: `Connect ${label}` }).click();
  const form = row.getByRole('form', { name: `Connect ${label} with an access token` });
  await form.getByLabel('Access token').fill(token);
  await form.getByRole('button', { name: `Connect ${label}` }).click();
  await expect(row.getByText('Connected', { exact: true })).toBeVisible({ timeout: 20_000 });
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
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(login, { timeout: 20_000 });
    expect(new URL(anonPage.url()).search).toBe('');

    await signOutLocally(anonPage);
    await continueWithGithub(anonPage, { login, email: `${login}@gh.example`, verified: true });
    await expectSignedInToDashboard(anonPage);
    expect(claimsOf(await tokenOf(anonPage)).sub).toBe(sub);

    await openSettings(anonPage);
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(login, { timeout: 20_000 });
    await disconnect(anonPage, 'GitHub');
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
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(login, { timeout: 20_000 });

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
    await expect(sourceRow(anonPage, 'GitHub')).toContainText(login, { timeout: 20_000 });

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

    await connectWithToken(anonPage, 'GitLab', 'glpat-e2e-demo-token-0000');
    await expect(gitlab).toContainText('Connected');

    await disconnect(anonPage, 'GitLab');
    await expect(gitlab).toContainText('Not connected');
  });

  test('the repository picker merges every connected source, labels rows and filters by source', async ({ page }) => {
    await openSettings(page);
    const gitlab = sourceRow(page, 'GitLab');
    test.skip((await gitlab.count()) === 0, 'SOURCE_PROVIDERS_ENABLED is off on this stack');
    if (await gitlab.getByRole('button', { name: 'Disconnect GitLab' }).count()) await disconnect(page, 'GitLab');
    await connectWithToken(page, 'GitLab', 'glpat-e2e-demo-token-0000');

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
    await disconnect(page, 'GitLab');
    await expect(sourceRow(page, 'GitLab')).toContainText('Not connected');
  });

  test('the repository picker works from the keyboard, shows source counts and says when nothing matches', async ({ page }) => {
    await openSettings(page);
    const gitlab = sourceRow(page, 'GitLab');
    test.skip((await gitlab.count()) === 0, 'SOURCE_PROVIDERS_ENABLED is off on this stack');
    if ((await gitlab.getByRole('button', { name: 'Disconnect GitLab' }).count()) === 0) {
      await connectWithToken(page, 'GitLab', 'glpat-e2e-demo-token-0000');
    }

    await page.goto('/dashboard/applications/new');
    const combobox = page.getByRole('combobox', { name: 'Search your repositories' });
    await expect(page.getByRole('option').first()).toBeVisible({ timeout: 20_000 });
    await expect(page.getByRole('group', { name: 'Source' }).getByRole('button', { name: /^All \d+/ })).toBeVisible();

    await combobox.focus();
    await page.keyboard.press('ArrowDown');
    const active = await combobox.getAttribute('aria-activedescendant');
    expect(active).toBeTruthy();
    await expect(page.locator(`[id="${active}"]`)).toHaveAttribute('data-active', 'true');
    await page.keyboard.press('Enter');
    await expect(page.getByRole('option', { selected: true })).toHaveCount(1);

    await combobox.fill('zzz-no-such-repository');
    await expect(page.getByText(/No repository matches/)).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(combobox).toHaveValue('');

    await openSettings(page);
    await disconnect(page, 'GitLab');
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
