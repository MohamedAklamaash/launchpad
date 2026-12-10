import type { Page } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { pageApi } from '../support/page-api.ts';

const PHONE = { width: 375, height: 812 };

async function horizontalOverflow(page: Page): Promise<number> {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

async function appPath(page: Page): Promise<string> {
  const infra = (await pageApi<{ id: string; status: string }[]>(page, '/infrastructures/')).find((i) => i.status === 'ACTIVE');
  const app = infra && (await pageApi<{ id: string }[]>(page, `/applications/?infrastructure_id=${infra.id}`))[0];
  if (!app) throw new Error('no application to open (run the demo seed)');
  return `/dashboard/applications/${app.id}`;
}

test.describe('phone viewport (375 px)', () => {
  test.beforeEach(async ({ page }) => {
    await page.setViewportSize(PHONE);
  });

  for (const path of ['/dashboard', '/dashboard/infrastructures', '/dashboard/applications', 'app']) {
    test(`${path} fits the screen and is accessible`, async ({ page }) => {
      await page.goto('/dashboard');
      const target = path === 'app' ? await appPath(page) : path;
      await page.goto(target);
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
      await page.waitForLoadState('networkidle');
      expect(await horizontalOverflow(page), `${target} scrolls sideways at 375 px`).toBeLessThanOrEqual(0);
      await expectAccessible(page, `${target} at 375 px`);
    });
  }

  test('navigation opens from the menu button and reaches Applications', async ({ page }) => {
    await page.goto('/dashboard');
    await page.getByRole('button', { name: 'Open navigation' }).click();
    await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: 'Applications', exact: true }).click();
    await expect(page).toHaveURL(/\/dashboard\/applications/);
    await expect(page.getByRole('heading', { level: 1, name: /applications/i })).toBeVisible();
  });
});
