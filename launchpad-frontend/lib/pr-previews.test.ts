import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  capDraftIsValid,
  droppedEnvsText,
  previewCostCopy,
  previewExpiryText,
  pullRequestLabel,
} from './pr-previews.ts';

test('cost copy states the cap, the billing and the fork and database rules', () => {
  const copy = previewCostCopy(3);
  assert.match(copy, /At most 3 run at once/);
  assert.match(copy, /bills you/);
  assert.match(copy, /forks are ignored/);
  assert.match(copy, /no database/);
});

test('cost copy never claims fewer than one preview', () => {
  assert.match(previewCostCopy(0), /At most 1 run at once/);
});

test('expiry text counts down and flags an overdue preview', () => {
  assert.equal(previewExpiryText('2 days 5 hours'), 'Removed in 2 days 5 hours without new commits');
  assert.equal(previewExpiryText(null), 'Removal due');
});

test('pull request label falls back to the number', () => {
  assert.equal(pullRequestLabel(7, ' Add x '), '#7 Add x');
  assert.equal(pullRequestLabel(7, ''), '#7');
});

test('dropped variables are named, a few at most', () => {
  assert.equal(droppedEnvsText([]), null);
  assert.equal(
    droppedEnvsText(['A', 'B', 'C', 'D', 'E']),
    'Not copied because they look like database connections: A, B, C and 2 more.',
  );
});

test('the cap draft must be a whole number from 1 to 10', () => {
  assert.equal(capDraftIsValid(3), true);
  assert.equal(capDraftIsValid(0), false);
  assert.equal(capDraftIsValid(11), false);
  assert.equal(capDraftIsValid(2.5), false);
});
