import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { escapeRe, providers } from '../support/capabilities.ts';
import { idLike, runOnboardingCommand } from '../support/onboarding.ts';
import { pageApi } from '../support/page-api.ts';

for (const provider of providers().filter((p) => p.available)) {
  for (const compute of provider.compute.filter((c) => c.enabled)) {
    test(`${provider.label} / ${compute.label}: wizard, onboarding command, provisioned, first deploy`, async ({ page, guard }) => {
      test.setTimeout(300_000);
      const name = `e2e-${provider.id}-${compute.id}-${Date.now().toString(36)}`.replace(/_/g, '-');
      let infraId: string | undefined;
      let appId: string | undefined;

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

        const region = provider.regions[0];
        if (region) {
          await page.getByRole('button', { name: /region/i, expanded: false }).click();
          await page.getByRole('textbox', { name: /search regions/i }).fill(region);
          await page.getByRole('option', { name: new RegExp(escapeRe(region)) }).first().click();
        }
        await expectAccessible(page, 'wizard: account and region');
        await next.click();

        const computeName = compute.label.replace(/\s*\([^)]*\)$/, '');
        const option = page.getByRole('group', { name: /compute target/i })
          .getByRole('button', { name: new RegExp(escapeRe(computeName)) });
        await expect(option, `capabilities advertise ${compute.id} as enabled, but the wizard does not offer "${computeName}"`).toBeVisible();
        await option.click();
        await expectAccessible(page, 'wizard: compute');
        await page.getByRole('button', { name: /create infrastructure/i }).click();

        const modeQuestion = page.getByRole('group', { name: /reachable from the internet/i });
        let pickedMode: string | null = null;
        if (await modeQuestion.count()) {
          const other = modeQuestion.getByRole('button', { pressed: false }).first();
          await other.click();
          await expect(other).toHaveAttribute('aria-pressed', 'true');
          pickedMode = 'agent';
          await expectAccessible(page, 'wizard: connect mode');
        }

        const command = page.getByLabel('Onboarding command');
        await expect(command).toBeVisible();
        const text = (await command.textContent()) ?? '';
        if (pickedMode) expect(text).toMatch(new RegExp(`LAUNCHPAD_CONNECT_MODE=${pickedMode}`));
        infraId = /LAUNCHPAD_INFRA_ID=['"]?([0-9a-f-]{36})/.exec(text)?.[1];
        expect(infraId, 'infra id in the onboarding command').toBeTruthy();
        expect(text).toMatch(/LAUNCHPAD_ONBOARDING_TOKEN=/);
        if (provider.onboarding?.default_trust_mode === 'web_identity') {
          expect(text, `${provider.id} advertises keyless trust, so its command must name Launchpad's issuer`)
            .toMatch(/LAUNCHPAD_OIDC_ISSUER=['"]?https:\/\/[a-z0-9.-]+/);
        }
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

        const appName = `e2e-app-${Date.now().toString(36)}`;
        await page.goto(`/dashboard/applications/new?infra=${infraId}`);
        await page.getByRole('combobox', { name: /search your repositories/i }).fill('hello');
        await page.getByRole('option', { name: /hello-launchpad/ }).first().click();
        await expect(page.getByRole('heading', { name: 'Detected plan' })).toBeVisible();
        await expect(page.getByRole('button', { name: 'Deploy', exact: true })).toBeEnabled();
        await page.getByRole('button', { name: /^Advanced settings/ }).click();
        await expect(page.getByLabel(/^port/i)).toHaveValue('8080');
        await expectAccessible(page, 'app wizard: plan and advanced settings');
        await page.getByLabel(/app name/i).fill(appName);
        await page.getByRole('button', { name: 'Deploy', exact: true }).click();
        await expect(page).toHaveURL(/\/dashboard\/applications\/[0-9a-f-]{36}$/, { timeout: 30_000 });
        appId = page.url().split('/').pop()!;
        const status = async () => (await pageApi<{ status: string }>(page, `/applications/${appId}/`)).status;
        if (!['CREATED', 'BUILDING', 'PUSHING_IMAGE', 'DEPLOYING'].includes(await status())) {
          await pageApi(page, `/applications/${appId}/deploy/`, { method: 'POST' });
        }
        await expect.poll(status, { timeout: 180_000, intervals: [2_000] }).toBe('ACTIVE');
        await page.goto(`/dashboard/applications/${appId}`);
        await expect(page.getByRole('heading', { level: 1, name: appName })).toBeVisible();
        await expect(page.getByText(/url/i).first()).toBeVisible();
        await expectAccessible(page, `first app on ${compute.label}`);
      } finally {
        if (appId) await pageApi(page, `/applications/${appId}/`, { method: 'DELETE' }).catch(() => {});
        if (infraId) {
          guard.allowResponse(409, new RegExp(`/api/infrastructures/${infraId}/?$`));
          await expect
            .poll(() => pageApi(page, `/infrastructures/${infraId}/`, { method: 'DELETE' }).then(() => 'deleted', (e: Error) => e.message.slice(0, 3)), {
              timeout: 60_000,
              intervals: [2_000],
            })
            .not.toBe('409');
        }
      }
    });
  }
}
