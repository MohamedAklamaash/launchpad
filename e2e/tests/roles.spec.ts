import type { Page } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { pageApi } from '../support/page-api.ts';
import { listOf } from '../support/api.ts';
import { roleCan, type Capability } from '../../launchpad-frontend/lib/org-matrix.ts';

interface Infra {
  id: string;
  status: string;
}
interface App {
  id: string;
  name: string;
}

async function firstActiveInfra(page: Page): Promise<Infra> {
  const infra = (await pageApi<Infra[]>(page, '/infrastructures/')).find((i) => i.status === 'ACTIVE');
  if (!infra) throw new Error('no Active infrastructure visible to this user (run the demo seed)');
  return infra;
}

async function firstApp(page: Page): Promise<App> {
  const infra = await firstActiveInfra(page);
  const app = (await pageApi<App[]>(page, `/applications/?infrastructure_id=${infra.id}`))[0];
  if (!app) throw new Error('no application on the first Active infrastructure');
  return app;
}

// Each gate is a control the UI must show exactly when the role's capability allows it. The
// expected answer comes from the dashboard's own role matrix, so the suite follows matrix changes.
const GATES: { capability: Capability; where: string; open: (p: Page) => Promise<unknown>; control: (p: Page) => ReturnType<Page['getByRole']> }[] = [
  {
    capability: 'create_infrastructure',
    where: 'infrastructure list',
    open: (p) => p.goto('/dashboard/infrastructures'),
    control: (p) => p.getByRole('link', { name: /new infrastructure|add infrastructure/i }),
  },
  {
    capability: 'databases',
    where: 'infrastructure page',
    open: async (p) => p.goto(`/dashboard/infrastructures/${(await firstActiveInfra(p)).id}`),
    control: (p) => p.getByRole('button', { name: /new database/i }),
  },
  {
    capability: 'deploy',
    where: 'application page',
    open: async (p) => p.goto(`/dashboard/applications/${(await firstApp(p)).id}`),
    control: (p) => p.getByRole('button', { name: 'Redeploy' }),
  },
  {
    capability: 'delete_application',
    where: 'application page',
    open: async (p) => p.goto(`/dashboard/applications/${(await firstApp(p)).id}`),
    control: (p) => p.getByRole('button', { name: /^delete$/i }),
  },
];

for (const role of ['viewer', 'developer'] as const) {
  test.describe(`${role} role`, () => {
    test.describe.configure({ mode: 'serial' });

    test('sees exactly the controls the role matrix allows', async ({ asMember }) => {
      const page = await asMember(role);
      await page.goto('/dashboard');
      await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
      for (const gate of GATES) {
        await gate.open(page);
        await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
        await page.waitForLoadState('networkidle');
        const control = gate.control(page);
        if (roleCan(role, gate.capability)) {
          await expect(control.first(), `${role} should see ${gate.capability} on the ${gate.where}`).toBeVisible();
        } else {
          await expect(control, `${role} must not see ${gate.capability} on the ${gate.where}`).toHaveCount(0);
        }
      }
      await expectAccessible(page, `${role} dashboard`);
    });

    test('the API refuses a deploy the role may not make', async ({ asMember, guard }) => {
      test.skip(roleCan(role, 'deploy'), `${role} may deploy; the deploy journeys cover the allowed path`);
      const page = await asMember(role);
      await page.goto('/dashboard');
      const app = await firstApp(page);
      guard.allowResponse(403, new RegExp(`/api/applications/${app.id}/deploy/?$`));
      await expect(pageApi(page, `/applications/${app.id}/deploy/`, { method: 'POST' })).rejects.toThrow(/^403 /);
    });
  });
}

test('the owner sees the invited members and their roles', async ({ page }) => {
  await page.goto('/dashboard');
  const orgs = listOf<{ id: string; name: string }>(await pageApi(page, '/organizations'));
  const org = orgs.find((o) => o.name === (process.env.E2E_ORG_NAME || 'Acme Robotics'));
  test.skip(!org, 'demo organization not found');
  await page.goto(`/dashboard/organizations/${org!.id}/members`);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
  for (const role of ['viewer', 'developer']) {
    await expect(page.getByText(`e2e-${role}`, { exact: false }).first()).toBeVisible();
  }
  await expectAccessible(page, 'members page');
});
