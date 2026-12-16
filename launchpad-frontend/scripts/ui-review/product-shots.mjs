// Real product frames for the landing. usage: ACCESS= REFRESH= node product-shots.mjs <outDir>
// 2x captures, light theme, reduced motion, after networkidle; crops are done by the caller.
import { chromium } from 'playwright';
import fs from 'node:fs';
const out = process.argv[2]; fs.mkdirSync(out, { recursive: true });
const BASE = process.env.BASE || 'http://127.0.0.1:3000';
const FRAMES = [
  { name: 'overview', route: '/dashboard', width: 1280, height: 800 },
  { name: 'app', route: '/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0001', width: 1280, height: 800 },
  { name: 'infra', route: '/dashboard/infrastructures/0193a4c3-1a00-7c11-8e21-6b4d2f9a0001', width: 1280, height: 800 },
  { name: 'build', route: '/dashboard/applications/0193a4c4-3c00-7e33-a043-8d6f4b1c0004', width: 1280, height: 800 },
  { name: 'wizard', route: '/dashboard/infrastructures/new', width: 1280, height: 800 },
  { name: 'overview-phone', route: '/dashboard', width: 390, height: 844 },
];
const browser = await chromium.launch({ channel: 'chromium', args: ['--disable-features=LocalNetworkAccessChecks,BlockInsecurePrivateNetworkRequests,PrivateNetworkAccessSendPreflights'] });
for (const theme of (process.env.THEMES || 'light,dark').split(',')) {
  for (const f of FRAMES) {
    const ctx = await browser.newContext({ viewport: { width: f.width, height: f.height }, deviceScaleFactor: 2, colorScheme: theme, reducedMotion: 'reduce' });
    await ctx.addInitScript(([a, r, t]) => { localStorage.setItem('theme', t); localStorage.setItem('access_token', a); localStorage.setItem('refresh_token', r); }, [process.env.ACCESS, process.env.REFRESH, theme]);
    const page = await ctx.newPage();
    await page.goto(BASE + f.route, { waitUntil: 'networkidle' });
    await page.waitForTimeout(1500);
    await page.screenshot({ path: `${out}/${f.name}-${theme}.png` });
    await ctx.close();
    console.log(f.name, theme, 'ok');
  }
}
await browser.close();
