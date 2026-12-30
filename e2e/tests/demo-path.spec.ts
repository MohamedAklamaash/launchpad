import type { Page, TestInfo } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { pageApi } from '../support/page-api.ts';
import { escapeRe, providers } from '../support/capabilities.ts';
import { idLike, runOnboardingCommand } from '../support/onboarding.ts';

// docs/DEMO.md's ten-minute click path, in order, on the seeded demo data, with a full-page
// screenshot per step (test-results/<test>/NN-*.png) for a human to look through.

const SEEDED_INFRAS = ['acme-prod-us', 'acme-ml-eu', 'acme-ops-in'];
const SEEDED_AWS_INFRA = 'acme-prod-us';
const SEEDED_APP = 'storefront';

async function shot(page: Page, info: TestInfo, name: string) {
  await page.screenshot({ path: info.outputPath(`${name}.png`), fullPage: true });
}

interface Infra {
  id: string;
  name: string;
  status: string;
}
interface App {
  id: string;
  name: string;
  status: string;
}
interface Deployment {
  status: string;
  rollback_addressable: boolean;
}

test.describe.configure({ mode: 'serial' });

// The app is ACTIVE until the worker picks a queued deploy up, so ACTIVE alone can be the state from before the click.
async function settleAfterNewDeployment(page: Page, appId: string, countBefore: number) {
  await expect
    .poll(
      async () => {
        const [deployments, app] = await Promise.all([
          pageApi<Deployment[]>(page, `/applications/${appId}/deployments`),
          pageApi<App>(page, `/applications/${appId}/`),
        ]);
        return deployments.length > countBefore && deployments[0].status === 'SUCCEEDED' && app.status === 'ACTIVE';
      },
      { timeout: 180_000, intervals: [2_000] },
    )
    .toBe(true);
}

test('0:00-1:30 landing and security, signed out', async ({ anonPage }, info) => {
  await anonPage.goto('/');
  await expect(anonPage.getByRole('heading', { level: 1 })).toBeVisible();
  await shot(anonPage, info, '00-landing');
  await anonPage.goto('/security');
  await expect(anonPage.getByRole('heading', { level: 1 })).toBeVisible();
  await shot(anonPage, info, '01-security');
});

test('1:30 overview shows the three seeded clouds', async ({ page }, info) => {
  await page.goto('/dashboard');
  for (const name of SEEDED_INFRAS) await expect(page.getByText(name, { exact: true }).first()).toBeVisible();
  await page.waitForLoadState('networkidle');
  await shot(page, info, '02-overview');
});

test('2:00-4:00 new GCP infrastructure: Kubernetes vs containers, europe-west1, run the command, provisioning logs', async ({ page }, info) => {
  const gcp = providers().find((p) => p.id === 'gcp');
  test.skip(!gcp, 'this deployment does not offer GCP');
  const kinds = [...new Set(gcp!.compute.filter((c) => c.enabled).map((c) => c.kind))];
  const gke = gcp!.compute.find((c) => c.kind === 'kubernetes' && c.enabled)!;
  let infraId: string | undefined;
  try {
    await page.goto('/dashboard/infrastructures');
    await page.getByRole('link', { name: /new infrastructure|add infrastructure/i }).first().click();
    await page.getByRole('group', { name: 'Cloud provider' }).getByRole('button', { name: new RegExp(`^${escapeRe(gcp!.label)}`) }).click();
    await expect(page.getByText('Beta', { exact: true }).first()).toBeVisible();
    await page.getByRole('button', { name: /^next/i }).click();
    await page.getByLabel(/^name/i).fill(`demo-path-${Date.now().toString(36)}`);
    const code = page.locator('form').getByRole('textbox').nth(1);
    await code.fill(idLike((await code.getAttribute('placeholder')) ?? 'demo-project-123'));
    await page.getByRole('button', { name: /region/i, expanded: false }).click();
    await page.getByRole('textbox', { name: /search regions/i }).fill('europe-west1');
    await page.getByRole('option', { name: /europe-west1/ }).first().click();
    await page.getByRole('button', { name: /^next/i }).click();
    const computeGroup = page.getByRole('group', { name: /compute target/i });
    for (const kind of kinds) await expect(computeGroup.getByText(new RegExp(kind, 'i')).first()).toBeVisible();
    await shot(page, info, '03-compute-choice');
    await computeGroup.getByRole('button', { name: new RegExp(escapeRe(gke.label.replace(/\s*\([^)]*\)$/, ''))) }).click();
    await page.getByRole('button', { name: /create infrastructure/i }).click();

    const command = page.getByLabel('Onboarding command');
    await expect(command).toBeVisible();
    await shot(page, info, '04-onboarding-command');
    const text = (await command.textContent()) ?? '';
    infraId = /LAUNCHPAD_INFRA_ID=['"]?([0-9a-f-]{36})/.exec(text)?.[1];
    await runOnboardingCommand(text);
    await expect(page.getByText(/connected$/i).first()).toBeVisible({ timeout: 60_000 });
    await shot(page, info, '05-connected');
    await page.getByRole('button', { name: 'View infrastructure' }).click();
    await expect
      .poll(async () => (await pageApi<Infra>(page, `/infrastructures/${infraId}/`)).status, { timeout: 120_000, intervals: [2_000] })
      .toBe('ACTIVE');
    await page.reload();
    const logs = page.getByRole('button', { name: /provisioning logs/i });
    await logs.click();
    await expect(logs).toHaveAttribute('aria-expanded', 'true');
    await page.waitForLoadState('networkidle');
    await shot(page, info, '06-provisioning-logs');
    await expectAccessible(page, 'new infrastructure with provisioning logs');
  } finally {
    if (infraId) await pageApi(page, `/infrastructures/${infraId}/`, { method: 'DELETE' }).catch(() => {});
  }
});

test('5:00 new database on the seeded AWS infrastructure with the defaults', async ({ page }, info) => {
  await page.goto('/dashboard/infrastructures');
  const infra = (await pageApi<Infra[]>(page, '/infrastructures/')).find((i) => i.name === SEEDED_AWS_INFRA);
  test.skip(!infra, `${SEEDED_AWS_INFRA} is not seeded`);
  const name = `demodb${Date.now().toString(36)}`;
  await page.goto(`/dashboard/infrastructures/${infra!.id}`);
  await page.getByRole('button', { name: /new database|create a database/i }).first().click();
  const dialog = page.getByRole('dialog', { name: /new database/i });
  await shot(page, info, '07-new-database');
  await dialog.getByLabel('Name').fill(name);
  await dialog.getByRole('button', { name: /create database/i }).click();
  await expect
    .poll(async () => (await pageApi<{ name: string; status: string }[]>(page, `/infrastructures/${infra!.id}/databases/`)).find((d) => d.name === name)?.status, {
      timeout: 120_000,
      intervals: [2_000],
    })
    .toBe('ACTIVE');
  await page.reload();
  await shot(page, info, '08-database-active');
  const row = page.getByRole('listitem').filter({ hasText: name });
  await row.getByRole('button', { name: `Delete ${name}` }).click();
  const confirm = page.getByRole('dialog', { name: /delete database/i });
  await confirm.getByLabel(/database name/i).fill(name);
  await confirm.getByRole('button', { name: /^delete$/i }).click();
  await expect(confirm).toBeHidden();
});

test('6:00-8:00 storefront: redeploy, build logs, live logs, URL and metrics, rollback', async ({ page }, info) => {
  await page.goto('/dashboard/applications');
  await page.getByRole('link', { name: SEEDED_APP, exact: true }).first().click();
  await expect(page.getByRole('heading', { level: 1, name: SEEDED_APP })).toBeVisible();
  const appId = page.url().split('/').pop()!;
  await shot(page, info, '09-storefront');

  const redeploysBefore = (await pageApi<Deployment[]>(page, `/applications/${appId}/deployments`)).length;
  await page.getByRole('button', { name: 'Redeploy' }).click();
  await settleAfterNewDeployment(page, appId, redeploysBefore);
  await page.reload();
  const history = page.getByRole('region', { name: /deployment history/i });
  await history.getByRole('listitem').first().getByRole('button', { name: /build logs/i }).click();
  await expect(page.getByRole('dialog').getByRole('log', { name: 'Build logs' })).toBeVisible();
  await shot(page, info, '10-build-logs');
  await page.keyboard.press('Escape');

  const lines = page.getByRole('log', { name: 'Runtime logs' }).locator(':scope > div');
  await expect.poll(() => lines.count(), { timeout: 30_000 }).toBeGreaterThan(0);
  await page.getByRole('button', { name: 'Live', exact: true }).click();
  const loaded = await lines.count();
  await expect.poll(() => lines.count(), { timeout: 30_000 }).toBeGreaterThan(loaded);
  await page.getByRole('button', { name: 'Live', exact: true }).click();
  await shot(page, info, '11-live-logs');

  await expect(page.getByText(/url/i).first()).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Metrics' })).toBeVisible();
  await expect(page.getByText('Simulated', { exact: true }).first()).toBeVisible();
  await shot(page, info, '12-url-and-metrics');

  const deployments = await pageApi<Deployment[]>(page, `/applications/${appId}/deployments`);
  const target = deployments.findIndex((d, i) => i > 0 && d.status === 'SUCCEEDED' && d.rollback_addressable);
  expect(target, 'an earlier successful deployment to roll back to').toBeGreaterThan(0);
  await history.getByRole('listitem').nth(target).getByRole('button', { name: /roll back/i }).click();
  await shot(page, info, '13-rollback-preview');
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm rollback' }).click();
  await settleAfterNewDeployment(page, appId, deployments.length);
  await page.reload();
  const resume = page.getByRole('button', { name: /resume auto-deploy/i });
  await expect(resume).toBeVisible();
  await shot(page, info, '14-rolled-back-pinned');
  await resume.click();
  await expect(resume).toBeHidden();
});

test('9:00 settings: organization, members and roles', async ({ page }, info) => {
  await page.goto('/dashboard/settings');
  await page.getByRole('navigation', { name: 'Settings sections' }).getByRole('button', { name: 'Organization' }).click();
  await page.waitForLoadState('networkidle');
  await shot(page, info, '15-organization');
  await expectAccessible(page, 'settings: organization');
});
