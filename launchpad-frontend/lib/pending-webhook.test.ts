import assert from 'node:assert/strict';
import { test } from 'node:test';
import { holdWebhook, takeWebhook } from './pending-webhook.ts';

function memory() {
  const data = new Map<string, string>();
  return { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v), removeItem: (k: string) => void data.delete(k) };
}

const creds = { webhook_url: 'https://x.test/api/webhooks/github/1', secret: 's3', instructions: 'Paste it.' };

test('a held secret is handed over once and then gone', () => {
  const store = memory();
  holdWebhook('app-1', creds, store);
  assert.deepEqual(takeWebhook('app-1', store), creds);
  assert.equal(takeWebhook('app-1', store), null);
});

test('another app, a missing store and garbage read as nothing', () => {
  const store = memory();
  holdWebhook('app-1', creds, store);
  assert.equal(takeWebhook('app-2', store), null);
  assert.equal(takeWebhook('app-1', null), null);
  store.setItem('launchpad.webhook-pending.app-3', '{not json');
  assert.equal(takeWebhook('app-3', store), null);
});
