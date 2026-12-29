import assert from 'node:assert/strict';
import { test } from 'node:test';
import { classifyAcceptFailure, tokenFromHash } from './invite-token.ts';

test('400 is an unusable invitation', () => {
  assert.equal(classifyAcceptFailure(400, 'Invitation is invalid, expired, or was issued to a different account'), 'invalid');
});

test('409 already a member is told apart from an unlinkable account', () => {
  assert.equal(classifyAcceptFailure(409, 'Account is already a member of this organization'), 'already-member');
  assert.equal(classifyAcceptFailure(409, 'Your account could not be linked - contact support'), 'unlinked');
});

test('anything else is retryable', () => {
  assert.equal(classifyAcceptFailure(503, 'x'), 'retry');
  assert.equal(classifyAcceptFailure(undefined, undefined), 'retry');
});

test('tokenFromHash accepts only a 43 char base64url token', () => {
  const token = 'A'.repeat(43);
  assert.equal(tokenFromHash(`#token=${token}`), token);
  assert.equal(tokenFromHash('#token=short'), null);
});
