import type { Page } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { pageApi } from '../support/page-api.ts';

const PHONE = { width: 390, height: 844 };
const START = 'node "a b.js"';

// hello-launchpad has a Dockerfile, so the wizard offers only the Start command (it replaces the CMD);
// Install and Build commands are for builds without a Dockerfile.
async function openAdvanced(page: Page) {
  await page.goto('/dashboard/applications/new');
  await page.getByRole('combobox', { name: /search your repositories/i }).fill('hello');
  await page.getByRole('option', { name: /hello-launchpad/ }).first().click();
  await expect(page.getByRole('heading', { name: 'Detected plan' })).toBeVisible();
  await page.getByRole('button', { name: /^Advanced settings/ }).click();
  return page.getByRole('region', { name: 'Advanced settings' });
}

test('Advanced settings take a Start command, preview what runs and send it with the app', async ({ page }, info) => {
  const advanced = await openAdvanced(page);
  const start = advanced.getByRole('textbox', { name: /^Start command/ });
  await expect(start).toBeVisible();
  await expect(advanced.getByRole('textbox', { name: /^Install command/ })).toHaveCount(0);
  await expect(advanced.getByRole('textbox', { name: /^Build command/ })).toHaveCount(0);

  const runs = advanced.getByRole('group', { name: 'What runs' });
  await expect(runs).toContainText("Start: the image's own CMD");
  await expect(runs).toContainText('replaces');
  await start.fill(START);
  await expect(runs).toContainText(`Start: ${START} (your command)`);
  await expectAccessible(page, 'advanced settings with commands');

  await start.fill('x'.repeat(300));
  await expect(advanced.getByText(/Keep it under 255 characters/)).toBeVisible();
  await expect(start).toHaveAttribute('aria-invalid', 'true');
  await expect(page.getByRole('button', { name: 'Deploy', exact: true })).toBeDisabled();
  await start.fill(START);
  await expect(page.getByRole('button', { name: 'Deploy', exact: true })).toBeEnabled();

  let sent: Record<string, unknown> | undefined;
  await page.route(/\/api\/applications\/?$/, async (route) => {
    if (route.request().method() !== 'POST') return route.continue();
    sent = route.request().postDataJSON();
    await route.fulfill({ status: 400, json: { error: 'stopped by the test' } });
  });
  await page.getByRole('region', { name: 'Detected plan' }).getByLabel('App name').fill(`e2e-cmd-${Date.now().toString(36)}`);
  await page.getByRole('button', { name: 'Deploy', exact: true }).click();
  await expect.poll(() => sent?.start_command).toBe(START);
  expect(sent).not.toHaveProperty('install_command');
  expect(sent).not.toHaveProperty('build_command');

  await page.setViewportSize(PHONE);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'commands scroll sideways at 390 px').toBeLessThanOrEqual(0);
  await expectAccessible(page, 'advanced settings with commands at 390 px');
  await runs.screenshot({ path: info.outputPath('what-runs-390.png') });
});

async function firstApp(page: Page) {
  await page.goto('/dashboard');
  const infra = (await pageApi<{ id: string; status: string }[]>(page, '/infrastructures/')).find((i) => i.status === 'ACTIVE');
  const app = infra && (await pageApi<{ id: string; kind?: string; start_command?: string }[]>(page, `/applications/?infrastructure_id=${infra.id}`)).find((a) => !a.kind || a.kind === 'web');
  test.skip(!app, 'no web application to edit (run the demo seed)');
  return app!.id;
}

test('the Edit application sheet saves a Start command, and the link from a fix opens it on that field', async ({ page }, info) => {
  const id = await firstApp(page);
  await page.goto(`/dashboard/applications/${id}?edit=start_command`);
  const sheet = page.getByRole('dialog');
  await expect(sheet.getByText('Edit application')).toBeVisible();
  const start = sheet.getByRole('textbox', { name: /^Start command/ });
  await expect(start).toBeFocused();
  await expect(page).not.toHaveURL(/edit=/);

  await expect(sheet.getByRole('group', { name: 'What runs' })).toBeVisible();
  await start.fill(START);
  await expect(sheet.getByRole('group', { name: 'What runs' })).toContainText(`Start: ${START} (your command)`);
  await expectAccessible(page, 'edit sheet with commands');

  let sent: Record<string, unknown> | undefined;
  await page.route(new RegExp(`/api/applications/${id}/update$`), async (route) => {
    sent = route.request().postDataJSON();
    await route.fulfill({ status: 400, json: { error: 'stopped by the test' } });
  });
  await sheet.getByRole('button', { name: 'Save changes' }).click();
  await expect.poll(() => sent?.start_command).toBe(START);

  await page.setViewportSize(PHONE);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'edit sheet scrolls sideways at 390 px').toBeLessThanOrEqual(0);
  await expectAccessible(page, 'edit sheet with commands at 390 px');
  await sheet.screenshot({ path: info.outputPath('edit-commands-390.png') });
});

test('a failure that a Start command fixes carries a link to the field', async ({ page }) => {
  const id = await firstApp(page);
  const hint = {
    code: 'buildpacks_no_start_entry',
    reason: 'This Node.js project has no start script.',
    next_step: 'Set a Start command.',
    steps: ['Set a Start command in Advanced settings.'],
    snippet: null,
    deployment_id: 'e2e-start-1',
    action: { label: 'Set a Start command in Advanced settings', field: 'start_command' },
  };
  await page.route(new RegExp(`/api/applications/${id}/?(\\?.*)?$`), async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const real = await route.fetch();
    await route.fulfill({ response: real, json: { ...(await real.json()), status: 'FAILED', error_message: 'could not find app in /workspace', failure_hint: hint } });
  });
  await page.goto(`/dashboard/applications/${id}`);
  const alert = page.getByRole('alert').filter({ hasText: 'The last deploy failed' });
  await alert.getByRole('link', { name: hint.action.label }).click();
  await expect(page.getByRole('dialog').getByRole('textbox', { name: /^Start command/ })).toBeFocused();
});
