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
  findings_summary: { total: number; by_severity: Record<string, number>; cost_leak_monthly_usd: number };
  sections: { category: string; label: string; count: number; denied: boolean; unsupported: boolean; kinds: string[] }[];
  items: { id: string; name: string; kind: string; console_url: string | null; launchpad_managed: boolean; flags: string[]; relations: Record<string, string[]> }[];
  read_actions: string[];
}
interface Findings {
  summary: { total: number };
  findings: { title: string; severity: string; group: string; console_url: string | null; launchpad_managed: boolean }[];
}

const CORE = ['kubernetes', 'containers', 'databases', 'load_balancers'];

// One case per provider whose capabilities say it can list what already exists in a connected
// account (`discovery: true`), on a connected infrastructure of that cloud. The demo stack serves
// a simulated inventory, so the page must say so; the rows, filters, drawer and console links are
// the same as against a real account. Sections a provider does not read yet come back as
// `unsupported` and the tab says so instead of showing an empty table.
for (const provider of providers().filter((p) => p.available && p.discovery)) {
  test(`${provider.label}: Your cloud lists what already exists in the connected account`, async ({ page }) => {
    await page.goto('/dashboard/infrastructures');
    const infras = await pageApi<Infra[]>(page, '/infrastructures/');
    const infra = infras.find((i) => i.cloud_provider === provider.id && i.is_cloud_authenticated);
    test.skip(!infra, `no connected ${provider.label} infrastructure to inventory (run the demo seed)`);

    const inventory = await pageApi<Inventory>(page, `/infrastructures/${infra!.id}/inventory/?page_size=200`);
    const categories = inventory.sections.map((s) => s.category);
    for (const core of CORE) expect(categories).toContain(core);
    expect(categories[0]).toBe('networks');
    expect(inventory.read_actions.length).toBeGreaterThan(0);

    await page.goto(`/dashboard/infrastructures/${infra!.id}`);
    await page.getByRole('link', { name: 'Your cloud' }).click();
    await expect(page).toHaveURL(new RegExp(`/dashboard/infrastructures/${infra!.id}/cloud`));
    await expect(page.getByRole('heading', { level: 1, name: 'Your cloud' })).toBeVisible();
    const tabs = page.getByRole('tablist', { name: 'Inventory sections' });
    for (const section of inventory.sections) {
      await expect(tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(section.label)}`) })).toBeVisible();
    }
    await expect(tabs.getByRole('tab', { name: /^Findings/ })).toBeVisible();
    await expect(tabs.getByRole('tab', { name: /^Topology/ })).toBeVisible();
    if (inventory.simulated) {
      await expect(page.getByRole('status').filter({ hasText: 'Simulated inventory' })).toBeVisible();
    }
    await expect(page.getByRole('searchbox', { name: 'Search inventory' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Managed by' }).getByRole('button', { name: 'All' })).toHaveAttribute('aria-pressed', 'true');
    await expect(page.getByRole('button', { name: 'Refresh' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Export' })).toBeVisible();
    await page.waitForLoadState('networkidle');
    await expectAccessible(page, 'your cloud');

    // The section with the most rows shows a sortable table whose console links name the resource
    // and the provider's console; a row opens the drawer with its attributes and tags; the
    // Managed-by filter narrows it to Launchpad's own rows.
    const fullest = [...inventory.sections].filter((s) => !s.unsupported).sort((a, b) => b.count - a.count)[0];
    if (fullest && fullest.count > 0 && !fullest.denied) {
      await tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(fullest.label)}`) }).click();
      const table = page.getByRole('table');
      await expect(table).toBeVisible();
      await expect(table.getByRole('columnheader', { name: /^Name/ })).toHaveAttribute('aria-sort', /ascending|descending|none/);
      await expect(table.getByRole('link', { name: new RegExp(`^Open .* in the .* console$`) }).first()).toBeVisible();
      await table.locator('tbody tr').first().click();
      const drawer = page.getByRole('dialog');
      await expect(drawer).toBeVisible();
      await expect(drawer.getByRole('region', { name: 'Attributes' })).toBeVisible();
      await expect(drawer.getByRole('region', { name: 'Tags' })).toBeVisible();
      await page.keyboard.press('Escape');
      await expect(drawer).toBeHidden();
      await page.getByRole('group', { name: 'Managed by' }).getByRole('button', { name: 'Launchpad' }).click();
      await expect(page.getByRole('group', { name: 'Managed by' }).getByRole('button', { name: 'Launchpad' })).toHaveAttribute('aria-pressed', 'true');
      await page.waitForLoadState('networkidle');
      const managedRows = await table.locator('tbody tr').count();
      const emptyMatch = page.getByRole('heading', { name: /^No .* match$/ });
      expect(managedRows > 0 || (await emptyMatch.isVisible())).toBeTruthy();
      await page.getByRole('group', { name: 'Managed by' }).getByRole('button', { name: 'All' }).click();
    }

    // A section the role may not read says so with the actions to grant, never an error page.
    const denied = inventory.sections.find((s) => s.denied);
    if (denied) {
      await tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(denied.label)}`) }).click();
      await expect(page.getByRole('status').filter({ hasText: /^No access to/ })).toBeVisible();
    }

    // A section this provider does not read yet is a definitive answer, not an empty table.
    const unsupported = inventory.sections.find((s) => s.unsupported);
    if (unsupported) {
      await tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(unsupported.label)}`) }).click();
      await expect(page.getByRole('status').filter({ hasText: /are not listed for .+ yet/ })).toBeVisible();
    }

    // Networks: rows link to their network, and the topology view draws one network with its subnets.
    const networks = inventory.sections.find((s) => s.category === 'networks');
    if (networks && networks.count > 0 && !networks.denied) {
      const subnet = inventory.items.find((i) => i.kind.endsWith(':subnet') && i.relations.network?.length);
      expect(subnet, 'a subnet row points at its network').toBeTruthy();
      await tabs.getByRole('tab', { name: /^Topology/ }).click();
      const topology = page.getByRole('region', { name: 'Network topology' });
      await expect(topology).toBeVisible();
      await expect(topology.getByRole('combobox', { name: 'Network' })).toBeVisible();
      await expect(topology.getByText(/\d+ subnets · \d+ resources/)).toBeVisible();
      // A network with fewer subnets than grid columns must not leave a filled, empty panel beside them.
      const grid = topology.getByTestId('topology-subnets');
      await expect(grid).toBeVisible();
      await expect(grid).toHaveCSS('background-color', 'rgba(0, 0, 0, 0)');
    }

    // Findings: every flag on every row, most severe first, with a console link or the teardown flow.
    const findings = await pageApi<Findings>(page, `/infrastructures/${infra!.id}/inventory/?view=findings&page_size=200`);
    expect(findings.summary.total).toBe(inventory.findings_summary.total);
    await tabs.getByRole('tab', { name: /^Findings/ }).click();
    await expect(page.getByRole('group', { name: 'Finding type' })).toBeVisible();
    await expect(page.getByRole('group', { name: 'Severity' })).toBeVisible();
    if (findings.summary.total > 0) {
      const first = findings.findings[0]!;
      const table = page.getByRole('table');
      await expect(table.getByRole('button', { name: first.title })).toBeVisible();
      await expect(table.getByRole('link', { name: /^(Open .* in the .* console|Remove .* with the infrastructure)$/ }).first()).toBeVisible();
      await page.getByRole('group', { name: 'Severity' }).getByRole('button', { name: /^High/ }).click();
      await expect(table.locator('tbody tr')).toHaveCount(Math.min(inventory.findings_summary.by_severity.high, 50));
    } else {
      await expect(page.getByRole('heading', { name: 'Nothing to flag' })).toBeVisible();
    }
    await expectAccessible(page, 'your cloud findings');

    // Phone: no horizontal scroll, the tabs scroll inside their strip.
    await page.setViewportSize({ width: 375, height: 812 });
    await tabs.getByRole('tab', { name: new RegExp(`^${escapeRe(inventory.sections[0]!.label)}`) }).click();
    await page.waitForLoadState('networkidle');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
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
  await expect(panel.getByText('Findings', { exact: true })).toBeVisible();
});

test('Cmd-K reaches Your cloud and its findings', async ({ page }) => {
  await page.goto('/dashboard/infrastructures');
  const infras = await pageApi<Infra[]>(page, '/infrastructures/');
  const discoverable = new Set(providers().filter((p) => p.discovery).map((p) => p.id));
  const infra = infras.find((i) => i.is_cloud_authenticated && discoverable.has(i.cloud_provider));
  test.skip(!infra, 'no connected infrastructure of a provider with discovery (run the demo seed)');

  await page.keyboard.press('ControlOrMeta+k');
  const palette = page.getByRole('dialog');
  await expect(palette).toBeVisible();
  await palette.getByRole('combobox').fill(`Findings: ${infra!.name}`);
  await palette.getByRole('option', { name: new RegExp(`^Findings: ${escapeRe(infra!.name)}`) }).click();
  await expect(page).toHaveURL(new RegExp(`/dashboard/infrastructures/${infra!.id}/cloud\\?view=findings`));
  await expect(page.getByRole('tablist', { name: 'Inventory sections' }).getByRole('tab', { name: /^Findings/ })).toHaveAttribute('aria-selected', 'true');
});
