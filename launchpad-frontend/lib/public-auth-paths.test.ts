import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isPublicAuthRequest } from './public-auth-paths.ts';

test('sign-in and password-reset calls answer 401 for a wrong credential, not an expired session', () => {
  for (const path of ['login', 'signup', 'methods', 'forgot-password', 'verify-reset-otp', 'reset-password', 'authenticate-with-otp', 'refresh']) {
    assert.equal(isPublicAuthRequest(`/api/auth/${path}`), true, path);
    assert.equal(isPublicAuthRequest(`https://x.example/api/auth/${path}/?a=1`), true, path);
  }
});

test('calls made with a session still refresh it on 401', () => {
  for (const path of ['/api/auth/update-password', '/api/auth/switch-org', '/api/organizations', '/api/auth/login-history', undefined]) {
    assert.equal(isPublicAuthRequest(path), false, String(path));
  }
});
