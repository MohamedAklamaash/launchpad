import { test as base, expect, type BrowserContext, type Page } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { writeFileSync } from 'node:fs';
import { existsSync } from 'node:fs';
import { SESSION_COUNT_FILE, env, memberFile, readJson, sessionFile, type TokenPair } from './env.ts';

interface Guarded {
  problems: string[];
  allow: (pattern: RegExp) => void;
  allowResponse: (status: number, url: RegExp) => void;
  watch: (page: Page) => void;
}

const CSP_HOOK = `
  window.__e2eCsp = [];
  document.addEventListener('securitypolicyviolation', (e) => {
    window.__e2eCsp.push(e.violatedDirective + ' blocked ' + (e.blockedURI || 'inline') + ' at ' + e.sourceFile + ':' + e.lineNumber);
  });
`;

interface AllowedResponse {
  status: number;
  url: RegExp;
}

// API answers that are part of a documented protocol, not failures. Keep this list short and specific.
const ALWAYS_ALLOWED_RESPONSES: AllowedResponse[] = [
  // An expired access token is answered 401 and the client refreshes it.
  { status: 401, url: /\/api\// },
  // The live build log of an in-progress build is 404 once the build ends (documented on the view):
  // the panel can still be polling for a moment after the app moves on to DEPLOYING.
  { status: 404, url: /\/api\/applications\/[^/]+\/build-logs\/current(\/stream)?\/?(\?|$)/ },
  // Metrics before the first deploy finishes are 409 not_deployed; the panel says so.
  { status: 409, url: /\/api\/applications\/[^/]+\/metrics\/?(\?|$)/ },
];

// Failed requests are judged by status and URL in the response listener; the browser's own
// "Failed to load resource" console line carries no URL, so it is not used.
const NETWORK_CONSOLE_LINE = /^Failed to load resource: /;

function newGuard(): Guarded {
  const problems: string[] = [];
  const allowed: RegExp[] = [];
  const allowedResponses = [...ALWAYS_ALLOWED_RESPONSES];
  const isAllowed = (text: string) => allowed.some((re) => re.test(text));
  return {
    problems,
    allow: (re) => allowed.push(re),
    allowResponse: (status, url) => allowedResponses.push({ status, url }),
    watch: (page) => {
      page.on('console', (msg) => {
        const text = msg.text();
        if (msg.type() === 'error' && !NETWORK_CONSOLE_LINE.test(text) && !isAllowed(text)) problems.push(`console.error: ${text}`);
      });
      page.on('pageerror', (err) => {
        if (!isAllowed(err.message)) problems.push(`uncaught: ${err.message}`);
      });
      page.on('response', (res) => {
        const status = res.status();
        if (status < 400) return;
        const url = res.url();
        if (allowedResponses.some((a) => a.status === status && a.url.test(url))) return;
        problems.push(`HTTP ${status}: ${res.request().method()} ${url}`);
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

// Contexts run with prefers-reduced-motion: reduce. The site honours it by rendering every animated
// element in its final state, so axe never measures text halfway through a scroll-driven fade-in.
async function saveRotated(context: BrowserContext, file: string) {
  const stored = (await context.storageState()).origins
    .flatMap((o) => o.localStorage)
    .reduce<Record<string, string>>((acc, { name, value }) => ({ ...acc, [name]: value }), {});
  if (stored.access_token && stored.refresh_token) {
    const rotated: TokenPair = { access_token: stored.access_token, refresh_token: stored.refresh_token };
    writeFileSync(file, JSON.stringify(rotated), { mode: 0o600 });
  }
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
  asMember: (role: string) => Promise<Page>;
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
      const context = await browser.newContext({ baseURL: env.baseURL(), viewport: workerInfo.project.use.viewport, reducedMotion: 'reduce', ignoreHTTPSErrors: env.ignoreHttpsErrors() });
      await context.addInitScript(CSP_HOOK);
      await signIn(context, session);
      await use(context);
      await saveRotated(context, sessionFile(workerInfo.parallelIndex));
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

  asMember: async ({ browser, guard, viewport }, use) => {
    const opened: { context: BrowserContext; page: Page; file: string }[] = [];
    await use(async (role) => {
      const file = memberFile(role);
      test.skip(!existsSync(file), `no ${role} session minted (E2E_RAW_MEMBERS_FILE)`);
      const context = await browser.newContext({ baseURL: env.baseURL(), viewport, reducedMotion: 'reduce', ignoreHTTPSErrors: env.ignoreHttpsErrors() });
      await context.addInitScript(CSP_HOOK);
      await signIn(context, readJson<TokenPair>(file));
      const page = await context.newPage();
      guard.watch(page);
      opened.push({ context, page, file });
      return page;
    });
    for (const { context, page, file } of opened) {
      await assertClean(page, guard);
      await saveRotated(context, file);
      await context.close();
    }
  },

  anonPage: async ({ browser, guard, viewport }, use) => {
    const context = await browser.newContext({ baseURL: env.baseURL(), viewport, reducedMotion: 'reduce', ignoreHTTPSErrors: env.ignoreHttpsErrors() });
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
  // The site's rule is that every animated element is fully visible without its animation, so turn
  // animations off before measuring: axe must never sample a frame of a scroll-driven fade-in.
  await page.addStyleTag({ content: '*, *::before, *::after { animation: none !important; transition: none !important; }' });
  const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze();
  const summary = results.violations.map(
    (v) =>
      `${v.id} (${v.impact}): ` +
      v.nodes
        .slice(0, 3)
        .map((n) => `${n.target.join(' ')} [${(n.any[0]?.message ?? n.failureSummary ?? '').split('\n')[0]}]`)
        .join(' | '),
  );
  expect(summary, `axe violations on ${label}`).toEqual([]);
}
