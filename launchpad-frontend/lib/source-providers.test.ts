import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  connectDraftError,
  connectKind,
  linkErrorMessage,
  connectPayload,
  isRepoUrl,
  normalizeSourceProviders,
  shortRepoName,
  type SourceConnect,
} from './source-providers.ts';

const connect: SourceConnect = {
  token_label: 'Access token',
  token_url: 'https://gitlab.example/-/user_settings/personal_access_tokens',
  scopes: ['read_api', 'read_repository'],
  supports_base_url: true,
  default_base_url: 'https://gitlab.com',
  username_label: null,
  help: '',
};

test('missing or empty capabilities mean GitHub only', () => {
  for (const raw of [undefined, null, [], 'x', [{ nope: 1 }]]) {
    const list = normalizeSourceProviders(raw);
    assert.deepEqual(list.map((p) => p.id), ['github']);
    assert.equal(list[0].connect, null);
  }
});

test('providers keep their connect data and fall back to the id as label', () => {
  const list = normalizeSourceProviders([
    { id: 'github', label: 'GitHub', connect: null },
    { id: 'gitlab', connect },
  ]);
  assert.equal(list.length, 2);
  assert.equal(list[1].label, 'gitlab');
  assert.deepEqual(list[1].connect?.scopes, ['read_api', 'read_repository']);
});

test('repository URLs are checked per provider with a generic fallback', () => {
  assert.equal(isRepoUrl('github', 'https://github.com/o/r'), true);
  assert.equal(isRepoUrl('github', 'https://gitlab.com/o/r'), false);
  assert.equal(isRepoUrl('gitlab', 'https://gitlab.example.com/group/sub/r'), true);
  assert.equal(isRepoUrl('gitlab', 'http://gitlab.com/o/r'), false);
  assert.equal(isRepoUrl('gitlab', 'https://gitlab.com/onlyone'), false);
});

test('short repo name drops the origin', () => {
  assert.equal(shortRepoName('https://github.com/o/r'), 'o/r');
});

test('connect payload trims, and only sends fields the provider takes', () => {
  assert.deepEqual(connectPayload(connect, { token: ' t ', baseUrl: ' https://gl.corp ', username: 'u' }), {
    token: 't',
    base_url: 'https://gl.corp',
  });
  assert.deepEqual(
    connectPayload({ ...connect, supports_base_url: false, username_label: 'Username' }, { token: 't', baseUrl: 'https://x', username: ' me ' }),
    { token: 't', username: 'me' },
  );
});

test('draft errors are specific', () => {
  assert.match(connectDraftError(connect, { token: ' ', baseUrl: '', username: '' }) ?? '', /Paste the access token/);
  assert.match(connectDraftError(connect, { token: 't', baseUrl: 'http://gl.corp', username: '' }) ?? '', /https:\/\//);
  assert.equal(connectDraftError(connect, { token: 't', baseUrl: '', username: '' }), null);
});

test('GitHub keeps an OAuth connect path, token providers keep their token help', () => {
  const list = normalizeSourceProviders([
    { id: 'github', label: 'GitHub', connect: null, oauth: { path: '/api/user/github/link' } },
    { id: 'gitlab', label: 'GitLab', connect, oauth: null },
    { id: 'odd', label: 'Odd', connect: null, oauth: { path: 'https://elsewhere.example/steal' } },
  ]);
  assert.deepEqual(list.map(connectKind), ['oauth', 'token', 'none']);
  assert.equal(list[0].oauth?.path, '/api/user/github/link');
});

test('the GitHub-only fallback can still be connected', () => {
  assert.equal(connectKind(normalizeSourceProviders(null)[0]), 'oauth');
});

test('every link error code has plain wording and unknown codes get a safe default', () => {
  assert.match(linkErrorMessage('github_in_use'), /another Launchpad account/);
  assert.match(linkErrorMessage('github_other_account'), /different GitHub account/);
  assert.equal(linkErrorMessage('<script>'), 'Connecting failed. Try again.');
});
