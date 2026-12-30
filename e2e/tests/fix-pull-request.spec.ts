import type { Page, Request } from '@playwright/test';
import { test, expect, expectAccessible } from '../support/fixtures.ts';
import { pageApi } from '../support/page-api.ts';

const PHONE = { width: 390, height: 844 };
const FIX_ID = 'node-start-script';

const HINT = {
  code: 'buildpacks_no_start_entry',
  reason: 'The build finished but Launchpad found no command that starts the app.',
  next_step: 'Add a start script.',
  steps: ['Open package.json.', 'Add a "start" script that runs your server.', 'Push the change and retry.'],
  snippet: { title: 'package.json scripts', language: 'json', code: '"scripts": { "start": "node server.js" }' },
  deployment_id: 'e2e-fix-1',
};

const ACCESS_OK = { can_write: true, identity: 'alice', reason: '', message: '', reconnect: '' };

const LINES = [
  { type: 'hunk', text: '@@ -1,5 +1,8 @@', old_no: null, new_no: null },
  { type: 'ctx', text: '{', old_no: 1, new_no: 1 },
  { type: 'ctx', text: '  "name": "shop",', old_no: 2, new_no: 2 },
  { type: 'add', text: '  "scripts": {', old_no: null, new_no: 3 },
  { type: 'add', text: '    "start": "node server.js"', old_no: null, new_no: 4 },
  { type: 'add', text: '  },', old_no: null, new_no: 5 },
  { type: 'ctx', text: '  "main": "server.js"', old_no: 3, new_no: 6 },
];

function list(over: Record<string, unknown> = {}, files: unknown[] | null = null) {
  return {
    supported: true,
    provider: 'github',
    provider_label: 'GitHub',
    request_noun: 'pull request',
    repository: 'acme/shop',
    branch: 'main',
    build_context: '',
    redeploy: 'auto_deploy',
    access: ACCESS_OK,
    proposals: [
      {
        id: FIX_ID,
        title: 'Add a start script to package.json',
        explanation: 'Launchpad runs your app with its start script, and package.json has none.',
        addresses: ['buildpacks_no_start_entry'],
        resolves_refusal: false,
        files: files ?? [{ path: 'package.json', status: 'modified', mode: '100644', previous_mode: null, lines: LINES }],
      },
    ],
    ...over,
  };
}

interface Seen {
  created: Request[];
  reconnects: number;
}

async function openFailedApp(page: Page, body: unknown, create: { status: number; json: unknown } = { status: 201, json: null }): Promise<Seen> {
  const seen: Seen = { created: [], reconnects: 0 };
  await page.route('**/api/infrastructures/capabilities**', async (route) => {
    const real = await route.fetch();
    await route.fulfill({ response: real, json: { ...(await real.json()), fix_pull_requests: true } });
  });
  await page.goto('/dashboard');
  const infra = (await pageApi<{ id: string; status: string }[]>(page, '/infrastructures/')).find((i) => i.status === 'ACTIVE');
  const app = infra && (await pageApi<{ id: string }[]>(page, `/applications/?infrastructure_id=${infra.id}`))[0];
  test.skip(!app, 'no application to open (run the demo seed)');
  const base = `**/api/applications/${app!.id}`;
  await page.route(new RegExp(`/api/applications/${app!.id}/?(\\?.*)?$`), async (route) => {
    if (route.request().method() !== 'GET') return route.continue();
    const real = await route.fetch();
    await route.fulfill({ response: real, json: { ...(await real.json()), status: 'FAILED', error_message: 'no start entry', failure_hint: HINT } });
  });
  await page.route(`${base}/fix-proposals`, (route) => route.fulfill({ json: body }));
  await page.route(`${base}/fix-proposals/${FIX_ID}/pull-request`, (route) => {
    seen.created.push(route.request());
    return route.fulfill({ status: create.status, json: create.json });
  });
  await page.route('**/api/user/github/link', (route) => {
    seen.reconnects += 1;
    return route.fulfill({ json: { url: '/dashboard' } });
  });
  await page.goto(`/dashboard/applications/${app!.id}`);
  return seen;
}

const card = (page: Page) => page.getByRole('alert').filter({ hasText: 'The last deploy failed' });
const dialog = (page: Page) => page.getByRole('dialog');

test('the failure card offers a pull request and the dialog shows the exact change before anything is written', async ({ page }, info) => {
  const seen = await openFailedApp(page, list());
  const open = card(page).getByRole('button', { name: 'Create a pull request with this fix' });
  await expect(open).toBeVisible();
  await expect(open).toHaveAttribute('data-fix-id', FIX_ID);
  await open.click();

  const d = dialog(page);
  await expect(d.getByRole('heading', { name: 'Add a start script to package.json' })).toBeVisible();
  await expect(d).toContainText('acme/shop');
  await expect(d).toContainText('launchpad/fix-node-start-script');
  await expect(d).toContainText('alice on GitHub');
  const file = d.getByRole('region', { name: 'Changes to package.json' });
  await expect(file).toContainText('"start": "node server.js"');
  await expect(file.getByRole('row').filter({ hasText: '"start": "node server.js"' })).toContainText('4');
  await expect(d.getByRole('button', { name: 'Create pull request' })).toBeEnabled();
  expect(seen.created, 'nothing is created before the primary button is clicked').toHaveLength(0);

  await expectAccessible(page, 'fix pull request dialog');
  await page.setViewportSize(PHONE);
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'dialog scrolls the page sideways at 390 px').toBeLessThanOrEqual(0);
  await expectAccessible(page, 'fix pull request dialog at 390 px');
  await d.screenshot({ path: info.outputPath('fix-pull-request-dialog-390.png') });
});

test('creating the pull request shows the link and says Launchpad redeploys on merge', async ({ page }) => {
  const result = { pull_request: { number: 7, url: 'https://github.com/acme/shop/pull/7', created: true }, branch: 'launchpad/fix-node-start-script', label: 'GitHub', request_noun: 'pull request' };
  const seen = await openFailedApp(page, list(), { status: 201, json: result });
  await card(page).getByRole('button', { name: 'Create a pull request with this fix' }).click();
  await dialog(page).getByRole('button', { name: 'Create pull request' }).click();

  await expect(dialog(page).getByText('Pull request opened')).toBeVisible();
  await expect(dialog(page).getByText('We will redeploy when you merge it')).toBeVisible();
  await expect(dialog(page).getByRole('link', { name: /View the pull request on GitHub/ })).toHaveAttribute('href', 'https://github.com/acme/shop/pull/7');
  expect(seen.created).toHaveLength(1);
  expect(seen.created[0].method()).toBe('POST');
});

test('a token that cannot write says why, offers to reconnect and keeps the manual steps', async ({ page }) => {
  const blocked = { can_write: false, identity: 'alice', reason: 'fix_write_scope_missing', message: 'This GitHub sign-in only has the read:user permissions.', reconnect: 'oauth' };
  const seen = await openFailedApp(page, list({ access: blocked }));
  await expect(card(page).getByText('How to fix')).toBeVisible();
  await card(page).getByRole('button', { name: 'Create a pull request with this fix' }).click();

  const d = dialog(page);
  await expect(d.getByText('The connected sign-in cannot write to this repository')).toBeVisible();
  await expect(d.getByRole('button', { name: 'Create pull request' })).toBeDisabled();
  await d.getByRole('button', { name: 'Reconnect with write access' }).click();
  await expect.poll(() => seen.reconnects).toBe(1);
  expect(seen.created).toHaveLength(0);
});

test('a refused push shows the cause and numbered steps from the API, and the dialog stays open', async ({ page }) => {
  const refusal = {
    error: 'GitHub refused to create the branch: this account cannot push to the repository.',
    code: 'fix_no_push_access',
    failure_hint: {
      code: 'fix_no_push_access',
      reason: 'Your account on the git provider cannot push a branch to this repository.',
      next_step: 'Ask for write access.',
      steps: ['Ask the repository owner for write access.', 'Or make the change yourself with the snippet in the fix card.'],
      snippet: null,
    },
    access: null,
  };
  await openFailedApp(page, list(), { status: 403, json: refusal });
  await card(page).getByRole('button', { name: 'Create a pull request with this fix' }).click();
  await dialog(page).getByRole('button', { name: 'Create pull request' }).click();

  const failure = dialog(page).getByRole('alert');
  await expect(failure).toContainText('Your account on the git provider cannot push a branch');
  await expect(failure.getByRole('listitem').first()).toContainText('Ask the repository owner for write access.');
  await expect(dialog(page).getByRole('button', { name: 'Create pull request' })).toBeEnabled();
});

test('a mode-only fix says the file text is not changed', async ({ page }) => {
  const files = [{ path: 'start.sh', status: 'mode', mode: '100755', previous_mode: '100644', lines: [] }];
  await openFailedApp(page, list({}, files));
  await card(page).getByRole('button', { name: 'Create a pull request with this fix' }).click();
  await expect(dialog(page).getByRole('region', { name: 'Changes to start.sh' })).toContainText('Mode 100644 to 100755: marked executable');
});
