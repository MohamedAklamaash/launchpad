// node wizard.mjs <outDir>  (env ACCESS, REFRESH, BASE)
import { chromium } from 'playwright';
import AxeBuilder from '@axe-core/playwright';
const out = process.argv[2]; const BASE = process.env.BASE || 'http://localhost:3301';
const b = await chromium.launch({ channel: 'chromium', args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests'] });
for (const theme of ['light', 'dark']) {
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: theme });
  await ctx.addInitScript(([a, r, t]) => { localStorage.setItem('theme', t); localStorage.setItem('access_token', a); localStorage.setItem('refresh_token', r); }, [process.env.ACCESS, process.env.REFRESH, theme]);
  const p = await ctx.newPage(); const errs = [];
  p.on('console', (m) => m.type() === 'error' && errs.push(m.text().slice(0, 200)));
  await p.goto(BASE + '/dashboard/infrastructures/new', { waitUntil: 'networkidle' });
  await p.getByRole('button', { name: /Google Cloud/ }).click();
  await p.getByRole('button', { name: /^Next/ }).click();
  await p.locator('input').nth(0).fill('ml-staging');
  await p.locator('input').nth(1).fill('acme-ml-staging');
  await p.screenshot({ path: `${out}/wiz-2-${theme}.png` });
  await p.getByRole('button', { name: /^Next/ }).click();
  await p.screenshot({ path: `${out}/wiz-3-${theme}.png` });
  await p.getByRole('button', { name: /^Next/ }).click();
  await p.waitForTimeout(300);
  await p.screenshot({ path: `${out}/wiz-4-${theme}.png` });
  const axe = (await new AxeBuilder({ page: p }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze()).violations.map((v) => v.id + ':' + v.nodes.length);
  console.log(theme, 'errors', errs.length, errs.join(' | '), 'axe', axe.join(',') || 'clean');
  await ctx.close();
}
await b.close();
