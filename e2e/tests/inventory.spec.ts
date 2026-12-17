import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { escapeRe, providers } from '../support/capabilities.ts';
import { pageApi } from '../support/page-api.ts';

interface Infra {
  id: string;
  name: string;
  cloud_provider: string;
  status: string;
  is_cloud_authenticated: boolean;
}
interface Inventory {
  simulated: boolean;
  summary: Record<string, number>;
  sections: { category: string; label: string; count: number; denied: boolean }[];
  items: { name: string; console_url: string | null; launchpad_managed: boolean }[];
  read_actions: string[];
}

// One case per provider whose capabilities say it can list what already exists in a connected
// account (`discovery: true`), on a connected infrastructure of that cloud. The demo stack serves
// a simulated inventory, so the page must say so; the rows, filters and console links are the same
// as against a real account.
for (const provider of providers().filter((p) => p.available && p.discovery)) {
  test(`${provider.label}: Your cloud lists what already exists in the connected account`, async ({ page }) => {
    await page.goto('/dashboard/infrastructures');
    const infras = await pageApi<Infra[]>(page, '/infrastructures/');
    const infra = infras.find((i) => i.cloud_provider === provider.id && i.is_cloud_authenticated);
    test.skip(!infra, `no connected ${provider.label} infrastructure to inventory (run the demo seed)`);

    const inventory = await pageApi<Inventory>(page, `/infrastructures/${infra!.id}/inventory/`);
    expect(inventory.sections.map((s) => s.category)).toEqual(['kubernetes', 'containers', 'databases', 'load_balancers']);
    expect(inventory.read_actions.length).toBeGreaterThan(0);

    await page.goto(`/dashboard/infrastructures/${infra!.id}`);
    await page.getByRole('link', { name: 'Your cloud' }).click();
    await expect(page).toHaveURL(new RegExp(`/dashboard/infrastructures/${infra!.id}/cloud$`));
    await expect(page.getByRole('heading', { level: 1, name: 'Your cloud' })).toBeVisible();
    const tabs = page.getByRole('tablist', { name: 'Inventory sections' });
    for (const section of inventory.sections) {
      await expect(tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(section.label)}`) })).toBeVisible();
    }
    if (inventory.simulated) {
      await expect(page.getByRole('status').filter({ hasText: 'Simulated inventory' })).toBeVisible();
    }
    await expect(page.getByRole('searchbox', { name: 'Search inventory' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Managed by' }).getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('button', { name: 'Refresh' })).toBeVisible();
    await page.waitForLoadState('networkidle');
    await expectAccessible(page, 'your cloud');

    // The section with the most rows shows a table whose console links name the resource and the
    // provider's console; the Managed-by filter narrows it to Launchpad's own rows.
    const fullest = [...inventory.sections].sort((a, b) => b.count - a.count)[0];
    if (fullest && fullest.count > 0 && !fullest.denied) {
      await tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(fullest.label)}`) }).click();
      const table = page.getByRole('table');
      await expect(table).toBeVisible();
      await expect(table.getByRole('link', { name: new RegExp(`^Open .* in the .* console$`) }).first()).toBeVisible();
      await page.getByRole('group', { name: 'Managed by' }).getByRole('button', { name: 'Launchpad' }).click();
      await expect(page.getByRole('group', { name: 'Managed by' }).getByRole('button', { name: 'Launchpad' })).toHaveAttribute('aria-pressed', 'true');
      await page.waitForLoadState('networkidle');
      const managedRows = await table.locator('tbody tr').count();
      const emptyMatch = page.getByRole('heading', { name: /^No .* match$/ });
      expect(managedRows > 0 || (await emptyMatch.isVisible())).toBeTruthy();
    }

    // A section the role may not read says so with the actions to grant, never an error page.
    const denied = inventory.sections.find((s) => s.denied);
    if (denied) {
      await tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(denied.label)}`) }).click();
      await expect(page.getByRole('status').filter({ hasText: /^No access to/ })).toBeVisible();
    }
  });
}

test('Overview summarises what already exists across connected accounts', async ({ page }) => {
  await page.goto('/dashboard/infrastructures');
  const infras = await pageApi<Infra[]>(page, '/infrastructures/');
  const discoverable = new Set(providers().filter((p) => p.discovery).map((p) => p.id));
  const connected = infras.filter((i) => i.is_cloud_authenticated && discoverable.has(i.cloud_provider));
  test.skip(connected.length === 0, 'no connected infrastructure of a provider with discovery (run the demo seed)');

  // Reading one account puts a snapshot in the cache; the Overview card counts cached snapshots only.
  await pageApi<Inventory>(page, `/infrastructures/${connected[0]!.id}/inventory/`);
  await page.goto('/dashboard');
  const panel = page.getByRole('region', { name: 'Your cloud' });
  await expect(panel).toBeVisible();
  await expect(panel.getByText(/across \d+ accounts?\.|No account has been read yet\./)).toBeVisible();
});
