import assert from 'node:assert/strict';
import { test } from 'node:test';
import { confirmationMatches, consequenceText, diffTags, isReservedTagKey, tagDiffSummary, toActionError, validateTagEdit } from './inventory-actions.ts';

test('diffTags finds changed, new and removed keys', () => {
  const diff = diffTags({ a: '1', b: '2', c: '3' }, { a: '1', b: 'x', d: '4' });
  assert.deepEqual(diff, { set: { b: 'x', d: '4' }, remove: ['c'] });
  assert.equal(tagDiffSummary(diff), '2 added or changed, 1 removed');
  assert.equal(validateTagEdit(diffTags({ a: '1' }, { a: '1' })), 'Nothing changed yet.');
});

test('reserved keys are recognised and refused', () => {
  for (const key of ['aws:cloudformation:stack-name', 'launchpad:infra', 'launchpad-app', 'ManagedBy', 'managedby']) assert.ok(isReservedTagKey(key), key);
  assert.ok(!isReservedTagKey('team'));
  assert.match(validateTagEdit({ set: { 'launchpad:x': '1' }, remove: [] }) ?? '', /reserved/);
});

test('tag edits are bounded', () => {
  assert.match(validateTagEdit({ set: { ['k'.repeat(129)]: 'v' }, remove: [] }) ?? '', /128/);
  assert.match(validateTagEdit({ set: { k: 'v'.repeat(257) }, remove: [] }) ?? '', /256/);
  assert.match(validateTagEdit({ set: Object.fromEntries(Array.from({ length: 21 }, (_, i) => [`k${i}`, 'v'])), remove: [] }) ?? '', /20/);
  assert.equal(validateTagEdit({ set: { team: 'a' }, remove: ['old'] }), null);
});

test('typed confirmation accepts the exact name or id only', () => {
  const item = { name: 'scratch', id: 'vol-0abc' };
  assert.ok(confirmationMatches('scratch', item));
  assert.ok(confirmationMatches(' vol-0abc ', item));
  assert.ok(!confirmationMatches('Scratch', item));
  assert.ok(!confirmationMatches('', item));
});

test('consequence text names the resource', () => {
  const spec = { consequence: '{name} shuts down. {name} again.' } as never;
  assert.equal(consequenceText(spec, 'web'), 'web shuts down. web again.');
});

test('errors keep the server code, the needed actions and the retry hint', () => {
  const denied = toActionError({ response: { status: 403, data: { error: 'Allow actions: Refresh policy', code: 'grant_missing', needs: ['ec2:StopInstances'] } } });
  assert.deepEqual(denied, { code: 'grant_missing', message: 'Allow actions: Refresh policy', needs: ['ec2:StopInstances'] });
  assert.match(toActionError({ response: { status: 429, data: { error: 'Too many.', code: 'rate_limited', retry_after_seconds: 12 } } }).message, /12 seconds/);
  assert.equal(toActionError({ response: { status: 403, data: { error: 'Your organization role does not permit this action' } } }).code, 'forbidden');
  assert.equal(toActionError(new Error('network')).code, 'unknown');
});
