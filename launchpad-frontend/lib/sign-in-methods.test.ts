import assert from 'node:assert/strict';
import { test } from 'node:test';
import { normalizeSignInMethods, signInIcon } from './sign-in-methods.ts';

test('the server list is used as sent, in order', () => {
  const result = normalizeSignInMethods({
    github: true,
    google: false,
    email_signup: true,
    methods: [
      { id: 'github', label: 'GitHub', login_path: '/api/user/login' },
      { id: 'gitlab', label: 'GitLab', login_path: '/api/user/oauth/gitlab/login' },
    ],
  });
  assert.deepEqual(result.methods.map((m) => m.label), ['GitHub', 'GitLab']);
  assert.equal(result.email_signup, true);
});

test('an older server with only booleans still offers GitHub and Google', () => {
  assert.deepEqual(normalizeSignInMethods({ google: true }).methods.map((m) => m.id), ['github', 'google']);
  assert.deepEqual(normalizeSignInMethods({}).methods.map((m) => m.id), ['github']);
  assert.deepEqual(normalizeSignInMethods(null).methods.map((m) => m.id), ['github']);
});

test('entries that are not plain /api paths are dropped', () => {
  const result = normalizeSignInMethods({
    methods: [
      { id: 'x', label: 'X', login_path: 'https://evil.example/login' },
      { id: 'y', label: '', login_path: '/api/y' },
      { id: 'gitlab', label: 'GitLab', login_path: '/api/user/oauth/gitlab/login' },
    ],
  });
  assert.deepEqual(result.methods.map((m) => m.id), ['gitlab']);
});

test('only providers with a known icon get one', () => {
  assert.ok(signInIcon('gitlab'));
  assert.equal(signInIcon('bitbucket'), null);
});
