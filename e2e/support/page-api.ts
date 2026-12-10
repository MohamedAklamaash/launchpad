import type { Page } from '@playwright/test';

// Calls the API from inside the signed-in page, so it always uses the session's current token.
export async function pageApi<T>(page: Page, path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const r = await page.evaluate(
    async ({ path, init }) => {
      const res = await fetch(`/api${path}`, {
        method: init.method ?? (init.body === undefined ? 'GET' : 'POST'),
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${localStorage.getItem('access_token')}` },
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
      });
      return { ok: res.ok, status: res.status, text: await res.text() };
    },
    { path, init },
  );
  if (!r.ok) throw new Error(`${r.status} on ${path}: ${r.text.slice(0, 300)}`);
  return (r.text ? JSON.parse(r.text) : undefined) as T;
}
