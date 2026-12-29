import { test } from 'node:test';
import assert from 'node:assert/strict';
import { envSnippet, loginSnippet, nameError, tokenStatus } from './api-tokens.ts';

const NOW = Date.parse('2026-12-29T00:00:00Z');
const day = (n: number) => new Date(NOW + n * 86400000).toISOString();

test('an unexpired, unrevoked token is active', () => {
  assert.equal(tokenStatus({ expires_at: day(5), revoked_at: null }, NOW), 'active');
});

test('a past expiry is reported as expired', () => {
  assert.equal(tokenStatus({ expires_at: day(-1), revoked_at: null }, NOW), 'expired');
});

test('revoked wins over expired', () => {
  assert.equal(tokenStatus({ expires_at: day(-1), revoked_at: day(-2) }, NOW), 'revoked');
});

test('snippets carry the token', () => {
  assert.equal(loginSnippet('lpt_x'), 'launchpad login --token lpt_x');
  assert.equal(envSnippet('lpt_x'), 'export LAUNCHPAD_TOKEN=lpt_x');
});

test('name validation', () => {
  assert.match(nameError('  ') ?? '', /name/);
  assert.equal(nameError('ci'), null);
  assert.match(nameError('a'.repeat(65)) ?? '', /64/);
});
