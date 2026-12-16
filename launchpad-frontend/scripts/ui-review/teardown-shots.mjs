// Teardown, cost and trial-mode screens against fixture-gateway.mjs.
// Usage: node teardown-shots.mjs <outDir>   Env: BASE, GATEWAY, ACCESS, REFRESH, WIDTHS (default 375,1440), THEMES, ONLY (comma list of scenario names)
// Records axe (WCAG 2.1 AA), console errors, page and dialog horizontal overflow, and the focused element for each.
import { chromium } from 'playwright';
import AxeBuilder from '@axe-core/playwright';
import fs from 'node:fs';
import path from 'node:path';

const [outDir] = process.argv.slice(2);
const BASE = process.env.BASE || 'http://localhost:3000';
const GATEWAY = process.env.GATEWAY || 'http://localhost:18080';
const widths = (process.env.WIDTHS || '375,1440').split(',').map(Number);
const themes = (process.env.THEMES || 'light,dark').split(',');
const only = process.env.ONLY ? process.env.ONLY.split(',') : null;
fs.mkdirSync(outDir, { recursive: true });

const I = { prod: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0001', eks: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0002', gcp: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0003', azure: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0004', pending: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0005', byo: '0193a4c3-1a00-7c11-8e21-6b4d2f9a0006' };
const inf = (id) => `/dashboard/infrastructures/${id}`;
const setNuke = (id, state) => fetch(`${GATEWAY}/__fixture/nuke/${id}/${state}`, { method: 'PUT' });

const openSettingsDelete = async (p) => {
  await p.getByRole('button', { name: 'Settings' }).first().click();
  await p.getByRole('button', { name: 'Delete everything' }).last().click();
};
const dialogReady = (p, text) => p.getByRole('dialog', { name: 'Delete everything' }).getByText(text).first().waitFor({ timeout: 8000 });

const SCENARIOS = [
  { name: 'dialog-plan', route: inf(I.prod), tall: true, run: async (p) => { await p.getByRole('button', { name: 'Delete everything' }).first().click(); await dialogReady(p, 'Shared access stays'); } },
  { name: 'dialog-typed', route: inf(I.prod), tall: true, run: async (p) => {
    await p.getByRole('button', { name: 'Delete everything' }).first().click(); await dialogReady(p, 'Shared access stays');
    await p.getByLabel('Keep database snapshots').check(); await p.getByLabel(/^Type production/).fill('production'); await p.waitForTimeout(500); } },
  { name: 'dialog-plan-409', route: inf(I.pending), tall: true, run: async (p) => { await openSettingsDelete(p); await dialogReady(p, 'Cannot delete yet'); } },
  { name: 'dialog-running', route: inf(I.eks), tall: true, pre: () => setNuke(I.eks, 'running'), run: async (p) => { await openSettingsDelete(p); await dialogReady(p, 'Sweep for strays'); } },
  { name: 'dialog-failed-customer', route: inf(I.gcp), tall: true, run: async (p) => { await openSettingsDelete(p); await dialogReady(p, 'Deletion stopped'); } },
  { name: 'dialog-failed-policy', route: inf(I.azure), tall: true, run: async (p) => { await openSettingsDelete(p); await dialogReady(p, 'Refresh policy first'); } },
  { name: 'dialog-completed-clean', route: inf(I.eks), tall: true, pre: () => setNuke(I.eks, 'completed-clean'), post: () => setNuke(I.eks, 'running'),
    run: async (p) => { await openSettingsDelete(p); await dialogReady(p, 'Nothing left'); } },
  { name: 'dialog-completed-manual', route: inf(I.byo), tall: true, run: async (p) => { await openSettingsDelete(p); await dialogReady(p, 'Deleted, with items remaining'); } },
  { name: 'dialog-removal-command', route: inf(I.byo), tall: true, run: async (p) => {
    await openSettingsDelete(p); await dialogReady(p, 'Deleted, with items remaining');
    await p.getByRole('button', { name: 'Get the removal command' }).click(); await p.getByText('Waiting for the script to report back').waitFor({ timeout: 8000 }); } },
  { name: 'infra-idle', route: inf(I.prod), run: async (p) => { await p.getByRole('status').filter({ hasText: 'looks unused' }).waitFor({ timeout: 8000 }).catch(() => p.getByText('This infrastructure looks unused').waitFor({ timeout: 8000 }));
    await p.getByText('What this includes').click(); await p.getByRole('region', { name: 'Automatic deletion' }).waitFor(); } },
  { name: 'infra-ttl-on', route: inf(I.gcp), run: async (p) => { await p.getByRole('region', { name: 'Automatic deletion' }).getByText(/Deletes itself in/).waitFor({ timeout: 8000 }); } },
  { name: 'wizard-compute', route: '/dashboard/infrastructures/new', run: async (p) => {
    await p.getByRole('button', { name: /Google Cloud/ }).click(); await p.getByRole('button', { name: /^Next/ }).click();
    await p.locator('input').nth(0).fill('ml-staging'); await p.locator('input').nth(1).fill('acme-ml-staging');
    await p.getByRole('button', { name: /^Next/ }).click();
    await p.getByLabel('Delete automatically after').waitFor({ timeout: 8000 }); await p.getByText('What this includes').click(); } },
  { name: 'overview-still-running', route: '/dashboard', run: async (p) => { await p.getByRole('region', { name: 'Still running' }).getByText(/\/day/).first().waitFor({ timeout: 8000 }); } },
  { name: 'org-settings-ttl', route: '/dashboard/settings', run: async (p) => { await p.getByRole('tab', { name: 'Organization' }).click().catch(async () => p.getByText('Organization', { exact: true }).first().click());
    await p.getByLabel(/^Hours \(1 to 720/).waitFor({ timeout: 8000 }); } },
];

const CSP = `default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://avatars.githubusercontent.com https://lh3.googleusercontent.com; connect-src 'self' ${GATEWAY}; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`;
const browser = await chromium.launch({ channel: 'chromium', args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights'] });
const summary = [];
for (const theme of themes) for (const width of widths) {
  for (const sc of SCENARIOS) {
    if (only && !only.includes(sc.name)) continue;
    const ctx = await browser.newContext({ viewport: { width, height: sc.tall ? (width < 600 ? 2600 : 1500) : 900 }, colorScheme: theme });
    await ctx.addInitScript(([a, r, t]) => { try { localStorage.setItem('theme', t); localStorage.setItem('access_token', a); localStorage.setItem('refresh_token', r); } catch {} }, [process.env.ACCESS || '', process.env.REFRESH || '', theme]);
    await ctx.route(`${BASE}/**`, async (route) => {
      if (route.request().resourceType() !== 'document') return route.continue();
      const res = await route.fetch();
      await route.fulfill({ response: res, headers: { ...res.headers(), 'content-security-policy': CSP } });
    });
    const page = await ctx.newPage();
    const errors = [];
    page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 300)); });
    page.on('pageerror', (e) => errors.push('pageerror: ' + String(e).slice(0, 300)));
    let failure = null;
    try {
      if (sc.pre) await sc.pre();
      await page.goto(BASE + sc.route, { waitUntil: 'networkidle' });
      await page.waitForTimeout(500);
      await sc.run(page);
      await page.waitForTimeout(600);
    } catch (e) { failure = String(e.message).split('\n')[0]; }
    await page.addStyleTag({ content: '.h-dvh{height:auto!important;min-height:100dvh}main{overflow:visible!important}[role=dialog]{max-height:none!important}' }).catch(() => {});
    const file = `${sc.name}-${width}-${theme}.png`;
    await page.screenshot({ path: path.join(outDir, file), fullPage: !sc.tall });
    const probe = await page.evaluate(() => {
      window.scrollTo(1e6, 0); const pageOverflow = window.scrollX > 0; window.scrollTo(0, 0);
      const d = document.querySelector('[role=dialog]');
      const dialogOverflow = d ? d.scrollWidth > d.clientWidth + 1 : false;
      const wide = d ? [...d.querySelectorAll('*')].filter((e) => e.getBoundingClientRect().right > d.getBoundingClientRect().right + 1).slice(0, 3).map((e) => e.tagName + '.' + String(e.className).slice(0, 40)) : [];
      const a = document.activeElement;
      return { pageOverflow, dialogOverflow, wide, focus: a ? `${a.tagName}${a.textContent ? ' "' + a.textContent.trim().slice(0, 30) + '"' : ''}` : '' };
    });
    const axe = (await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()).violations.map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, sample: v.nodes[0]?.target?.join(' '), html: v.nodes[0]?.html?.slice(0, 120) }));
    summary.push({ scenario: sc.name, width, theme, file, failure, errors, axe, ...probe });
    await ctx.close();
    if (sc.post) await sc.post();
  }
}
await browser.close();
fs.writeFileSync(path.join(outDir, 'summary.json'), JSON.stringify(summary, null, 2));
for (const s of summary) {
  console.log(`${s.scenario} ${s.width} ${s.theme}${s.failure ? ' FAILED: ' + s.failure : ''}${s.pageOverflow ? ' PAGE-OVERFLOW' : ''}${s.dialogOverflow ? ' DIALOG-OVERFLOW ' + s.wide.join(',') : ''} errors=${s.errors.length} axe=${s.axe.length ? s.axe.map((v) => `${v.id}(${v.n}) ${v.sample}`).join(' | ') : 'clean'} focus=${s.focus}`);
  for (const e of s.errors) console.log('   ', e);
}
