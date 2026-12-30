import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { pageApi } from '../support/page-api.ts';
import type { Page } from '@playwright/test';

// The demo stack lists hello-launchpad (Dockerfile, port 8080) and storefront (Dockerfile, port 3000,
// .env.example naming DATABASE_URL and SESSION_SECRET).
const DEPLOY = { name: 'Deploy', exact: true } as const;

async function pickRepo(page: Page, query: string) {
  await page.goto('/dashboard/applications/new');
  await page.getByRole('combobox', { name: /search your repositories/i }).fill(query);
  await page.getByRole('option', { name: new RegExp(query) }).first().click();
  await expect(page.getByRole('heading', { name: 'Detected plan' })).toBeVisible();
}

// A deploy in flight refuses deletion (409) until it settles.
async function removeApp(page: Page, appId: string | undefined) {
  if (!appId) return;
  await expect
    .poll(() => pageApi(page, `/applications/${appId}/`, { method: 'DELETE' }).then(() => 'deleted', (e: Error) => e.message.slice(0, 3)), { timeout: 240_000, intervals: [3_000] })
    .toBe('deleted');
}

test('a repository and one click deploy it: the plan is detected, nothing else is asked', async ({ page, guard }) => {
  guard.allowResponse(409, /\/api\/applications\/[0-9a-f-]{36}\/?$/);
  let appId: string | undefined;
  try {
    await pickRepo(page, 'hello');
    const plan = page.getByRole('region', { name: 'Detected plan' });
    await expect(plan.getByText('Dockerfile at Dockerfile')).toBeVisible();
    await expect(plan.getByText('8080', { exact: true })).toBeVisible();
    await expect(plan.getByLabel('App name')).toHaveValue('hello-launchpad');
    await expect(page.getByRole('switch', { name: /redeploy on every push/i })).toHaveAttribute('aria-checked', 'true');
    await expect(page.getByRole('button', { name: /^Advanced settings/ })).toHaveAttribute('aria-expanded', 'false');
    await expect(page.getByLabel(/^port/i)).toBeHidden();
    await expect(page.getByRole('button', { name: 'Deploy', exact: true })).toBeEnabled();
    await expectAccessible(page, 'one-screen deploy');

    // Only the name changes, so the run cannot collide with an app the seed already made.
    await plan.getByLabel('App name').fill(`e2e-one-${Date.now().toString(36)}`);
    await page.getByRole('button', DEPLOY).click();
    await expect(page).toHaveURL(/\/dashboard\/applications\/[0-9a-f-]{36}$/, { timeout: 30_000 });
    appId = page.url().split('/').pop();

    await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
    const status = async () => (await pageApi<{ status: string }>(page, `/applications/${appId}/`)).status;
    await expect.poll(status, { timeout: 180_000, intervals: [2_000] }).toBe('ACTIVE');
    await expect(page.getByRole('region', { name: /is live$/ })).toBeVisible({ timeout: 30_000 });
    await expect(page.getByRole('button', { name: 'Copy URL' })).toBeVisible();
    await expect(page.getByRole('region', { name: 'Next steps' })).toBeVisible();
    await expectAccessible(page, 'live hero and next steps');
  } finally {
    await removeApp(page, appId);
  }
});

test('a pasted .env fills the variables, the names the repository asks for are marked Needed, secrets stay masked', async ({ page, guard }) => {
  guard.allowResponse(409, /\/api\/applications\/[0-9a-f-]{36}\/?$/);
  let appId: string | undefined;
  try {
    await pickRepo(page, 'storefront');
    const plan = page.getByRole('region', { name: 'Detected plan' });
    await expect(plan.getByText(/DATABASE_URL, SESSION_SECRET/)).toBeVisible();
    await page.getByRole('button', { name: /^Advanced settings/ }).click();
    await expect(page.getByText('Needed', { exact: true })).toHaveCount(2);

    await page.getByRole('textbox', { name: 'Paste a .env file' }).fill([
      '# production',
      'export DATABASE_URL="postgres://app:s3cret@db.internal:5432/app"',
      "SESSION_SECRET='abc 123'",
      'LOG_LEVEL=info # quiet',
      'FEATURE_FLAGS=',
    ].join('\n'));
    await page.getByRole('button', { name: 'Add variables' }).click();

    await expect(page.getByText('Needed', { exact: true })).toHaveCount(0);
    await expect(page.getByLabel(/^Variable name, row/)).toHaveCount(4);
    await expect(page.getByLabel('Value, row 1', { exact: true })).toHaveAttribute('type', 'password');
    await expect(page.getByLabel('Value, row 2', { exact: true })).toHaveAttribute('type', 'password');
    await expect(page.getByLabel('Value, row 3', { exact: true })).toHaveAttribute('type', 'text');
    await expect(page.getByLabel('Value, row 3', { exact: true })).toHaveValue('info');
    await page.getByRole('button', { name: 'Show value, row 2' }).click();
    await expect(page.getByLabel('Value, row 2', { exact: true })).toHaveValue('abc 123');
    await expectAccessible(page, 'advanced settings with variables');

    await plan.getByLabel('App name').fill(`e2e-env-${Date.now().toString(36)}`);
    await page.getByRole('button', DEPLOY).click();
    await expect(page).toHaveURL(/\/dashboard\/applications\/[0-9a-f-]{36}$/, { timeout: 30_000 });
    appId = page.url().split('/').pop();
    const app = await pageApi<{ envs: Record<string, string> }>(page, `/applications/${appId}/`);
    expect(Object.keys(app.envs).sort()).toEqual(['DATABASE_URL', 'LOG_LEVEL', 'SESSION_SECRET']);
    expect(app.envs.LOG_LEVEL).toBe('info');
  } finally {
    await removeApp(page, appId);
  }
});

test('the plan holds back Deploy with the reason when the name is not valid', async ({ page }) => {
  await pickRepo(page, 'hello');
  const name = page.getByRole('region', { name: 'Detected plan' }).getByLabel('App name');
  await name.fill('-bad-');
  await expect(page.getByRole('button', { name: 'Deploy', exact: true })).toBeDisabled();
  await expect(page.getByText(/Give the app a name/)).toBeVisible();
});

test('the one-screen deploy fits a phone with no sideways scroll', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await pickRepo(page, 'hello');
  await page.getByRole('button', { name: /^Advanced settings/ }).click();
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'wizard scrolls sideways at 390 px').toBeLessThanOrEqual(0);
  await expectAccessible(page, 'one-screen deploy at 390 px');
});
