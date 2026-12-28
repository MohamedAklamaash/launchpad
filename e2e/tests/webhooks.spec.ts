import { createHmac, randomBytes, randomUUID } from 'node:crypto';
import { request as playwrightRequest, type APIRequestContext, type APIResponse, type Page } from '@playwright/test';
import { test, expect } from '../support/fixtures.ts';
import { env } from '../support/env.ts';
import { pageApi } from '../support/page-api.ts';

// GitHub push webhooks through the real edge: Caddy -> gateway -> application-service, on a
// disposable app this spec creates and deletes. Every delivery is signed the way GitHub signs it.
// The gateway rate-limit probe runs only when E2E_GATEWAY_LIMIT names the stack's MAX_USER_REQUESTS:
// it spends this client's whole window, so run it alone (e2e/README.md, "Webhook suite").

interface Infra {
  id: string;
  cloud_provider: string;
  status: string;
}
interface AppRow {
  id: string;
  name: string;
  status: string;
}
interface AppDetail extends AppRow {
  url: string;
  branch: string;
  auto_deploy_paused: boolean;
  webhook_configured: boolean;
  last_webhook_result: string | null;
}
interface Deployment {
  id: string;
  commit_sha: string | null;
  status: string;
  triggered_by: string;
  rollback_addressable: boolean;
}
interface Creds {
  webhook_url: string;
  secret: string;
  instructions: string;
}

const UNIFORM_401 = { error: 'Invalid signature' };
const BURST = 1100;
const sha = () => randomBytes(20).toString('hex');
const sign = (secret: string, body: string | Buffer) => 'sha256=' + createHmac('sha256', secret).update(body).digest('hex');

let edge: APIRequestContext;
let appId = '';
let secret = '';
let branch = 'main';
let replay: { body: string; delivery: string } | undefined;

function deliver(
  id: string,
  body: string | Buffer,
  opts: { event?: string; secret?: string | null; signature?: string; delivery?: string; headers?: Record<string, string> } = {},
): Promise<APIResponse> {
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    'User-Agent': 'GitHub-Hookshot/e2e',
    'X-GitHub-Event': opts.event ?? 'push',
    'X-GitHub-Delivery': opts.delivery ?? randomUUID(),
    ...opts.headers,
  };
  const key = opts.secret === undefined ? secret : opts.secret;
  if (opts.signature !== undefined) headers['X-Hub-Signature-256'] = opts.signature;
  else if (key !== null) headers['X-Hub-Signature-256'] = sign(key, body);
  // A Buffer goes out byte for byte; a string that is not valid JSON would be JSON-encoded first.
  return edge.post(`/api/webhooks/github/${id}`, { headers, data: Buffer.from(body), failOnStatusCode: false });
}

const push = (ref: string, after = sha(), extra: Record<string, unknown> = {}) =>
  JSON.stringify({ ref, before: sha(), after, deleted: false, repository: { full_name: 'acme/e2e' }, ...extra });

async function deployments(page: Page): Promise<Deployment[]> {
  return pageApi<Deployment[]>(page, `/applications/${appId}/deployments`);
}

async function settled(page: Page) {
  await expect
    .poll(async () => (await pageApi<AppDetail>(page, `/applications/${appId}/`)).status, { timeout: 180_000, intervals: [2_000] })
    .toMatch(/^(ACTIVE|FAILED)$/);
}

async function expectNoNewDeployment(page: Page, before: number) {
  await page.waitForTimeout(4_000);
  expect((await deployments(page)).length).toBe(before);
}

async function rotate(page: Page): Promise<Creds> {
  return pageApi<Creds>(page, `/applications/${appId}/webhook-secret`, { method: 'POST', body: {} });
}

test.describe('GitHub webhooks through the edge', () => {
  test.describe.configure({ mode: 'serial', timeout: 300_000 });

  test.beforeAll(async () => {
    edge = await playwrightRequest.newContext({ baseURL: env.apiURL(), ignoreHTTPSErrors: env.ignoreHttpsErrors() });
  });
  test.afterAll(async () => {
    await edge?.dispose();
  });

  test('setup: a disposable app on an Active infrastructure, first deploy settled', async ({ page }) => {
    await page.goto('/dashboard');
    const infras = await pageApi<Infra[]>(page, '/infrastructures/');
    const infra = infras.find((i) => i.cloud_provider === 'aws' && i.status === 'ACTIVE') ?? infras.find((i) => i.status === 'ACTIVE');
    test.skip(!infra, 'no Active infrastructure (run the demo seed)');
    const template = (await pageApi<AppRow[]>(page, `/applications/?infrastructure_id=${infra!.id}`))[0];
    const source = template ? await pageApi<AppDetail>(page, `/applications/${template.id}/`) : undefined;
    branch = source?.branch || 'main';
    const created = await pageApi<{ id: string }>(page, '/applications/', {
      body: {
        name: `wh-e2e-${Date.now().toString(36)}`,
        infrastructure_id: infra!.id,
        project_remote_url: source?.url || 'https://github.com/acme-robotics/storefront',
        project_branch: branch,
        port: 8080,
      },
    });
    appId = created.id;
    await settled(page);
  });

  test('dashboard: generate shows the URL, secret and instructions once; rotate invalidates the old secret', async ({ page }) => {
    test.skip(!appId, 'setup did not create an app');
    await page.goto(`/dashboard/applications/${appId}`);
    const section = page.locator('section#auto-deploy');
    await expect(section.getByRole('heading', { name: 'Auto-deploy on push' })).toBeVisible();

    const issued = page.waitForResponse((r) => r.url().includes(`/applications/${appId}/webhook-secret`) && r.request().method() === 'POST');
    await section.getByRole('button', { name: 'Generate webhook secret' }).click();
    const first = (await (await issued).json()) as Creds;
    expect(first.webhook_url).toMatch(new RegExp(`/api/webhooks/github/${appId}$`));
    expect(first.secret.length).toBeGreaterThanOrEqual(32);
    await expect(section.getByText('This secret is shown once')).toBeVisible();
    await expect(section.getByText(first.webhook_url, { exact: true })).toBeVisible();
    await expect(section.getByText(first.secret, { exact: true })).toBeVisible();
    await expect(section.getByText(/Settings > Webhooks > Add webhook/)).toBeVisible();
    await expect(section.getByRole('button', { name: 'Copy webhook secret' })).toBeVisible();

    secret = first.secret;
    expect((await deliver(appId, '{"zen":"ok"}', { event: 'ping' })).status()).toBe(200);

    await page.reload();
    await expect(section.getByText(first.secret, { exact: true })).toHaveCount(0);
    await expect(section.getByTestId('webhook-status')).toHaveText(/ping received/);

    const rotated = page.waitForResponse((r) => r.url().includes(`/applications/${appId}/webhook-secret`) && r.request().method() === 'POST');
    await section.getByRole('button', { name: 'Rotate secret' }).click();
    const second = (await (await rotated).json()) as Creds;
    expect(second.secret).not.toBe(first.secret);
    expect(second.webhook_url).toBe(first.webhook_url);
    await expect(section.getByText(second.secret, { exact: true })).toBeVisible();

    const stale = await deliver(appId, '{"zen":"ok"}', { event: 'ping', secret: first.secret });
    expect(stale.status()).toBe(401);
    expect(await stale.json()).toEqual(UNIFORM_401);
    secret = second.secret;
    expect((await deliver(appId, '{"zen":"ok"}', { event: 'ping' })).status()).toBe(200);
  });

  test('ping answers pong', async () => {
    test.skip(!secret, 'no webhook secret');
    const r = await deliver(appId, JSON.stringify({ zen: 'Keep it logically awesome.', hook_id: 1 }), { event: 'ping' });
    expect(r.status()).toBe(200);
    expect(await r.json()).toEqual({ status: 'pong' });
  });

  test('push to the tracked branch deploys once, records the commit; a redelivery is idempotent', async ({ page }) => {
    test.skip(!secret, 'no webhook secret');
    await page.goto('/dashboard');
    const before = (await deployments(page)).length;
    const after = sha();
    const body = push(`refs/heads/${branch}`, after);
    const delivery = randomUUID();

    const r = await deliver(appId, body, { delivery });
    expect(r.status()).toBe(202);
    expect(await r.json()).toEqual({ status: 'accepted', application_id: appId });

    const dup = await deliver(appId, body, { delivery });
    expect(dup.status()).toBe(200);
    expect((await dup.json()).status).toBe('duplicate');
    replay = { body, delivery };

    await expect.poll(async () => (await deployments(page)).length, { timeout: 120_000, intervals: [2_000] }).toBe(before + 1);
    await settled(page);
    const rows = await deployments(page);
    expect(rows.length).toBe(before + 1);
    const row = rows.find((d) => d.commit_sha === after);
    expect(row, `a deployment row for ${after}`).toBeTruthy();
    expect((await pageApi<AppDetail>(page, `/applications/${appId}/`)).last_webhook_result).toBe('duplicate');
  });

  test('pushes that must not deploy: other branch, tag, branch deletion, delete event, malformed JSON', async ({ page }) => {
    test.skip(!secret, 'no webhook secret');
    await page.goto('/dashboard');
    const before = (await deployments(page)).length;

    const other = await deliver(appId, push('refs/heads/e2e-feature'));
    expect(other.status()).toBe(200);
    expect(await other.json()).toMatchObject({ status: 'ignored' });

    const tag = await deliver(appId, push('refs/tags/v9.9.9'));
    expect(tag.status()).toBe(200);
    expect(await tag.json()).toMatchObject({ status: 'ignored' });

    const deletion = await deliver(appId, push(`refs/heads/${branch}`, '0'.repeat(40), { deleted: true }));
    expect(deletion.status()).toBe(200);
    expect(await deletion.json()).toMatchObject({ status: 'ignored', reason: 'branch deleted' });

    const deleteEvent = await deliver(appId, JSON.stringify({ ref: branch, ref_type: 'branch' }), { event: 'delete' });
    expect(deleteEvent.status()).toBe(200);
    expect(await deleteEvent.json()).toMatchObject({ status: 'ignored', event: 'delete' });

    const malformed = await deliver(appId, '{"ref": "refs/heads/' + branch + '", "after": ');
    expect(malformed.status()).toBe(400);

    await expectNoNewDeployment(page, before);
  });

  test('bad, missing and wrong-secret signatures and unknown apps get one identical 401', async () => {
    test.skip(!secret, 'no webhook secret');
    const body = push(`refs/heads/${branch}`);
    const cases: [string, Promise<APIResponse>][] = [
      ['missing', deliver(appId, body, { secret: null })],
      ['malformed', deliver(appId, body, { signature: 'sha1=' + '0'.repeat(40) })],
      ['forged', deliver(appId, body, { signature: 'sha256=' + '0'.repeat(64) })],
      ['wrong secret', deliver(appId, body, { secret: randomBytes(32).toString('hex') })],
      ['signed over another body', deliver(appId, body, { signature: sign(secret, body + ' ') })],
      ['unknown app', deliver(randomUUID(), body)],
    ];
    for (const [label, pending] of cases) {
      const r = await pending;
      expect(r.status(), label).toBe(401);
      expect(await r.json(), label).toEqual(UNIFORM_401);
    }
  });

  test('bodies over the cap are refused before they reach the app', async ({ page }) => {
    test.skip(!secret, 'no webhook secret');
    await page.goto('/dashboard');
    const before = (await deployments(page)).length;
    const padded = (bytes: number) => push(`refs/heads/${branch}`, sha(), { padding: 'x'.repeat(bytes) });

    const overEdge = await deliver(appId, padded(3_500_000));
    expect(overEdge.status()).toBe(413);

    const overApp = await deliver(appId, padded(2_700_000));
    expect(overApp.status(), 'under the edge cap, over the 2.5 MiB application-service limit').toBe(413);

    await expectNoNewDeployment(page, before);
  });

  test('replaying an earlier delivery does not deploy again', async ({ page }) => {
    test.skip(!replay, 'no earlier delivery to replay');
    await page.goto('/dashboard');
    const before = (await deployments(page)).length;
    const r = await deliver(appId, replay!.body, { delivery: replay!.delivery });
    expect(r.status()).toBe(200);
    expect((await r.json()).status).toBe('duplicate');
    const fresh = await deliver(appId, replay!.body, { delivery: randomUUID() });
    expect(fresh.status()).toBe(200);
    expect((await fresh.json()).status).toBe('duplicate');
    await expectNoNewDeployment(page, before);
  });

  test(`a burst of ${BURST} concurrent deliveries is never rate limited`, async () => {
    test.skip(!secret, 'no webhook secret');
    const statuses: number[] = [];
    const queue = Array.from({ length: BURST }, (_, i) => JSON.stringify({ zen: 'burst', hook_id: i }));
    const lanes = Array.from({ length: 50 }, async () => {
      for (let body = queue.pop(); body !== undefined; body = queue.pop()) {
        statuses.push((await deliver(appId, body, { event: 'ping' })).status());
      }
    });
    await Promise.all(lanes);
    const counts = statuses.reduce<Record<number, number>>((acc, s) => ({ ...acc, [s]: (acc[s] ?? 0) + 1 }), {});
    expect(counts).toEqual({ 200: BURST });
  });

  test('auto-deploy paused by a rollback: a push is accepted and not deployed, resume re-arms it', async ({ page }) => {
    test.skip(!secret, 'no webhook secret');
    await page.goto('/dashboard');
    const rows = await deployments(page);
    const target = rows.find((d, i) => i > 0 && d.rollback_addressable && d.status === 'SUCCEEDED') ?? rows.slice(1).find((d) => d.rollback_addressable);
    test.skip(!target, 'no earlier deployment to roll back to');
    await pageApi(page, `/applications/${appId}/deployments/${target!.id}/rollback/`, { method: 'POST', body: {} });
    await expect.poll(async () => (await pageApi<AppDetail>(page, `/applications/${appId}/`)).auto_deploy_paused, { timeout: 60_000 }).toBe(true);
    await settled(page);

    const before = (await deployments(page)).length;
    const r = await deliver(appId, push(`refs/heads/${branch}`));
    expect(r.status()).toBe(200);
    expect(await r.json()).toMatchObject({ status: 'ignored', reason: 'auto-deploy paused' });
    await expectNoNewDeployment(page, before);

    await pageApi(page, `/applications/${appId}/resume-auto-deploy/`, { method: 'POST', body: {} });
    expect((await pageApi<AppDetail>(page, `/applications/${appId}/`)).auto_deploy_paused).toBe(false);
  });

  test('a deleted app answers like an unknown one', async ({ page, guard }) => {
    test.skip(!appId, 'setup did not create an app');
    guard.allowResponse(404, new RegExp(`/api/applications/${appId}(/|$)`));
    await page.goto('/dashboard');
    await settled(page);
    await pageApi(page, `/applications/${appId}/`, { method: 'DELETE' });
    await expect
      .poll(
        async () => page.evaluate(async (id) => (await fetch(`/api/applications/${id}/`, { headers: { Authorization: `Bearer ${localStorage.getItem('access_token')}` } })).status, appId),
        { timeout: 180_000, intervals: [3_000] },
      )
      .toBe(404);
    const r = await deliver(appId, push(`refs/heads/${branch}`));
    expect(r.status()).toBe(401);
    expect(await r.json()).toEqual(UNIFORM_401);
    appId = '';
  });

  test('gateway: the webhook route is exempt, other routes stay limited per client', async () => {
    const limit = Number(process.env.E2E_GATEWAY_LIMIT || 0);
    test.skip(!limit, 'set E2E_GATEWAY_LIMIT to the stack MAX_USER_REQUESTS (spends the window; run alone)');
    let limited = 0;
    for (let i = 0; i < limit + 25 && limited === 0; i += 25) {
      const batch = await Promise.all(Array.from({ length: 25 }, () => edge.get('/api/applications/', { failOnStatusCode: false })));
      limited += batch.filter((r) => r.status() === 429).length;
    }
    expect(limited, 'a non-webhook route returns 429 once the window is spent').toBeGreaterThan(0);

    const spoofed = await edge.get('/api/applications/', { headers: { 'X-Forwarded-For': '203.0.113.7' }, failOnStatusCode: false });
    expect(spoofed.status(), 'a forged X-Forwarded-For does not open a new window').toBe(429);
    expect(spoofed.headers()['retry-after']).toBeTruthy();

    const hook = await deliver(randomUUID(), '{}', { event: 'ping', secret: 'x' });
    expect(hook.status(), 'webhooks still reach the app while the client is limited').toBe(401);
  });
});
