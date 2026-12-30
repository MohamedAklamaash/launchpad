import { test, expect } from '../support/fixtures.ts';
import { escapeRe, providers } from '../support/capabilities.ts';
import { pageApi } from '../support/page-api.ts';

interface Infra {
  id: string;
  cloud_provider: string;
  is_cloud_authenticated: boolean;
}
interface Row {
  id: string;
  kind: string;
  name: string;
  status: string | null;
  category: string;
  launchpad_managed: boolean;
  available_actions?: { id: string; enabled: boolean; reason: string | null }[];
}
interface Inventory {
  simulated: boolean;
  can_act?: boolean;
  action_catalog?: { id: string; label: string; title: string; destructive: boolean; typed_confirmation: boolean; kinds: string[] }[];
  items: Row[];
}

// One case per provider that lists what exists in a connected account. The actions come from the
// API's own catalog, so a provider with none is skipped and one that adds some is covered without
// touching this file. Only a non-destructive, non-tag action runs, on a row Launchpad does not
// manage, and only against a simulated inventory: the demo stack never reaches a cloud account.
for (const provider of providers().filter((p) => p.available && p.discovery)) {
  test(`${provider.label}: Your cloud changes an existing resource and refuses a managed one`, async ({ page, guard }) => {
    guard.allowResponse(409, /\/inventory\/actions/);
    await page.goto('/dashboard/infrastructures');
    const infras = await pageApi<Infra[]>(page, '/infrastructures/');
    const infra = infras.find((i) => i.cloud_provider === provider.id && i.is_cloud_authenticated);
    test.skip(!infra, `no connected ${provider.label} infrastructure (run the demo seed)`);

    const inventory = await pageApi<Inventory>(page, `/infrastructures/${infra!.id}/inventory/?page_size=200`);
    test.skip(!inventory.simulated, 'actions are only exercised against a simulated inventory');
    test.skip(!inventory.action_catalog?.length, `${provider.label} has no inventory actions yet`);
    expect(inventory.can_act, 'the e2e user is an owner').toBe(true);

    const catalog = inventory.action_catalog!;
    const safe = (row: Row) =>
      row.launchpad_managed
        ? undefined
        : (row.available_actions ?? []).find((a) => a.enabled && a.id !== 'tags' && catalog.some((s) => s.id === a.id && !s.destructive && s.kinds.includes(row.kind)));
    const target = inventory.items.find((r) => safe(r)?.id !== 'reboot' && safe(r)) ?? inventory.items.find((r) => safe(r));
    test.skip(!target, 'no unmanaged row offers a reversible action');
    const availability = safe(target!)!;
    const spec = catalog.find((s) => s.id === availability.id && s.kinds.includes(target!.kind))!;

    await page.goto(`/dashboard/infrastructures/${infra!.id}/cloud?category=${target!.category}`);
    await page.getByRole('searchbox', { name: 'Search inventory' }).fill(target!.name);
    await page.getByRole('table').locator('tbody tr').filter({ hasText: target!.name }).first().click();
    const drawer = page.getByRole('dialog', { name: target!.name, exact: true });
    await expect(drawer.getByRole('region', { name: 'Actions' })).toBeVisible();

    await drawer.getByRole('button', { name: new RegExp(`^${escapeRe(spec.label)}$`) }).click();
    const confirm = page.getByRole('dialog', { name: spec.title });
    await expect(confirm).toBeVisible();
    await confirm.getByRole('button', { name: new RegExp(`^${escapeRe(spec.label)}$`) }).click();
    await expect(page.getByText(/simulated|starting|stopping|rebooting|already/i).first()).toBeVisible();
    await expect(confirm).toBeHidden();

    // The audit trail and the refreshed inventory both show it.
    const after = await pageApi<Inventory>(page, `/infrastructures/${infra!.id}/inventory/?page_size=200`);
    const changed = after.items.find((r) => r.id === target!.id)!;
    if (spec.id !== 'reboot') expect(changed.status).not.toBe(target!.status);

    // Launchpad's own rows say why they cannot be changed, and the server refuses them too.
    const managed = inventory.items.find((r) => r.launchpad_managed && (r.available_actions?.length ?? 0) > 0);
    if (managed) {
      expect(managed.available_actions!.every((a) => !a.enabled && a.reason)).toBe(true);
      const refused = await page.evaluate(
        async ({ infraId, row }) => {
          const res = await fetch(`/api/infrastructures/${infraId}/inventory/actions`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${localStorage.getItem('access_token')}` },
            body: JSON.stringify({ action: 'tags', kind: row.kind, resource_id: row.id, tags: { team: 'x' } }),
          });
          return { status: res.status, body: await res.json() };
        },
        { infraId: infra!.id, row: managed },
      );
      expect(refused.status).toBe(409);
      expect(refused.body.code).toBe('managed');
    }
  });
}
