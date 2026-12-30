import { test, expect } from '../support/fixtures.ts';

// The demo stack lists storefront (Dockerfile, port 3000) and hello-launchpad (Dockerfile, port 8080).
// The Port field follows the repository chosen now, never the one chosen before it, and takes a low
// port such as 80 without a range error.
test('the Port field follows the chosen repository and accepts port 80', async ({ page }) => {
  await page.goto('/dashboard/applications/new');
  const search = page.getByRole('combobox', { name: /search your repositories/i });
  const port = page.getByLabel(/^port/i);

  await search.fill('storefront');
  await page.getByRole('option', { name: /storefront/ }).first().click();
  await expect(page.getByRole('heading', { name: 'Detected plan' })).toBeVisible();
  await page.getByRole('button', { name: /^Advanced settings/ }).click();
  await expect(port).toHaveValue('3000');

  await port.fill('80');
  await expect(port).toHaveValue('80');
  await expect(page.getByText(/whole number from 1 to 65535/i)).toHaveCount(0);

  await search.fill('hello');
  await page.getByRole('option', { name: /hello-launchpad/ }).first().click();
  await expect(port).toHaveValue('8080');

  await port.fill('70000');
  await expect(page.getByText(/whole number from 1 to 65535/i)).toBeVisible();
});
