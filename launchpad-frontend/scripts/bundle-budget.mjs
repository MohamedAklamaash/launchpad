// Fails when a prerendered page's first-load JavaScript (every script its HTML references,
// gzipped) exceeds its budget. Run after `next build`: node scripts/bundle-budget.mjs
// Budgets sit a few percent above the sizes at the time they were set (2026-12-11: public pages
// 201-243 KB, dashboard 316-327 KB). Raise one only with a reason in the commit message.
// 2026-12-30: /dashboard 358 -> 362; the install, build and start command fields with the What runs preview (new application wizard and edit sheet) took /dashboard/applications/new to 358.8.
// 2026-12-30: /dashboard 352 -> 358; the connected-accounts rows, the repository picker (source chips, per-source errors, keyboard combobox) and the first-run code step share one source-mark registry; the wizard and settings pages sat at 353.6 and 352.4.
// 2026-12-30: / 258 -> 262; /login gained Google sign-in, email sign-up (lazy chunk) and their error copy, and sat at 257.9-258.0.
// 2026-12-29: /dashboard 345 -> 352; the settings page gained the change-password card (shared api-error and password-policy code), and other dashboard pages already sat at 344.6.
import fs from 'node:fs';
import path from 'node:path';
import zlib from 'node:zlib';

const BUDGETS = [
  { prefix: '/dashboard', kb: 362 },
  { prefix: '/', kb: 262 },
];
const budgetFor = (route) => BUDGETS.find((b) => route === b.prefix || route.startsWith(b.prefix === '/' ? '/' : `${b.prefix}/`)).kb;
const root = path.resolve(import.meta.dirname, '..');
const appDir = path.join(root, '.next/server/app');
const staticDir = path.join(root, '.next');

const pages = [];
(function walk(dir) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p);
    else if (e.name.endsWith('.html') && !e.name.startsWith('_')) pages.push(p);
  }
})(appDir);
if (pages.length === 0) {
  console.error(`bundle-budget: no prerendered HTML under ${appDir}; run next build first`);
  process.exit(1);
}

const gz = new Map();
const gzSize = (src) => {
  if (!gz.has(src)) gz.set(src, zlib.gzipSync(fs.readFileSync(path.join(staticDir, src)), { level: 9 }).length);
  return gz.get(src);
};

let failed = false;
const rows = pages.map((file) => {
  const html = fs.readFileSync(file, 'utf8');
  const srcs = [...new Set([...html.matchAll(/<script[^>]+src="[^"]*?\/_next\/(static\/[^"?]+\.js)/g)].map((m) => m[1]))];
  const kb = srcs.reduce((n, s) => n + gzSize(s), 0) / 1024;
  const route = '/' + path.relative(appDir, file).replace(/\.html$/, '').replace(/(^|\/)index$/, '');
  const budget = budgetFor(route);
  if (kb > budget) failed = true;
  return { route, kb, budget, scripts: srcs.length };
});

rows.sort((a, b) => b.kb - a.kb);
for (const r of rows) console.log(`${r.kb > r.budget ? 'OVER' : 'ok  '} ${r.kb.toFixed(1).padStart(6)} / ${r.budget} KB  ${String(r.scripts).padStart(2)} scripts  ${r.route}`);
if (failed) process.exit(1);
