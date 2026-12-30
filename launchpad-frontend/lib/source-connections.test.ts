import assert from 'node:assert/strict';
import { test } from 'node:test';
import { connectedOn, connectionStatus, dependentAppsSentence, disconnectCopy, signInMethodIds } from './source-connections.ts';

const app = (name: string, auto_deploy = true) => ({ id: name, name, auto_deploy });
const row = { provider: 'gitlab', base_url: 'https://gitlab.com', account_label: 'ada' };

test('a connection is connected, needs a reconnect, or is not there', () => {
  assert.equal(connectionStatus(undefined, true), 'not_connected');
  assert.equal(connectionStatus(row, false), 'connected');
  assert.equal(connectionStatus(row, true), 'needs_reconnect');
});

test('application names read as a sentence and are capped', () => {
  assert.equal(dependentAppsSentence([app('api')]), 'api');
  assert.equal(dependentAppsSentence([app('api'), app('web')]), 'api and web');
  assert.equal(dependentAppsSentence([app('a'), app('b'), app('c')]), 'a, b and c');
  assert.equal(dependentAppsSentence(['a', 'b', 'c', 'd', 'e', 'f', 'g'].map((n) => app(n))), 'a, b, c, d, e and 2 more');
});

test('disconnecting with no applications says so and names nothing to lose', () => {
  const copy = disconnectCopy('GitLab', []);
  assert.equal(copy.title, 'Disconnect GitLab?');
  assert.match(copy.body[0], /No application deploys from GitLab/);
});

test('disconnecting names the applications, that they keep running and that auto-deploy stops', () => {
  const copy = disconnectCopy('GitLab', [app('api'), app('web')]);
  assert.match(copy.body[0], /2 applications deploy from GitLab: api and web\./);
  assert.match(copy.body[1], /keep running/);
  assert.match(copy.body[1], /Auto-deploy on push stops until you reconnect/);
});

test('applications without auto-deploy are not told it stops', () => {
  assert.doesNotMatch(disconnectCopy('GitLab', [app('api', false)]).body[1], /Auto-deploy/);
  assert.match(disconnectCopy('GitLab', [app('api', false)]).body[0], /^1 application deploys from GitLab: api\./);
});

test('the connected date is a short date, and absent when the server has none', () => {
  assert.equal(connectedOn('2026-12-12T10:00:00Z'), '12 Dec 2026');
  assert.equal(connectedOn(null), null);
  assert.equal(connectedOn('nope'), null);
});

test('a GitHub sign-in account is told it can still sign in after disconnecting', () => {
  assert.match(disconnectCopy('GitHub', [], true).body.at(-1)!, /still sign in with GitHub/);
  assert.doesNotMatch(disconnectCopy('GitHub', []).body.join(' '), /still sign in/);
});

test('sign-in methods come from what the profile reports', () => {
  const github = { id: '1', username: 'ada', profile_url: '', email: '' };
  assert.deepEqual(signInMethodIds({ has_password: true, metadata: undefined }), ['email']);
  assert.deepEqual(signInMethodIds({ has_password: true, metadata: { github } }), ['email', 'github']);
  assert.deepEqual(signInMethodIds({ has_password: false, metadata: { github } }), ['github']);
  assert.deepEqual(signInMethodIds({ metadata: { github } }), ['github']);
  assert.deepEqual(signInMethodIds({ metadata: undefined }), ['email']);
});
