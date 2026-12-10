// node connect.mjs <outDir>  (env ACCESS_TOKEN, REFRESH_TOKEN; frontend built with NEXT_PUBLIC_LAUNCHPAD_SCRIPT_REF set)
// Runs the new-infrastructure wizard to the post-create onboarding screen for each provider.
import { chromium } from 'playwright';
import AxeBuilder from '@axe-core/playwright';
const BASE = 'http://localhost:3301'; const out = process.argv[2];
const b = await chromium.launch({ channel: 'chromium', args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests'] });
for (const [provider, theme, width] of [['AWS','light',1440],['Google Cloud','dark',1440],['AWS','dark',375],['Azure','light',375]]) {
  const ctx = await b.newContext({ viewport: { width, height: 900 }, colorScheme: theme });
  await ctx.addInitScript(([a, r, t]) => { localStorage.setItem('theme', t); localStorage.setItem('access_token', a); localStorage.setItem('refresh_token', r); }, [process.env.ACCESS_TOKEN, process.env.REFRESH_TOKEN, theme]);
  const p = await ctx.newPage(); const errs = [];
  p.on('console', (m) => m.type() === 'error' && errs.push(m.text().slice(0, 200)));
  await p.goto(BASE + '/dashboard/infrastructures/new', { waitUntil: 'networkidle' });
  await p.getByRole('group', { name: 'Cloud provider' }).getByRole('button', { name: new RegExp('^' + provider) }).click();
  await p.getByRole('button', { name: /^Next/ }).click();
  await p.getByRole('textbox', { name: 'Name' }).fill('edge-' + theme);
  const id = p.getByRole('textbox').nth(1); await id.fill((await id.getAttribute('placeholder')) || 'x');
  await p.getByRole('button', { name: /^Next/ }).click();
  await p.getByRole('button', { name: /^Next/ }).click();
  await p.getByRole('button', { name: 'Create infrastructure' }).click();
  await p.getByLabel('Onboarding command').first().waitFor({ timeout: 15000 }).catch((e) => errs.push('no command: ' + e.message.slice(0, 80)));
  await p.waitForTimeout(600);
  await p.addStyleTag({ content: '.h-dvh{height:auto!important}main{overflow:visible!important}' });
  const f = `${out}/connect-${provider.replace(' ', '')}-${theme}-${width}.png`;
  await p.screenshot({ path: f, fullPage: true });
  const axe = (await new AxeBuilder({ page: p }).withTags(['wcag2a','wcag2aa','wcag21aa']).analyze()).violations.map((v) => `${v.id}(${v.nodes.length}) ${v.nodes[0]?.target}`);
  const overflow = await p.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
  console.log(provider, theme, width, 'errors', errs.length, errs.join(' | '), overflow ? 'OVERFLOW' : '', 'axe', axe.join(', ') || 'clean');
  await ctx.close();
}
await b.close();
