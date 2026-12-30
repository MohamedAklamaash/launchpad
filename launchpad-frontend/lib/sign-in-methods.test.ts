import assert from 'node:assert/strict';
import { test } from 'node:test';
import { nameFromEmail, normalizeSignInMethods, signInPath } from './sign-in-methods.ts';

const ids = (raw: unknown) => normalizeSignInMethods(raw).methods.map((m) => m.id);

test('the original boolean shape keeps GitHub first and adds only what is on', () => {
  assert.deepEqual(ids({ github: true, google: false, email_signup: false }), ['github']);
  assert.deepEqual(ids({ github: true, google: true, email_signup: true }), ['github', 'google']);
  assert.equal(normalizeSignInMethods({ github: true, google: true, email_signup: true }).emailSignup, true);
  assert.equal(normalizeSignInMethods({ github: true, google: true }).emailSignup, false);
});

test('a list of id and label entries gives the same result, under any of its keys', () => {
  const entries = [{ id: 'github', label: 'GitHub' }, { id: 'gitlab', label: 'GitLab' }, { id: 'bitbucket', label: 'Bitbucket Cloud' }];
  assert.deepEqual(ids(entries), ['github', 'gitlab', 'bitbucket']);
  assert.deepEqual(ids({ methods: entries, email_signup: true }), ['github', 'gitlab', 'bitbucket']);
  assert.deepEqual(ids({ providers: entries }), ['github', 'gitlab', 'bitbucket']);
  assert.equal(normalizeSignInMethods({ methods: entries }).methods[2].label, 'Bitbucket Cloud');
});

test('booleans for a provider this page has never heard of still give a button', () => {
  const { methods } = normalizeSignInMethods({ github: true, gitea: true });
  assert.deepEqual(methods, [{ id: 'github', label: 'GitHub' }, { id: 'gitea', label: 'Gitea' }]);
});

test('email sign-up is a flag, never a provider button, and a disabled entry is dropped', () => {
  assert.deepEqual(ids({ methods: [{ id: 'email_signup' }, { id: 'google', enabled: false }, 'gitlab'] }), ['github', 'gitlab']);
  assert.equal(normalizeSignInMethods({ methods: [{ id: 'email_signup' }] }).emailSignup, true);
});

test('GitHub stays offered when the server fails to list it, and junk is ignored', () => {
  assert.deepEqual(ids(null), ['github']);
  assert.deepEqual(ids('nope'), ['github']);
  assert.deepEqual(ids({ methods: [{ id: '../x' }, { label: 'no id' }, 7] }), ['github']);
});

test('sign-in starts on the existing path for GitHub and one path per provider after it', () => {
  assert.equal(signInPath('github'), '/api/user/login');
  assert.equal(signInPath('google'), '/api/user/google/login');
  assert.equal(signInPath('gitlab'), '/api/user/gitlab/login');
});

test('the sign-up name comes from the address and is always long enough', () => {
  assert.equal(nameFromEmail('Ada.Lovelace@example.com'), 'Ada Lovelace');
  assert.equal(nameFromEmail('a@example.com'), 'Launchpad user');
  assert.equal(nameFromEmail('jo+test@example.com'), 'jo test');
});

test('a login_path the server sends is kept, and only when it is a plain /api path', () => {
  const result = normalizeSignInMethods({
    methods: [
      { id: 'gitlab', label: 'GitLab', login_path: '/api/user/oauth/gitlab/login' },
      { id: 'bitbucket', label: 'Bitbucket', login_path: 'https://evil.example/x' },
    ],
  });
  assert.equal(result.methods.find((m) => m.id === 'gitlab')?.loginPath, '/api/user/oauth/gitlab/login');
  assert.equal(result.methods.find((m) => m.id === 'bitbucket')?.loginPath, undefined);
  assert.equal(signInPath('gitlab', '/api/user/oauth/gitlab/login'), '/api/user/oauth/gitlab/login');
});
