import type { Page } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';

const accounts = (page: Page) => page.getByRole('list', { name: 'Connected accounts' });
const row = (page: Page, label: string) => accounts(page).getByRole('listitem').filter({ has: page.getByText(label, { exact: true }) });

// The stack turns GitLab and Bitbucket OAuth on, where Connect leaves for the provider. These cases are about the
// token path (offered as "Use an access token instead", and the only way when OAuth is off), so serve capabilities
// without the OAuth entry and the Connect buttons open the token form directly.
async function tokenOnly(page: Page) {
  await page.route('**/api/infrastructures/capabilities', async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    if (Array.isArray(body.source_providers)) {
      body.source_providers = body.source_providers.map((p: Record<string, unknown>) => (p.connect ? { ...p, oauth: null } : p));
    }
    await route.fulfill({ response, json: body });
  });
}

async function openToken(page: Page, label: string) {
  await tokenOnly(page);
  await page.route('**/api/applications/sources/connections', (route) =>
    route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ connections: [] }) }));
  await page.goto('/dashboard/settings');
  await expect(accounts(page)).toBeVisible();
  const item = row(page, label);
  test.skip((await item.count()) === 0, 'SOURCE_PROVIDERS_ENABLED is off on this stack');
  await item.getByRole('button', { name: `Connect ${label}` }).click();
  return item.getByRole('form', { name: `Connect ${label} with an access token` });
}

test.describe('creating an access token, step by step', () => {
  test('GitLab: numbered steps, the token page on the server you type, scopes, name and safety note', async ({ page }) => {
    const form = await openToken(page, 'GitLab');
    const steps = form.getByRole('list', { name: 'How to create a GitLab token' });
    await expect(steps.locator(':scope > li')).toHaveCount(6);
    await expect(steps).toContainText('Name it Launchpad');
    await expect(steps).toContainText('90 days is a reasonable start');
    await expect(steps).toContainText('shows it once');
    await expect(steps).toContainText('Generate token, then Legacy token. Do not use Generate fine-grained token');
    await expect(steps.getByText('api', { exact: true })).toBeVisible();
    await expect(form).toContainText('seals the token at rest and never shows it again');
    await expect(form).toContainText('revoke it at GitLab at any time');

    const link = steps.getByRole('link', { name: /your GitLab access tokens page/ });
    await expect(link).toHaveAttribute('href', 'https://gitlab.com/-/user_settings/personal_access_tokens');
    await expect(link).toHaveAttribute('target', '_blank');
    await expect(link).toHaveAttribute('rel', /noopener/);

    await form.getByLabel('Self-managed server address').fill('https://git.example.com');
    await expect(link).toHaveAttribute('href', 'https://git.example.com/-/user_settings/personal_access_tokens');
    await expectAccessible(page, 'settings: GitLab token how-to');
  });

  test('Bitbucket: the Atlassian API token steps and the five scopes', async ({ page }) => {
    const form = await openToken(page, 'Bitbucket');
    const steps = form.getByRole('list', { name: 'How to create a Bitbucket token' });
    await expect(steps.locator(':scope > li')).toHaveCount(6);
    for (const scope of ['read:repository:bitbucket', 'read:pullrequest:bitbucket', 'write:pullrequest:bitbucket', 'read:webhook:bitbucket', 'write:webhook:bitbucket']) {
      await expect(steps.getByText(scope, { exact: true })).toBeVisible();
    }
    await expect(steps).toContainText('Create API token with scopes');
    await expect(steps).toContainText('its Security menu has no API tokens');
    await expect(steps).toContainText('Atlassian account email');
    await expect(steps).toContainText('App authorizations is not the right page');
    await expect(form.getByLabel(/Atlassian account email/)).toBeVisible();
    const link = steps.getByRole('link', { name: /the Atlassian API tokens page/ });
    await expect(link).toHaveAttribute('href', 'https://id.atlassian.com/manage-profile/security/api-tokens');
    await expect(link).toHaveAttribute('rel', /noopener/);
    await expect(form).toContainText('repository access token also works');
    await expectAccessible(page, 'settings: Bitbucket token how-to');
  });

  test('a token without the right scopes is sent back to the scopes step, with what the token has', async ({ page, guard }) => {
    guard.allowResponse(400, /\/sources\/gitlab\/connection/);
    const form = await openToken(page, 'GitLab');
    await page.route('**/api/applications/sources/gitlab/connection', (route) =>
      route.fulfill({
        status: 400,
        contentType: 'application/json',
        body: JSON.stringify({ code: 'missing_scopes', error: 'This token needs the read_api and read_repository scopes (or api). It has: read_user.' }),
      }));
    await form.getByLabel('Access token').fill('glpat-e2e-wrong-scope-0000');
    await form.getByRole('button', { name: 'Connect GitLab' }).click();
    const error = form.getByText(/Go back to step 4/);
    await expect(error).toBeVisible();
    await expect(error).toContainText('It has: read_user.');
  });

  test('a refused token points at the copy, expiry and server address steps', async ({ page, guard }) => {
    guard.allowResponse(400, /\/sources\/gitlab\/connection/);
    const form = await openToken(page, 'GitLab');
    await page.route('**/api/applications/sources/gitlab/connection', (route) =>
      route.fulfill({ status: 400, contentType: 'application/json', body: JSON.stringify({ code: 'invalid_token', error: 'GitLab did not accept this token (status 401).' }) }));
    await form.getByLabel('Access token').fill('glpat-e2e-expired-0000');
    await form.getByRole('button', { name: 'Connect GitLab' }).click();
    await expect(form.getByText(/copied all of it \(step 5\).*expired \(step 3\).*step 1/)).toBeVisible();
  });

  test('the same how-to opens from the picker when no source is connected', async ({ page }) => {
    await tokenOnly(page);
    await page.route('**/api/applications/sources/repos**', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ repositories: [], errors: [], sources: 0 }) }));
    await page.goto('/dashboard/applications/new');
    await expect(page.getByText('No code source is connected')).toBeVisible({ timeout: 20_000 });
    const connect = page.getByRole('button', { name: 'Connect GitLab' });
    test.skip((await connect.count()) === 0, 'SOURCE_PROVIDERS_ENABLED is off on this stack');
    await connect.click();
    await expect(page.getByRole('dialog').getByRole('list', { name: 'How to create a GitLab token' })).toBeVisible();
  });

  test('and from the first-run Connect your code step', async ({ page }) => {
    await tokenOnly(page);
    await page.route('**/api/applications/?infrastructure_id=**', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: '[]' }));
    await page.route('**/api/applications/sources/connections', (route) =>
      route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ connections: [] }) }));
    await page.goto('/dashboard');
    const step = page.getByRole('region', { name: 'Connect your code' });
    await expect(step).toBeVisible({ timeout: 20_000 });
    const connect = step.getByRole('button', { name: 'Connect Bitbucket' });
    test.skip((await connect.count()) === 0, 'SOURCE_PROVIDERS_ENABLED is off on this stack');
    await connect.click();
    await expect(page.getByRole('dialog').getByRole('list', { name: 'How to create a Bitbucket token' })).toBeVisible();
  });
});
