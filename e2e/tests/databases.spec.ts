import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { providers } from '../support/capabilities.ts';
import { pageApi } from '../support/page-api.ts';

interface Infra {
  id: string;
  name: string;
  cloud_provider: string;
  status: string;
}
interface Database {
  id: string;
  name: string;
  status: string;
}

// One case per provider that advertises managed databases: create with the dialog's defaults on an
// Active infrastructure of that cloud, wait for Active, then delete through the typed confirmation.
for (const provider of providers().filter((p) => p.available && p.databases.length > 0)) {
  test(`${provider.label}: create and delete a managed database`, async ({ page }) => {
    await page.goto('/dashboard/infrastructures');
    const infras = await pageApi<Infra[]>(page, '/infrastructures/');
    const infra = infras.find((i) => i.cloud_provider === provider.id && i.status === 'ACTIVE');
    test.skip(!infra, `no Active ${provider.label} infrastructure to add a database to (run the demo seed)`);

    const name = `e2edb${Date.now().toString(36)}`;
    await page.goto(`/dashboard/infrastructures/${infra!.id}`);
    await page.getByRole('button', { name: /new database|create a database/i }).first().click();
    const dialog = page.getByRole('dialog', { name: /new database/i });
    await expect(dialog).toBeVisible();
    await expectAccessible(page, 'new database dialog');
    await dialog.getByLabel('Name').fill(name);
    await dialog.getByRole('button', { name: /create database/i }).click();
    await expect(dialog).toBeHidden();

    const row = page.getByRole('listitem').filter({ hasText: name });
    await expect(row).toBeVisible();
    await expect
      .poll(
        async () => (await pageApi<Database[]>(page, `/infrastructures/${infra!.id}/databases/`)).find((d) => d.name === name)?.status,
        { timeout: 120_000, intervals: [2_000] },
      )
      .toBe('ACTIVE');
    await page.reload();
    await expect(row.getByText('Active', { exact: true })).toBeVisible();

    await row.getByRole('button', { name: `Delete ${name}` }).click();
    const confirm = page.getByRole('dialog', { name: /delete database/i });
    await confirm.getByLabel(/database name/i).fill(name);
    await confirm.getByRole('button', { name: /^delete$/i }).click();
    await expect(confirm).toBeHidden();
    await expect
      .poll(
        async () => (await pageApi<Database[]>(page, `/infrastructures/${infra!.id}/databases/`)).find((d) => d.name === name)?.status ?? 'DELETED',
        { timeout: 120_000, intervals: [2_000] },
      )
      .toMatch(/DELET/);
  });
}
