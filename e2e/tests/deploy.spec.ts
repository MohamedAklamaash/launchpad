import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { providers } from '../support/capabilities.ts';
import { pageApi } from '../support/page-api.ts';
import type { Page } from '@playwright/test';

interface Infra {
  id: string;
  cloud_provider: string;
  status: string;
}
interface App {
  id: string;
  name: string;
  status: string;
}
interface Deployment {
  id: string;
  status: string;
  rollback_addressable: boolean;
}

async function activeAppOn(page: Page, providerId: string): Promise<App | undefined> {
  const infras = await pageApi<Infra[]>(page, '/infrastructures/');
  for (const infra of infras.filter((i) => i.cloud_provider === providerId && i.status === 'ACTIVE')) {
    const apps = await pageApi<App[]>(page, `/applications/?infrastructure_id=${infra.id}`);
    const active = apps.find((a) => a.status === 'ACTIVE');
    if (active) return active;
  }
  return undefined;
}

// Another journey may have a deploy in flight; give it time to settle before giving up.
async function appOn(page: Page, providerId: string): Promise<App | undefined> {
  const deadline = Date.now() + 60_000;
  for (;;) {
    const app = await activeAppOn(page, providerId);
    if (app || Date.now() > deadline) return app;
    await page.waitForTimeout(3_000);
  }
}

async function waitForActive(page: Page, appId: string) {
  await expect
    .poll(async () => (await pageApi<App>(page, `/applications/${appId}/`)).status, { timeout: 180_000, intervals: [2_000] })
    .toBe('ACTIVE');
}

// DEMO.md 6:00-8:00 on one seeded app per cloud: redeploy, build logs, live runtime logs, rollback.
for (const provider of providers().filter((p) => p.available)) {
  test.describe(`${provider.label} app`, () => {
    test.describe.configure({ mode: 'serial', timeout: 300_000 });

    test('redeploy goes through the deploy timeline to Active, with build logs', async ({ page }) => {
      await page.goto('/dashboard/applications');
      const app = await appOn(page, provider.id);
      test.skip(!app, `no Active app on ${provider.label} (run the demo seed)`);

      await page.getByRole('link', { name: app!.name, exact: true }).click();
      await expect(page.getByRole('heading', { level: 1, name: app!.name })).toBeVisible();
      await expectAccessible(page, 'application page');

      const before = (await pageApi<Deployment[]>(page, `/applications/${app!.id}/deployments`)).length;
      await page.getByRole('button', { name: 'Redeploy' }).click();
      await expect(page.getByText(/queued/i).first()).toBeVisible();
      await waitForActive(page, app!.id);
      await expect
        .poll(async () => (await pageApi<Deployment[]>(page, `/applications/${app!.id}/deployments`)).length, { timeout: 30_000 })
        .toBe(before + 1);

      await page.reload();
      const history = page.getByRole('region', { name: /deployment history/i });
      await history.getByRole('listitem').first().getByRole('button', { name: /build logs/i }).click();
      const buildLog = page.getByRole('dialog').getByRole('log', { name: 'Build logs' });
      await expect(buildLog).toBeVisible();
      await expect.poll(async () => buildLog.locator(':scope > div').count(), { timeout: 30_000 }).toBeGreaterThan(0);
      await page.keyboard.press('Escape');
    });

    test('runtime logs load, then stream live', async ({ page }) => {
      await page.goto('/dashboard/applications');
      const app = await appOn(page, provider.id);
      test.skip(!app, `no Active app on ${provider.label}`);
      await page.goto(`/dashboard/applications/${app!.id}`);

      await page.getByRole('button', { name: 'Load logs' }).click();
      const logs = page.getByRole('log', { name: 'Runtime logs' });
      const lines = logs.locator(':scope > div');
      await expect.poll(() => lines.count(), { timeout: 30_000 }).toBeGreaterThan(0);

      await page.getByRole('button', { name: 'Live', exact: true }).click();
      const loaded = await lines.count();
      await expect.poll(() => lines.count(), { timeout: 30_000 }).toBeGreaterThan(loaded);
      await page.getByRole('button', { name: 'Live', exact: true }).click();
    });

    test('rollback previews the change, confirms, then pins auto-deploy until resumed', async ({ page }) => {
      await page.goto('/dashboard/applications');
      const app = await appOn(page, provider.id);
      test.skip(!app, `no Active app on ${provider.label}`);
      const deployments = await pageApi<Deployment[]>(page, `/applications/${app!.id}/deployments`);
      const targetIndex = deployments.findIndex((d, i) => i > 0 && d.status === 'SUCCEEDED' && d.rollback_addressable);
      test.skip(targetIndex < 0, 'needs an earlier successful deployment to roll back to');

      await page.goto(`/dashboard/applications/${app!.id}`);
      const history = page.getByRole('region', { name: /deployment history/i });
      await history.getByRole('listitem').nth(targetIndex).getByRole('button', { name: /roll back/i }).click();
      const dialog = page.getByRole('dialog');
      await expect(dialog.getByRole('button', { name: 'Confirm rollback' })).toBeEnabled();
      await expectAccessible(page, 'rollback preview');
      await dialog.getByRole('button', { name: 'Confirm rollback' }).click();
      await expect(dialog).toBeHidden();
      await waitForActive(page, app!.id);

      await page.reload();
      const resume = page.getByRole('button', { name: /resume auto-deploy/i });
      await expect(resume).toBeVisible();
      await resume.click();
      await expect(resume).toBeHidden();
    });
  });
}

// In-account builds (the AWS CodeBuild project per infrastructure): a seeded AWS app's build log
// names the infrastructure's own source bucket, build project and log group. Other providers
// join this list when their in-account builder lands (Cloud Build, ACR Tasks).
const IN_ACCOUNT_BUILDERS = ['aws'];
for (const provider of providers().filter((p) => p.available && IN_ACCOUNT_BUILDERS.includes(p.id))) {
  test(`${provider.label} build log shows the build running in the customer's account`, async ({ page }) => {
    test.setTimeout(120_000);
    await page.goto('/dashboard/applications');
    const app = await appOn(page, provider.id);
    test.skip(!app, `no Active app on ${provider.label} (run the demo seed)`);

    await page.goto(`/dashboard/applications/${app!.id}`);
    const history = page.getByRole('region', { name: /deployment history/i });
    await history.getByRole('listitem').first().getByRole('button', { name: /build logs/i }).click();
    const buildLog = page.getByRole('dialog').getByRole('log', { name: 'Build logs' });
    await expect(buildLog.getByText(/^Staging the source in \S+-build-src-\d{12}$/)).toBeVisible({ timeout: 30_000 });
    await expect(buildLog.getByText(/^Starting build project \S+-build$/)).toBeVisible();
    await expect(buildLog.getByText(/^Build output also goes to the log group \/launchpad\/build\//)).toBeVisible();
    await page.keyboard.press('Escape');
  });
}
