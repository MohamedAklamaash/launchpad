import { test, expect, expectAccessible } from '../support/fixtures.ts';

const PAGES = [
  { path: '/dashboard', heading: /welcome|overview/i },
  { path: '/dashboard/infrastructures', heading: /infrastructure/i },
  { path: '/dashboard/applications', heading: /applications/i },
  { path: '/dashboard/settings', heading: /settings/i },
];

for (const { path, heading } of PAGES) {
  test(`${path} renders, is accessible and stays clean`, async ({ page }) => {
    await page.goto(path);
    await expect(page.getByRole('heading', { level: 1, name: heading })).toBeVisible();
    await page.waitForLoadState('networkidle');
    await expectAccessible(page, path);
  });
}

test('main navigation reaches every section', async ({ page }) => {
  await page.goto('/dashboard');
  const nav = page.getByRole('navigation', { name: 'Main' });
  for (const [link, url] of [
    ['Infrastructure', /\/dashboard\/infrastructures$/],
    ['Applications', /\/dashboard\/applications/],
    ['Overview', /\/dashboard$/],
  ] as const) {
    await nav.getByRole('link', { name: link, exact: true }).click();
    await expect(page).toHaveURL(url);
  }
});

test.describe('public pages (signed out)', () => {
  for (const path of ['/', '/security', '/login']) {
    test(`${path} is accessible and CSP-clean`, async ({ anonPage }) => {
      await anonPage.goto(path);
      await anonPage.waitForLoadState('networkidle');
      await expect(anonPage.locator('main, [role="main"]').first()).toBeVisible();
      await expectAccessible(anonPage, path);
    });
  }
});
