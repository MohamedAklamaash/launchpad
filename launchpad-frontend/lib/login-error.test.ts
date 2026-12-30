import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existingAccountMessage, GENERIC_LOGIN_ERROR, loginErrorMessage } from './login-error.ts';

test('Google codes get specific, honest messages', () => {
  assert.match(loginErrorMessage('google_email_unverified')!, /not verified/);
  assert.match(loginErrorMessage('google_unavailable')!, /not set up/);
});

test('existing GitHub codes keep their messages and unknown codes stay generic', () => {
  assert.equal(loginErrorMessage('access_denied'), 'Sign-in was cancelled.');
  assert.match(loginErrorMessage('account_conflict')!, /different sign-in account/);
  assert.match(loginErrorMessage('account_exists')!, /email and password/);
  assert.equal(loginErrorMessage('nonsense'), GENERIC_LOGIN_ERROR);
  assert.equal(loginErrorMessage(null), null);
});

test('the generic OAuth failure does not name a provider', () => {
  assert.doesNotMatch(loginErrorMessage('oauth_failed')!, /GitHub|Google/);
});

test('the existing-account notice names the method the server named and focuses its button', () => {
  const providers = [{ id: 'github', label: 'GitHub' }, { id: 'gitlab', label: 'GitLab' }];
  assert.deepEqual(existingAccountMessage('account_exists', 'gitlab', providers), {
    message: 'This email already has an account. Sign in with GitLab.',
    focus: 'gitlab',
  });
  assert.equal(existingAccountMessage('account_exists', null, providers)!.focus, 'email');
  assert.equal(existingAccountMessage('account_exists', 'unknown', providers)!.focus, 'email');
});

test('the existing-account notice never appears for another error or none', () => {
  assert.equal(existingAccountMessage('oauth_failed', 'github', []), null);
  assert.equal(existingAccountMessage(null, null, []), null);
});
