import { test } from 'node:test';
import assert from 'node:assert/strict';
import { describeApiError } from './api-error.ts';
import { checkPassword, firstFailedRule } from './password-policy.ts';

const resp = (status: number, data: object, headers: Record<string, unknown> = {}) => ({
  response: { status, data, headers },
});

test('no response means a network problem with a next step', () => {
  assert.match(describeApiError(new Error('x'), 'f').message, /connection/);
});

test('the service message wins over the fallback', () => {
  assert.equal(describeApiError(resp(401, { message: 'Invalid current password' }), 'f').message, 'Invalid current password');
});

test('gateway 429 shows the wait time', () => {
  const info = describeApiError(resp(429, { detail: 'Too Many Requests' }, { 'retry-after': '42' }), 'f');
  assert.match(info.message, /42 seconds/);
  assert.equal(info.retryAfterSeconds, 42);
});

test('a service 429 keeps its own message', () => {
  assert.match(describeApiError(resp(429, { message: 'Too many attempts - request a new code' }), 'f').message, /Too many attempts/);
});

test('422 joins the validation messages', () => {
  const info = describeApiError(resp(422, { message: 'Validation Error', details: { issues: [{ message: 'A' }, { message: 'B' }] } }), 'f');
  assert.equal(info.message, 'A B');
});

test('5xx never leaks internals', () => {
  assert.match(describeApiError(resp(500, { message: 'boom' }), 'f').message, /our side|its side/);
});

test('password hints name the exact failed rule', () => {
  const id = { email: 'jane@example.test', name: 'Jane Smith' };
  assert.match(firstFailedRule(checkPassword('short', id), 'short') ?? '', /at least 10.*has 5/);
  assert.match(firstFailedRule(checkPassword('Jane Smith', id), 'Jane Smith') ?? '', /email address or name/);
  assert.equal(firstFailedRule(checkPassword('a-fine-long-pass', id), 'a-fine-long-pass'), null);
});
