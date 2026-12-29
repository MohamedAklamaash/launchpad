import { test } from 'node:test';
import assert from 'node:assert/strict';
import { GENERIC_LOGIN_ERROR, loginErrorMessage } from './login-error.ts';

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
