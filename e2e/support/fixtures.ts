import { test as base, expect, type BrowserContext, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { writeFileSync } from 'node:fs';
import { SESSION_COUNT_FILE, env, readJson, sessionFile, type TokenPair } from './env.ts';

interface Guarded {
  problems: string[];
  allow: (pattern: RegExp) => void;
  watch: (page: Page) => void;
}

const CSP_HOOK = `
  window.__e2eCsp = [];
  document.addEventListener('securitypolicyviolation', (e) => {
    window.__e2eCsp.push(e.violatedDirective + ' blocked ' + (e.blockedURI || 'inline') + ' at ' + e.sourceFile + ':' + e.lineNumber);
  });
`;

// Noise the browser reports for reasons outside the app's control. Keep this list short and specific.
const ALWAYS_ALLOWED: RegExp[] = [
  /Failed to load resource: the server responded with a status of 401/,
];

function newGuard(): Guarded {
  const problems: string[] = [];
  const allowed = [...ALWAYS_ALLOWED];
  const isAllowed = (text: string) => allowed.some((re) => re.test(text));
  return {
    problems,
    allow: (re) => allowed.push(re),
    watch: (page) => {
      page.on('console', (msg) => {
        if (msg.type() === 'error' && !isAllowed(msg.text())) problems.push(`console.error: ${msg.text()}`);
      });
      page.on('pageerror', (err) => {
        if (!isAllowed(err.message)) problems.push(`uncaught: ${err.message}`);
      });
    },
  };
}

async function assertClean(page: Page, guard: Guarded) {
  const csp = page.isClosed()
    ? []
    : await page.evaluate(() => (window as unknown as { __e2eCsp?: string[] }).__e2eCsp ?? []).catch(() => []);
  const all = [...guard.problems, ...csp.map((c) => `CSP: ${c}`)];
  expect(all, 'console errors, uncaught exceptions and CSP violations').toEqual([]);
}

async function signIn(context: BrowserContext, session: TokenPair) {
  const page = await context.newPage();
  const hash = new URLSearchParams({ access_token: session.access_token, refresh_token: session.refresh_token });
  await page.goto(`/auth/callback#${hash}`);
  await page.waitForURL(/\/dashboard/, { timeout: 30_000 });
  await page.close();
}

type TestFixtures = {
  guard: Guarded;
  anonPage: Page;
};
type WorkerFixtures = {
  session: TokenPair;
  signedIn: BrowserContext;
};

export const test = base.extend<TestFixtures, WorkerFixtures>({
  browser: [
    async ({ playwright, browserName }, use) => {
      const cdp = env.cdpURL();
      const browser = cdp
        ? await playwright.chromium.connectOverCDP(cdp)
        : await playwright[browserName].launch();
      await use(browser);
      await browser.close();
    },
    { scope: 'worker' },
  ],

  session: [
    async ({}, use, workerInfo) => {
      const count = readJson<number>(SESSION_COUNT_FILE);
      if (workerInfo.parallelIndex >= count) {
        throw new Error(`worker ${workerInfo.parallelIndex} has no session: ${count} minted. Run with --workers=${count}.`);
      }
      await use(readJson<TokenPair>(sessionFile(workerInfo.parallelIndex)));
    },
    { scope: 'worker' },
  ],

  signedIn: [
    async ({ browser, session }, use, workerInfo) => {
      const context = await browser.newContext({ baseURL: env.baseURL() });
      await context.addInitScript(CSP_HOOK);
      await signIn(context, session);
      await use(context);
      const stored = (await context.storageState()).origins
        .flatMap((o) => o.localStorage)
        .reduce<Record<string, string>>((acc, { name, value }) => ({ ...acc, [name]: value }), {});
      if (stored.access_token && stored.refresh_token) {
        const rotated: TokenPair = { access_token: stored.access_token, refresh_token: stored.refresh_token };
        writeFileSync(sessionFile(workerInfo.parallelIndex), JSON.stringify(rotated), { mode: 0o600 });
      }
      await context.close();
    },
    { scope: 'worker' },
  ],

  guard: async ({}, use) => {
    await use(newGuard());
  },

  page: async ({ signedIn, guard }, use) => {
    const page = await signedIn.newPage();
    guard.watch(page);
    await use(page);
    await assertClean(page, guard);
    await page.close();
  },

  anonPage: async ({ browser, guard }, use) => {
    const context = await browser.newContext({ baseURL: env.baseURL() });
    await context.addInitScript(CSP_HOOK);
    const page = await context.newPage();
    guard.watch(page);
    await use(page);
    await assertClean(page, guard);
    await context.close();
  },
});

export { expect };

export async function expectAccessible(page: Page, label: string) {
  const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  const summary = results.violations.map(
    (v) => `${v.id} (${v.impact}): ${v.nodes.slice(0, 3).map((n) => n.target.join(' ')).join(' | ')}`,
  );
  expect(summary, `axe violations on ${label}`).toEqual([]);
}
