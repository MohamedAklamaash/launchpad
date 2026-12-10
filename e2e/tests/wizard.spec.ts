import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { escapeRe, providers } from '../support/capabilities.ts';
import { idLike, runOnboardingCommand } from '../support/onboarding.ts';
import { pageApi } from '../support/page-api.ts';

// One case per (provider, compute type) the deployment's capabilities advertise, so a new cloud or
// compute target is covered by data alone.
for (const provider of providers().filter((p) => p.available)) {
  for (const compute of provider.compute.filter((c) => c.enabled)) {
    test(`${provider.label} / ${compute.label}: wizard, onboarding command, provisioned`, async ({ page }) => {
      const name = `e2e-${provider.id}-${compute.id}-${Date.now().toString(36)}`.replace(/_/g, '-');
      let infraId: string | undefined;

      try {
        await page.goto('/dashboard/infrastructures');
        await page.getByRole('link', { name: /new infrastructure|add infrastructure/i }).first().click();
        await expect(page.getByRole('heading', { level: 1, name: /new infrastructure/i })).toBeVisible();
        await expectAccessible(page, 'wizard: provider');

        const next = page.getByRole('button', { name: /^next/i });
        await page.getByRole('group', { name: 'Cloud provider' })
          .getByRole('button', { name: new RegExp(`^${escapeRe(provider.label)}`) })
          .click();
        await next.click();

        const boxes = page.locator('form').getByRole('textbox');
        await page.getByLabel(/^name/i).fill(name);
        const code = boxes.nth(1);
        await code.fill(idLike((await code.getAttribute('placeholder')) ?? '000000000000'));
        await next.click();

        // The card shows the kind ("Kubernetes") separately, so match the label without its "(…)" suffix.
        const computeName = compute.label.replace(/\s*\([^)]*\)$/, '');
        const option = page.getByRole('group', { name: /compute target/i })
          .getByRole('button', { name: new RegExp(escapeRe(computeName)) });
        await expect(option, `capabilities advertise ${compute.id} as enabled, but the wizard does not offer "${computeName}"`).toBeVisible();
        await option.click();

        // A provider with no regions (a cluster you bring) ends the wizard at the compute step.
        const region = provider.regions[0];
        if (region) await next.click();
        if (region) {
          await page.getByRole('button', { name: /region/i, expanded: false }).click();
          await page.getByRole('textbox', { name: /search regions/i }).fill(region);
          await page.getByRole('option', { name: new RegExp(escapeRe(region)) }).first().click();
        }
        await expectAccessible(page, 'wizard: region');
        await page.getByRole('button', { name: /create infrastructure/i }).click();

        const command = page.getByLabel('Onboarding command');
        await expect(command).toBeVisible();
        const text = (await command.textContent()) ?? '';
        infraId = /LAUNCHPAD_INFRA_ID=['"]?([0-9a-f-]{36})/.exec(text)?.[1];
        expect(infraId, 'infra id in the onboarding command').toBeTruthy();
        expect(text).toMatch(/LAUNCHPAD_ONBOARDING_TOKEN=/);
        await expectAccessible(page, 'onboarding command');

        await runOnboardingCommand(text);

        await expect(page.getByText(/connected$/i).first()).toBeVisible({ timeout: 60_000 });
        await page.getByRole('button', { name: 'View infrastructure' }).click();
        await expect(page).toHaveURL(new RegExp(`/dashboard/infrastructures/${infraId}`));
        await expect(page.getByRole('heading', { level: 1, name })).toBeVisible();
        await expect
          .poll(async () => (await pageApi<{ status: string }>(page, `/infrastructures/${infraId}/`)).status, {
            timeout: 120_000,
            intervals: [2_000],
          })
          .toBe('ACTIVE');
        await page.reload();
        await expect(page.getByText('Active', { exact: true }).first()).toBeVisible();
        await expectAccessible(page, 'infrastructure page');
      } finally {
        if (infraId) await pageApi(page, `/infrastructures/${infraId}/`, { method: 'DELETE' }).catch(() => {});
      }
    });
  }
}
