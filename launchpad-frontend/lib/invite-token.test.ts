import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  INVITE_TOKEN_TTL_MS,
  PENDING_INVITE_KEY,
  classifyAcceptFailure,
  clearInviteToken,
  emailMismatchFrom,
  hasPendingInviteToken,
  readStashedInviteToken,
  stashInviteToken,
  tokenFromHash,
} from './invite-token.ts';

const memoryStorage = () => {
  const map = new Map<string, string>();
  return {
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => void map.set(k, v),
    removeItem: (k: string) => void map.delete(k),
  };
};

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

const TOKEN = 'B'.repeat(43);

test('a stashed token is readable until it expires, then it is dropped', () => {
  const storage = memoryStorage();
  stashInviteToken(storage, TOKEN, 1000);
  assert.equal(readStashedInviteToken(storage, 1000 + INVITE_TOKEN_TTL_MS - 1), TOKEN);
  assert.equal(readStashedInviteToken(storage, 1000 + INVITE_TOKEN_TTL_MS), null);
  assert.equal(storage.getItem(PENDING_INVITE_KEY), null);
});

test('a legacy raw or malformed stash value is ignored and removed', () => {
  const storage = memoryStorage();
  storage.setItem(PENDING_INVITE_KEY, TOKEN);
  assert.equal(hasPendingInviteToken(storage), false);
  assert.equal(storage.getItem(PENDING_INVITE_KEY), null);
});

test('clearing removes the stash', () => {
  const storage = memoryStorage();
  stashInviteToken(storage, TOKEN);
  clearInviteToken(storage);
  assert.equal(hasPendingInviteToken(storage), false);
});

test('a 400 carrying the mismatch details is told apart from an unusable invitation', () => {
  const data = { message: 'x', details: { code: 'invitation_email_mismatch', invited_email_hint: 'i***@example.com', signed_in_email_hidden: true } };
  assert.equal(classifyAcceptFailure(400, 'x', data), 'email-mismatch');
  assert.deepEqual(emailMismatchFrom(data), { invitedEmailHint: 'i***@example.com', signedInEmailHidden: true });
  assert.equal(classifyAcceptFailure(400, 'x', { message: 'x' }), 'invalid');
  assert.equal(emailMismatchFrom({ details: { code: 'other' } }), null);
});
