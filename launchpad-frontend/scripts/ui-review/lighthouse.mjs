// Usage: node lighthouse.mjs <outDir> <route>[,<route>...]
// Env: BASE (default http://localhost:3000), ACCESS, REFRESH (tokens; routes under /dashboard
//      run signed in, everything else signed out), RUNS (default 3, median reported),
//      FORM (mobile|desktop, default mobile), PORT (CDP port, default 9333).
// Serve BASE through Caddy (deploy/ec2/Caddyfile) so headers, compression and CSP match production.
import { chromium } from 'playwright';
import lighthouse from 'lighthouse';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const [outDir, routesArg] = process.argv.slice(2);
const BASE = process.env.BASE || 'http://localhost:3000';
const RUNS = Number(process.env.RUNS || 3);
const FORM = process.env.FORM || 'mobile';
const PORT = Number(process.env.PORT || 9333);
const routes = routesArg.split(',');
fs.mkdirSync(outDir, { recursive: true });

const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'lp-lh-'));
const ctx = await chromium.launchPersistentContext(userDataDir, {
  channel: 'chromium',
  args: [`--remote-debugging-port=${PORT}`],
});

async function setTokens(signedIn) {
  const page = await ctx.newPage();
  await page.goto(BASE + '/robots.txt');
  await page.evaluate(([a, r]) => {
    localStorage.clear();
    if (a) {
      localStorage.setItem('access_token', a);
      localStorage.setItem('refresh_token', r);
    }
  }, signedIn ? [process.env.ACCESS, process.env.REFRESH] : ['', '']);
  await page.close();
}

const flags = {
  port: PORT,
  output: 'json',
  logLevel: 'error',
  disableStorageReset: true,
  onlyCategories: ['performance', 'accessibility', 'best-practices', 'seo'],
  formFactor: FORM,
  screenEmulation: FORM === 'desktop'
    ? { mobile: false, width: 1350, height: 940, deviceScaleFactor: 1, disabled: false }
    : { mobile: true, width: 412, height: 823, deviceScaleFactor: 1.75, disabled: false },
  ...(FORM === 'desktop' && { throttling: { rttMs: 40, throughputKbps: 10240, cpuSlowdownMultiplier: 1, requestLatencyMs: 0, downloadThroughputKbps: 0, uploadThroughputKbps: 0 } }),
};

// disableStorageReset keeps the tokens but also the HTTP cache: clear it so every run is cold.
const cdp = await ctx.newCDPSession(ctx.pages()[0] || (await ctx.newPage()));
const median = (xs) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];
const AUDITS = ['first-contentful-paint', 'largest-contentful-paint', 'total-blocking-time', 'cumulative-layout-shift', 'speed-index', 'interactive'];
const rows = [];
let signedIn = null;
for (const r of routes) {
  const wantSignedIn = r.startsWith('/dashboard');
  if (wantSignedIn !== signedIn) await setTokens((signedIn = wantSignedIn));
  const runs = [];
  for (let i = 0; i < RUNS; i++) {
    await cdp.send('Network.clearBrowserCache');
    const { lhr } = await lighthouse(BASE + r, flags);
    runs.push(lhr);
    if (i === 0) fs.writeFileSync(path.join(outDir, `${r.replace(/[^a-z0-9]+/gi, '_').replace(/^_|_$/g, '') || 'root'}-${FORM}.json`), JSON.stringify(lhr));
  }
  const score = (c) => median(runs.map((l) => Math.round((l.categories[c]?.score ?? 0) * 100)));
  const metric = (a) => median(runs.map((l) => l.audits[a]?.numericValue ?? NaN));
  const transfer = (type) => median(runs.map((l) => (l.audits['resource-summary']?.details?.items || []).find((x) => x.resourceType === type)?.transferSize ?? 0));
  const fails = runs[0] && ['accessibility', 'best-practices', 'seo'].flatMap((c) =>
    runs[0].categories[c].auditRefs.filter((a) => a.weight > 0 && runs[0].audits[a.id].score !== null && runs[0].audits[a.id].score < 1).map((a) => `${c}:${a.id}`));
  rows.push({
    route: r, form: FORM,
    perf: score('performance'), a11y: score('accessibility'), bp: score('best-practices'), seo: score('seo'),
    fcp: Math.round(metric(AUDITS[0])), lcp: Math.round(metric(AUDITS[1])), tbt: Math.round(metric(AUDITS[2])),
    cls: +metric(AUDITS[3]).toFixed(3), si: Math.round(metric(AUDITS[4])),
    kb: Math.round(transfer('total') / 1024), jsKb: Math.round(transfer('script') / 1024), fontKb: Math.round(transfer('font') / 1024), fails,
  });
  console.log(JSON.stringify(rows.at(-1)));
}
await ctx.close();
fs.rmSync(userDataDir, { recursive: true, force: true });
fs.writeFileSync(path.join(outDir, `summary-${FORM}.json`), JSON.stringify(rows, null, 2));
