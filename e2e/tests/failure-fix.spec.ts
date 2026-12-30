import type { Page } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { pageApi } from '../support/page-api.ts';

const PHONE = { width: 390, height: 844 };

interface FailureHint {
  code: string;
  reason: string;
  next_step: string;
  steps: string[];
  snippet: { title: string; language: string; code: string } | null;
  deployment_id: string | null;
}

const BUILD_FAILURE: FailureHint = {
  code: 'dockerfile_missing',
  reason: 'The build found no Dockerfile at the configured path.',
  next_step: 'Check the Dockerfile path.',
  steps: [
    "Open the application's Settings and check the Dockerfile path and build context.",
    'If the repository has no Dockerfile, add one named Dockerfile at the root.',
    'Click Retry on the application page.',
  ],
  snippet: { title: 'Dockerfile for a static site served by nginx', language: 'dockerfile', code: 'FROM public.ecr.aws/nginx/nginx:stable\nCOPY dist /usr/share/nginx/html' },
  deployment_id: 'e2e-build-1',
};

const RUNTIME_FAILURE: FailureHint = {
  code: 'health_check_failed',
  reason: 'The load balancer could not get a healthy answer from the app, most often because the app listens on a different port.',
  next_step: 'Check the port.',
  steps: [
    'Open Settings on the application page and note the Port (default 8080).',
    'Listen on that port on 0.0.0.0: read it from the PORT environment variable.',
    'Push the fix or click Retry.',
  ],
  snippet: { title: 'Listen on the PORT Launchpad sets', language: 'javascript', code: "app.listen(process.env.PORT || 8080, '0.0.0.0');" },
  deployment_id: 'e2e-runtime-1',
};

async function openFailedApp(page: Page, hint: FailureHint, rawError: string) {
  await page.goto('/dashboard');
  const infra = (await pageApi<{ id: string; status: string }[]>(page, '/infrastructures/')).find((i) => i.status === 'ACTIVE');
  const app = infra && (await pageApi<{ id: string }[]>(page, `/applications/?infrastructure_id=${infra.id}`))[0];
  test.skip(!app, 'no application to open (run the demo seed)');
  await page.route(new RegExp(`/api/applications/${app!.id}/?(\\?.*)?$`), async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const real = await route.fetch();
    const body = await real.json();
    await route.fulfill({
      response: real,
      json: { ...body, status: 'FAILED', error_message: rawError, failure_hint: hint },
    });
  });
  await page.goto(`/dashboard/applications/${app!.id}`);
  return page.getByRole('alert').filter({ hasText: 'The last deploy failed' });
}

for (const [label, hint, raw] of [
  ['build failure', BUILD_FAILURE, 'Build failed in BUILD: COMMAND_EXECUTION_ERROR\nfailed to read dockerfile: no such file'],
  ['runtime failure', RUNTIME_FAILURE, 'service web failed ELB health checks'],
] as const) {
  test(`a ${label} shows the cause and how to fix it before the raw error`, async ({ page }, info) => {
    const alert = await openFailedApp(page, hint, raw);
    await expect(alert).toBeVisible();
    await expect(alert).toContainText(hint.reason);
    await expect(alert.getByText('How to fix')).toBeVisible();
    for (const step of hint.steps) await expect(alert.getByRole('listitem').filter({ hasText: step })).toBeVisible();
    await expect(alert.getByRole('button', { name: 'Copy' })).toBeVisible();
    await expect(alert.getByLabel(hint.snippet!.title)).toContainText(hint.snippet!.code.split('\n')[0]);
    await expect(alert.getByLabel('Raw error')).toBeHidden();
    await alert.getByText('Show the raw error').click();
    await expect(alert.getByLabel('Raw error')).toContainText(raw.split('\n')[0]);

    await expectAccessible(page, `${label} fix card`);
    await page.setViewportSize(PHONE);
    await expect(alert).toBeVisible();
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
    expect(overflow, 'fix card scrolls sideways at 390 px').toBeLessThanOrEqual(0);
    await expectAccessible(page, `${label} fix card at 390 px`);
    await alert.screenshot({ path: info.outputPath(`${label.replace(' ', '-')}-390.png`) });
  });
}

test('an unrecognised failure shows its first error line, three steps and a report link with the reference', async ({ page }) => {
  const unmatched: FailureHint = {
    code: 'unmatched_failure',
    reason: 'Launchpad does not recognise this failure yet. The first error line is: the gizmo exploded',
    next_step: 'Open the full build log.',
    steps: ['Open the full build log.', 'Retry the same commit.', 'Edit the app settings.'],
    snippet: null,
    deployment_id: 'e2e-unknown-1',
  };
  const alert = await openFailedApp(page, unmatched, 'the gizmo exploded');
  await expect(alert).toContainText('the gizmo exploded');
  await expect(alert.getByRole('listitem')).toHaveCount(3);
  const report = alert.getByRole('link', { name: 'Report this' });
  await expect(report).toHaveAttribute('href', /Reference%3A\+e2e-unknown-1/);
});

test('a failed deploy is never a dead end: Retry and Edit settings sit beside the fix', async ({ page }) => {
  const alert = await openFailedApp(page, BUILD_FAILURE, 'Build failed in BUILD: COMMAND_EXECUTION_ERROR');
  await expect(alert.getByRole('button', { name: 'Retry' })).toBeVisible();
  await alert.getByRole('button', { name: 'Edit settings' }).click();
  await expect(page.getByRole('dialog').getByText('Edit application')).toBeVisible();
});
