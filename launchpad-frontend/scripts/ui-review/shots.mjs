// Usage: node shots.mjs <outDir> <route>[,<route>...]
// Env: BASE (default http://localhost:3000), GATEWAY (default http://localhost:18080),
//      ACCESS, REFRESH (tokens for dashboard routes), WIDTHS (default 375,768,1440),
//      THEMES (default light,dark), AXE=0 to skip axe.
import { chromium } from 'playwright';
import AxeBuilder from '@axe-core/playwright';
import fs from 'node:fs';
import path from 'node:path';

const [outDir, routesArg] = process.argv.slice(2);
const BASE = process.env.BASE || 'http://localhost:3000';
const GATEWAY = process.env.GATEWAY || 'http://localhost:18080';
const widths = (process.env.WIDTHS || '375,768,1440').split(',').map(Number);
const themes = (process.env.THEMES || 'light,dark').split(',');
const routes = routesArg.split(',');
fs.mkdirSync(outDir, { recursive: true });

const CSP = `default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://avatars.githubusercontent.com https://lh3.googleusercontent.com; connect-src 'self' ${GATEWAY}; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`;

const browser = await chromium.launch({ channel: 'chromium', args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights'] });
const summary = [];
for (const theme of themes) {
  for (const width of widths) {
    const ctx = await browser.newContext({ viewport: { width, height: 900 }, colorScheme: theme, deviceScaleFactor: 1 });
    await ctx.addInitScript(([a, r, t]) => {
      try {
        localStorage.setItem('theme', t);
        if (a) { localStorage.setItem('access_token', a); localStorage.setItem('refresh_token', r); }
      } catch {}
    }, [process.env.ACCESS || '', process.env.REFRESH || '', theme]);
    await ctx.route(`${BASE}/**`, async (route) => {
      const req = route.request();
      if (req.resourceType() !== 'document') return route.continue();
      const res = await route.fetch();
      await route.fulfill({ response: res, headers: { ...res.headers(), 'content-security-policy': CSP } });
    });
    for (const r of routes) {
      const page = await ctx.newPage();
      const errors = [];
      page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text().slice(0, 300)); });
      page.on('pageerror', (e) => errors.push('pageerror: ' + String(e).slice(0, 300)));
      await page.goto(BASE + r, { waitUntil: 'networkidle' }).catch((e) => errors.push('goto: ' + e.message));
      await page.waitForTimeout(800);
      // Scroll through once so lazy images and scroll-driven reveals are in their final state.
      await page.evaluate(async () => {
        const step = Math.max(400, window.innerHeight);
        for (let y = 0; y < document.documentElement.scrollHeight; y += step) { window.scrollTo(0, y); await new Promise((r) => setTimeout(r, 60)); }
        window.scrollTo(0, 0);
      }).catch(() => {});
      await page.waitForTimeout(600);
      const name = `${r.replace(/[^a-z0-9]+/gi, '_').replace(/^_|_$/g, '') || 'root'}-${width}-${theme}.png`;
      await page.addStyleTag({ content: '.h-dvh{height:auto!important;min-height:100dvh}main{overflow:visible!important}' }).catch(() => {});
      await page.screenshot({ path: path.join(outDir, name), fullPage: true });
      // User-visible overflow only: Chrome reports a wider scrollWidth for a scroll container that holds a
      // wide table even when the page itself cannot scroll sideways, so probe the scroll range instead.
      const overflow = await page.evaluate(() => {
        window.scrollTo(1e6, 0);
        const x = window.scrollX;
        window.scrollTo(0, 0);
        return x > 0;
      });
      let axe = null;
      if (process.env.AXE !== '0' && (width === 1440 || width === 375)) {
        const res = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
        axe = res.violations.map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, sample: v.nodes[0]?.target?.join(' ') }));
      }
      summary.push({ route: r, width, theme, shot: name, overflow, errors, axe });
      await page.close();
    }
    await ctx.close();
  }
}
await browser.close();
fs.writeFileSync(path.join(outDir, 'summary.json'), JSON.stringify(summary, null, 2));
for (const s of summary) {
  const ax = s.axe ? (s.axe.length ? s.axe.map((v) => `${v.id}(${v.impact},${v.n}) ${v.sample}`).join(' | ') : 'axe-clean') : '';
  console.log(`${s.route} ${s.width} ${s.theme}${s.overflow ? ' OVERFLOW' : ''} errors=${s.errors.length} ${ax}`);
  for (const e of s.errors) console.log('   ', e);
}
